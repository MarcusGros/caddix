import atexit
import os
import queue
import threading
import time

import psycopg
from psycopg.pq import TransactionStatus

from .config import Configs
from .errors import CaddixError, CaddixSessionError


class PGPool:
    """
    Manages connections to a PostgreSQL database using a configurable connection pooling mechanism.

    This class provides a pooling mechanism for managing PostgreSQL database connections, which
    ensures that connections can be efficiently reused. It supports configurations that define
    connection details and time-to-live (TTL) values for individual connections. The pooling mechanism
    is implemented using Python's `queue.Queue` for thread-safety when accessing pooled connections.

    On acquisition, idle connections are skipped and closed if they are closed or
    broken, older than ``ttl`` or cannot be rolled back to an idle state. With
    ``pre_ping=True`` in the profile, each candidate is also tested with
    ``SELECT 1``. If no usable idle connection is left, a new one is opened.
    With ``reset_on_release`` (default) a returned connection is cleaned with
    the parts of ``DISCARD ALL`` except ``DEALLOCATE ALL`` before it is pooled again.

    Each process has its own idle queues: after ``fork()`` the child starts
    with empty queues, and connections inherited from the parent are never
    used or terminated by the child. Idle connections are closed at
    interpreter exit (see :meth:`close_all`).

    :param configname: Registered profile name.
    :raises CaddixSessionError: If the profile is not registered.
    :raises CaddixError: If opening a new connection fails; ``orig`` holds the psycopg error.

    :ivar configname: The name of the configuration to use for the database connection.
    :type configname: str
    :ivar queue: A thread-safe queue used to store and manage connections for the specified configuration.
    :type queue: queue.Queue
    :ivar con: The current database connection object from the pool. A new connection may be created
               if no valid connection exists or if the TTL has expired.
    :type con: psycopg.Connection
    :ivar expire: The expiration time for the current connection. Connections are assigned a TTL
                  after which they are refreshed.
    :type expire: float
    """
    queues = {}

    def __init__(self, configname='default'):
        self.configname = configname
        self.pid = os.getpid()
        if configname not in Configs.configs:
            raise CaddixSessionError(
                f"Database configuration '{configname}' not found. Please register it via caddix.Setup(...) first."
            )
        cnf = Configs.configs[configname]
        dsn = cnf['dsn']
        ttl = cnf.get('ttl', 10)
        max_connections = cnf.get('max_connections', 10)
        pre_ping = cnf.get('pre_ping', False)
        self.reset_on_release = cnf.get('reset_on_release', True)
        self.prepare_threshold = cnf.get('prepare_threshold', 5)
        self.queue = self.queues.setdefault(configname, queue.Queue(maxsize=max_connections))

        self.con = None
        self.expire = None

        while True:
            try:
                con, expire = self.queue.get_nowait()
                # Discard closed or broken connections
                if con.closed or getattr(con, 'broken', False):
                    continue
                # Discard expired connections
                if expire < time.time():
                    try:
                        con.close()
                    except psycopg.Error:
                        pass
                    continue
                # Ensure clean transaction state
                try:
                    if con.info.transaction_status != TransactionStatus.IDLE:
                        con.rollback()
                except psycopg.Error:
                    try:
                        con.close()
                    except psycopg.Error:
                        pass
                    continue
                # Optional liveness check: the server may have closed an idle connection
                if pre_ping:
                    try:
                        con.execute("SELECT 1")
                        con.rollback()
                    except psycopg.Error:
                        try:
                            con.close()
                        except psycopg.Error:
                            pass
                        continue

                self.con = con
                self.expire = expire
                break
            except queue.Empty:
                self.con = _connect(dsn, self.prepare_threshold)
                self.expire = time.time() + ttl
                break

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release(self.con, self.expire)

    def release(self, con, expire):
        """Return a usable connection to the idle queue, or close it if the queue is full.

        A connection acquired in another process (before a fork) is not pooled;
        only this process's handle is dropped, the server session is untouched.

        :param con: Connection to return; closed or broken connections are ignored.
        :param expire: Expiry timestamp assigned when the connection was created.
        """
        if con is None or con.closed or getattr(con, 'broken', False):
            return
        if os.getpid() != self.pid:
            _detach(con)
            return
        if self.queue.full():
            _close(con)
            return
        if self.reset_on_release and not _reset(con):
            return
        try:
            self.queue.put_nowait((con, expire))
        except queue.Full:
            _close(con)

    @classmethod
    def close_all(cls, configname=None):
        """Close the idle pooled connections of one profile, or of all profiles.

        Connections currently used by a session are not affected; they return to
        the pool when their session ends. Runs automatically at interpreter exit.

        :param configname: Profile name, or None for all profiles.
        :returns: Number of connections closed.
        :raises CaddixSessionError: If ``configname`` is not registered.
        """
        if configname is not None and configname not in Configs.configs:
            raise CaddixSessionError(f"Database configuration '{configname}' not found.")
        names = list(cls.queues) if configname is None else [configname]
        closed = 0
        for name in names:
            idle = cls.queues.get(name)
            while idle is not None:
                try:
                    con, _ = idle.get_nowait()
                except queue.Empty:
                    break
                if not con.closed:
                    try:
                        con.close()
                    except psycopg.Error:
                        pass
                    closed += 1
        return closed

    @classmethod
    def _after_fork_in_child(cls):
        """Give a forked child its own empty pools and drop the inherited connections."""
        inherited = list(cls.queues.values())
        cls.queues.clear()
        # A lock held by another parent thread at fork time would stay locked forever in the child
        Configs._lock = threading.Lock()
        for idle in inherited:
            # Read the deque directly: the queue's own mutex may have been held at fork time
            for con, _ in list(idle.queue):
                _detach(con)

    def single_connect(self):
        """Open an independent, unpooled connection; the caller must close it.

        :raises CaddixError: If connecting fails; ``orig`` holds the psycopg error.
        """
        cnf = Configs.configs[self.configname]
        return _connect(cnf['dsn'], cnf.get('prepare_threshold', 5))


def _connect(dsn, prepare_threshold=5):
    """Open a connection; wrap failures in CaddixError (never verbose: the DSN holds the password)."""
    try:
        return psycopg.connect(conninfo=dsn, prepare_threshold=prepare_threshold)
    except psycopg.Error as e:
        raise CaddixError(e, None, None) from None


def _close(con):
    try:
        con.close()
    except psycopg.Error:
        pass


# DISCARD ALL without DEALLOCATE ALL (see the PostgreSQL docs of DISCARD). Prepared
# statements belong to psycopg's statement cache and must stay: psycopg only notices
# a DISCARD ALL the first time it sees one on a connection, and rollback() does not
# clear its cache when no transaction is open, so DEALLOCATE ALL would leave psycopg
# using prepared statements that no longer exist on the server.
_RESET_SQL = ("CLOSE ALL; SET SESSION AUTHORIZATION DEFAULT; RESET ALL; UNLISTEN *; "
              "SELECT pg_advisory_unlock_all(); DISCARD PLANS; DISCARD TEMP; DISCARD SEQUENCES")


def _reset(con):
    """Clear the session state of a connection; close it and return False on failure.

    Runs the parts of DISCARD ALL except DEALLOCATE ALL, as one simple query in
    autocommit mode (so the settings are not rolled back); the connection's
    autocommit setting is restored afterwards.
    """
    try:
        if con.info.transaction_status != TransactionStatus.IDLE:
            con.rollback()
        autocommit = con.autocommit
        con.autocommit = True
        try:
            con.execute(_RESET_SQL)
        finally:
            con.autocommit = autocommit
        return True
    except psycopg.Error:
        _close(con)
        return False


def _detach(con):
    """Close this process's handle of a connection inherited through fork.

    The socket descriptor is first redirected to os.devnull, so closing sends
    nothing to the server and the parent's session stays intact.
    """
    if con.closed:
        return
    try:
        devnull = os.open(os.devnull, os.O_RDWR)
        try:
            os.dup2(devnull, con.fileno())
        finally:
            os.close(devnull)
        con.close()
    except (OSError, psycopg.Error):
        pass


atexit.register(PGPool.close_all)
if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=PGPool._after_fork_in_child)
