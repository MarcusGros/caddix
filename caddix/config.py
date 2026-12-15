import functools
import inspect
import threading
from types import MappingProxyType

from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from .errors import CaddixSessionError


class Configs:
    """Register a PostgreSQL connection profile (exported as ``caddix.Setup``).

    Profiles are stored by name and used by :class:`caddix.DatabaseSession`.
    Each name keeps the settings of its first registration and owns one
    connection pool. Registering the same name again with identical settings
    does nothing, so code that runs twice (a module imported twice, a startup
    hook run per app instance) is safe; different settings raise.
    No connection is opened during registration.
    ``Setup()`` without any arguments registers nothing and only gives read
    access to the profiles; passing settings without ``databasename`` raises.

    :param databasename: PostgreSQL database name.
    :param username: Database user; None uses libpq's default.
    :param password: Database password; None uses libpq's default.
    :param hostname: Server host; None uses libpq's default.
    :param port: Server port, default 5432.
    :param name: Profile name, default ``'default'``.
    :param connect_timeout: Connection timeout in seconds.
    :param verbose: Include SQL and parameters in wrapped errors; may expose secrets.
    :param application_name: Application name reported to PostgreSQL.
    :param ttl: Maximum age of a pooled connection in seconds, counted from when
        it was opened (not an idle timeout and not reset on return). Checked only
        when a connection is taken from the pool.
    :param max_connections: Maximum retained idle connections, not an active limit.
        A connection returned while this many are idle is closed.
    :param default_rowfactory: Psycopg row factory used by new sessions.
    :param cursor_factory: If provided, overrides ``default_rowfactory``.
    :param client_encoding: PostgreSQL client encoding, or None to leave it unset.
        This also affects successful sessions and may help decode connection errors
        when their actual encoding is known.
    :param options: libpq ``options`` string for server settings applied to every
        connection, e.g. ``'-c statement_timeout=5000 -c lock_timeout=2000'``.
    :param pre_ping: If true, test each pooled connection with ``SELECT 1`` before
        handing it out and replace it if the server has closed it. Costs one round
        trip per session; default False.
    :param reset_on_release: If true (default), reset a connection when it
        returns to the pool, so settings (``SET``, ``SET ROLE``), temporary tables,
        session advisory locks, ``LISTEN`` and open cursors of one session never reach
        the next (``DISCARD ALL`` without ``DEALLOCATE ALL``, so psycopg's prepared
        statements stay valid). Costs one round trip per session; False keeps the previous behavior.
    :param prepare_threshold: Passed to psycopg: number of executions after which a
        query is prepared on the server. None disables preparing, e.g. behind
        PgBouncer in transaction mode without prepared statement support. Default 5.
    :raises CaddixSessionError: If a profile with this name is already registered
        with different settings, or if settings are given without ``databasename``.
    :ivar configs: Read-only view of the profile names and their connection
        settings; each profile is read-only as well. Profiles can only be added
        through ``Setup(...)``.
    """
    _configs = {}
    configs = MappingProxyType(_configs)
    _lock = threading.Lock()

    def __init__(self, databasename=None, username=None, password=None, hostname=None, port=5432,
                 name='default', connect_timeout=10, verbose=False,
                 application_name='python', ttl=10, max_connections=10,
                 default_rowfactory=dict_row, cursor_factory=None, client_encoding=None,
                 options=None, pre_ping=False, reset_on_release=True, prepare_threshold=5):
        if databasename is None:
            given = locals()
            changed = [key for key, param in inspect.signature(Configs.__init__).parameters.items()
                       if key not in ('self', 'databasename') and given[key] != param.default]
            if changed:
                raise CaddixSessionError(
                    f"databasename is required to register a profile (got {', '.join(changed)} without it)"
                )
            return

        if cursor_factory is not None:
            default_rowfactory = cursor_factory
        profile = {
            'dbname': databasename,
            'user': username,
            'dsn': make_conninfo(
                dbname=databasename,
                user=username,
                password=password,
                host=hostname,
                port=port,
                connect_timeout=connect_timeout,
                application_name=application_name,
                client_encoding=client_encoding,
                options=options
            ),
            'ttl': ttl,
            'default_rowfactory': default_rowfactory,
            'max_connections': max_connections,
            'verbose': verbose,
            'pre_ping': pre_ping,
            'reset_on_release': reset_on_release,
            'prepare_threshold': prepare_threshold
        }
        with self._lock:
            existing = self._configs.get(name)
            if existing is None:
                self._configs[name] = MappingProxyType(profile)
                return
        changed = self._changed_settings(existing, profile)
        if changed:
            raise CaddixSessionError(
                f"Database configuration '{name}' is already registered with different settings "
                f"({', '.join(changed)}). A profile name keeps the settings of its first registration "
                f"and its connection pool; register other settings under a different name."
            )

    # Profile/DSN keys -> Setup parameter names, for error messages (values are never shown).
    _PARAM_NAMES = {'dbname': 'databasename', 'user': 'username', 'host': 'hostname',
                    'default_rowfactory': 'default_rowfactory/cursor_factory'}

    @classmethod
    def _changed_settings(cls, old, new):
        """Return the Setup parameter names whose values differ between two profiles."""
        old_dsn, new_dsn = conninfo_to_dict(old['dsn']), conninfo_to_dict(new['dsn'])
        keys = [key for key in sorted(old_dsn.keys() | new_dsn.keys()) if old_dsn.get(key) != new_dsn.get(key)]
        keys += [key for key in new if key not in ('dsn', 'dbname', 'user', 'default_rowfactory')
                 and old.get(key) != new[key]]
        if _callable_key(old['default_rowfactory']) != _callable_key(new['default_rowfactory']):
            keys.append('default_rowfactory')
        return [cls._PARAM_NAMES.get(key, key) for key in keys]

    def __getitem__(self, item):
        return self.configs[item]

    def __setitem__(self, key, value):
        raise CaddixSessionError(
            f"Database configuration '{key}' cannot be assigned directly. "
            f"Register profiles with caddix.Setup(...)."
        )

    def __contains__(self, item):
        return item in self.configs

    def __len__(self):
        return len(self.configs)

    def get(self, item, default=None):
        return self.configs.get(item, default)


def _callable_key(obj, depth=0):
    """Describe a row factory by name, code and closure instead of identity.

    ``class_row(User)`` creates a new function on every call, and a module run
    twice (as ``__main__`` and by its name) defines ``User`` again. Both must
    count as the same setting, while ``class_row(Order)`` or a factory with
    different code must not. Module names are ignored on purpose: they differ
    between ``__main__`` and the imported module.
    """
    if depth > 4:
        return ('deep',)
    if isinstance(obj, type):
        return ('class', obj.__qualname__)
    if isinstance(obj, functools.partial):
        return ('partial', _callable_key(obj.func, depth + 1),
                tuple(_callable_key(arg, depth + 1) for arg in obj.args),
                tuple(sorted((k, _callable_key(v, depth + 1)) for k, v in obj.keywords.items())))
    code = getattr(obj, '__code__', None)
    if code is not None:
        cells = []
        for cell in obj.__closure__ or ():
            try:
                cells.append(_callable_key(cell.cell_contents, depth + 1))
            except ValueError:  # empty cell
                cells.append(('empty',))
        return ('function', obj.__qualname__, code, tuple(cells))
    return ('value', obj)
