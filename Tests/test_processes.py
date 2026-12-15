import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

import psycopg

import caddix
from testhelpers import TEST_PORT, fresh_setup
from caddix.base import DatabaseSession, CaddixSessionError
from caddix.config import Configs
from caddix.pool import PGPool

PROFILE = dict(databasename='caddix', hostname='localhost', port=TEST_PORT, username='caddix', password='caddix')


def backend_pid(profile='fork_test'):
    with DatabaseSession(profile) as db:
        return db.execute_fetchscalar("SELECT pg_backend_pid()")


def run_in_child(fn, timeout=30):
    """Run fn in a forked child and return its JSON result; fail on error or hang."""
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            os.close(read_fd)
            payload = json.dumps(fn()).encode()
            os.write(write_fd, payload)
            code = 0
        finally:
            os._exit(code)
    os.close(write_fd)
    deadline = time.monotonic() + timeout
    while True:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
        if time.monotonic() > deadline:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            os.close(read_fd)
            raise AssertionError('forked child hung (deadlock?)')
        time.sleep(0.01)
    with os.fdopen(read_fd, 'rb') as pipe:
        data = pipe.read()
    if os.waitstatus_to_exitcode(status) != 0:
        raise AssertionError('forked child failed')
    return json.loads(data)


@unittest.skipUnless(hasattr(os, 'fork'), 'fork() is not available on this platform')
class TestFork(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        fresh_setup(name='fork_test', application_name='fork_test_app', **PROFILE)
        with DatabaseSession('fork_test') as db:
            db.execute("DROP TABLE IF EXISTS fork_rows")
            db.execute("CREATE TABLE fork_rows (id serial PRIMARY KEY, note text)")
            db.commit()

    def test_child_gets_own_connection_and_parent_keeps_its(self):
        parent = backend_pid()
        child = run_in_child(lambda: [backend_pid(), backend_pid()])
        self.assertNotEqual(child[0], parent)
        self.assertEqual(child[0], child[1])  # the child pools its own connection
        self.assertEqual(backend_pid(), parent)  # parent's pooled connection survived

    def test_child_close_all_and_exit_do_not_touch_parent(self):
        parent = backend_pid()
        # Inherited idle connections are not the child's: nothing to close
        self.assertEqual(run_in_child(lambda: PGPool.close_all()), 0)
        self.assertEqual(run_in_child(lambda: (backend_pid(), PGPool.close_all())[1]), 1)
        self.assertEqual(backend_pid(), parent)

    def test_parent_and_children_concurrently(self):
        backend_pid()  # make sure the parent has an idle pooled connection to inherit

        def hammer():
            wrong = 0
            for i in range(200):
                with DatabaseSession('fork_test') as db:
                    if db.execute_fetchscalar("SELECT %s::text", (f"{os.getpid()}-{i}",)) != f"{os.getpid()}-{i}":
                        wrong += 1
            return wrong

        children = []
        for _ in range(4):
            read_fd, write_fd = os.pipe()
            pid = os.fork()
            if pid == 0:
                code = 1
                try:
                    os.close(read_fd)
                    os.write(write_fd, str(hammer()).encode())
                    code = 0
                finally:
                    os._exit(code)
            os.close(write_fd)
            children.append((pid, read_fd))
        parent_wrong = hammer()
        for pid, read_fd in children:
            with os.fdopen(read_fd, 'rb') as pipe:
                self.assertEqual(pipe.read(), b'0')
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertEqual(parent_wrong, 0)

    def test_session_open_across_fork(self):
        db = DatabaseSession('fork_test')
        db.insert('fork_rows', note='uncommitted-before-fork')

        def child():
            errors = []
            for call in (lambda: db.execute("SELECT 1"), db.commit, db.rollback,
                         lambda: db.select_all('fork_rows'), lambda: db.exists('fork_rows'),
                         lambda: db.insert_batch('fork_rows', [{'note': 'x'}])):
                try:
                    call()
                except CaddixSessionError as e:
                    errors.append('another process' in str(e))
            db.close()  # must not roll back the parent's transaction
            db.close()
            return errors

        self.assertEqual(run_in_child(child), [True] * 6)
        # Parent's transaction is intact and still uncommitted work is visible and committable
        self.assertTrue(db.exists('fork_rows', note='uncommitted-before-fork'))
        db.commit()
        db.close()
        with DatabaseSession('fork_test') as check:
            self.assertTrue(check.exists('fork_rows', note='uncommitted-before-fork'))

    def test_fork_while_locks_are_held(self):
        backend_pid()
        idle = PGPool.queues['fork_test']
        # Simulate other parent threads being inside Setup and inside the pool at fork time
        with Configs._lock, idle.mutex:
            def child():
                fresh_setup(name='fork_child_only', **PROFILE)
                caddix.Setup(name='fork_child_only', **PROFILE)  # identical again: no-op
                return [backend_pid('fork_child_only'), backend_pid('fork_test'), PGPool.close_all()]
            pids = run_in_child(child, timeout=15)
        self.assertEqual(pids[2], 2)
        self.assertNotIn('fork_child_only', Configs.configs)  # child registrations stay in the child
        self.assertNotIn(backend_pid(), pids[:2])

    def test_nested_fork(self):
        parent = backend_pid()

        def child():
            mine = backend_pid()
            return [mine, run_in_child(backend_pid), backend_pid()]

        child_pid, grandchild_pid, child_again = run_in_child(child)
        self.assertEqual(len({parent, child_pid, grandchild_pid}), 3)
        self.assertEqual(child_again, child_pid)
        self.assertEqual(backend_pid(), parent)

    def test_many_short_lived_children(self):
        parent = backend_pid()
        query = ("SELECT array_agg(pid ORDER BY pid) FROM pg_stat_activity "
                 "WHERE application_name = 'fork_test_app' AND pid <> pg_backend_pid()")
        with psycopg.connect(Configs.configs['fork_test']['dsn']) as admin:
            before = admin.execute(query).fetchone()[0]
            children = {run_in_child(backend_pid) for _ in range(25)}
            self.assertEqual(len(children), 25)
            self.assertNotIn(parent, children)
            # Children's connections end with them; the parent's pooled ones are untouched
            for _ in range(100):
                if admin.execute(query).fetchone()[0] == before:
                    break
                time.sleep(0.05)
            self.assertEqual(admin.execute(query).fetchone()[0], before)
        self.assertEqual(backend_pid(), parent)


class TestCloseAll(unittest.TestCase):

    def test_close_all_closes_idle_connections_only(self):
        fresh_setup(name='close_a', max_connections=5, **PROFILE)
        fresh_setup(name='close_b', **PROFILE)
        sessions = [DatabaseSession('close_a') for _ in range(3)]
        busy = DatabaseSession('close_a')
        for s in sessions:
            s.close()
        with DatabaseSession('close_b'):
            pass
        idle = [con for con, _ in list(PGPool.queues['close_a'].queue)]

        self.assertEqual(PGPool.close_all('close_a'), 3)
        self.assertTrue(all(con.closed for con in idle))
        self.assertEqual(PGPool.queues['close_b'].qsize(), 1)  # other profile untouched
        # A connection in use keeps working and returns to the pool afterwards
        self.assertEqual(busy.execute_fetchscalar("SELECT 1"), 1)
        busy.close()
        self.assertEqual(PGPool.queues['close_a'].qsize(), 1)
        self.assertGreaterEqual(PGPool.close_all(), 2)  # all profiles (other test profiles included)
        self.assertEqual(PGPool.queues['close_a'].qsize() + PGPool.queues['close_b'].qsize(), 0)
        self.assertEqual(PGPool.close_all(), 0)
        with DatabaseSession('close_a') as db:  # pool refills on demand
            self.assertEqual(db.execute_fetchscalar("SELECT 1"), 1)

    def test_close_all_unknown_profile(self):
        with self.assertRaises(CaddixSessionError):
            PGPool.close_all('no_such_profile')


def run_script(source, *flags):
    """Run a Python script in a fresh interpreter (as on Windows: no fork) and return the result."""
    port = int(os.environ.get('CADDIX_TEST_PORT', 5432))
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'script.py')
        with open(path, 'w') as f:
            f.write(textwrap.dedent(source).replace('{port}', str(port)))
        return subprocess.run([sys.executable, *flags, path], capture_output=True, text=True, timeout=120)


class TestCleanExit(unittest.TestCase):

    REPORT = """
        import atexit, os, sys

        def report():  # registered before caddix, so it runs after caddix's exit handler
            from caddix.pool import PGPool
            idle = [con for q in PGPool.queues.values() for con, _ in list(q.queue)]
            print(os.getpid() == parent and "parent" or "child", "idle-open-at-exit",
                  sum(not con.closed for con in idle), flush=True)

        parent = os.getpid()
        atexit.register(report)
        import caddix
        caddix.Setup(databasename='caddix', hostname='localhost', username='caddix',
                     password='caddix', port={port})
        def use():
            with caddix.DatabaseSession() as db:
                return db.execute_fetchscalar("SELECT 1")
    """

    def test_idle_connections_closed_at_exit(self):
        result = run_script(textwrap.dedent(self.REPORT) + textwrap.dedent("""
            sessions = [caddix.DatabaseSession() for _ in range(3)]
            for s in sessions:
                s.close()
            print("used", use(), flush=True)
        """), '-X', 'dev')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ['used', '1', 'parent', 'idle-open-at-exit', '0'])
        self.assertNotIn('ResourceWarning', result.stderr)

    @unittest.skipUnless(hasattr(os, 'fork'), 'fork() is not available on this platform')
    def test_no_resource_warnings_at_exit_and_after_fork(self):
        result = run_script(textwrap.dedent(self.REPORT) + textwrap.dedent("""
            open_session = caddix.DatabaseSession()
            use()  # a second connection, idle in the pool at fork time
            pid = os.fork()
            if pid == 0:
                use()
                open_session.close()
                sys.exit(0)  # normal interpreter exit: atexit and garbage collection run
            _, status = os.waitpid(pid, 0)
            open_session.close()
            print("child", os.waitstatus_to_exitcode(status), "parent", use(), flush=True)
        """), '-X', 'dev')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(result.stdout.split('\n')),
                         ['', 'child 0 parent 1', 'child idle-open-at-exit 0', 'parent idle-open-at-exit 0'])
        self.assertNotIn('ResourceWarning', result.stderr)
        self.assertNotIn('Traceback', result.stderr)


class TestSpawn(unittest.TestCase):
    """The only start method on Windows (and the default on macOS)."""

    def test_spawned_workers_use_own_connections(self):
        result = run_script("""
            import multiprocessing as mp, os, pickle, caddix

            caddix.Setup(databasename='caddix', hostname='localhost', username='caddix',
                         password='caddix', port={port})  # runs again in every spawned child

            def task(i):
                with caddix.DatabaseSession() as db:
                    ok = db.execute_fetchscalar("SELECT %s::int", (i,)) == i
                    return ok, db.execute_fetchscalar("SELECT pg_backend_pid()"), os.getpid()

            if __name__ == '__main__':
                with caddix.DatabaseSession() as db:
                    parent = db.execute_fetchscalar("SELECT pg_backend_pid()")
                with mp.get_context('spawn').Pool(3, maxtasksperchild=40) as pool:
                    results = pool.map(task, range(300), chunksize=5)
                print("correct", sum(r[0] for r in results))
                print("parent-backend-used", parent in {r[1] for r in results})
                print("several-workers", len({r[2] for r in results}) > 1)
                with caddix.DatabaseSession() as db:
                    try:
                        pickle.dumps(db)  # a session can never be sent to another process
                        print("session-picklable True")
                    except TypeError:
                        print("session-picklable False")
                    print("parent-session-ok", db.execute_fetchscalar("SELECT 1"))
        """, '-X', 'dev', '-W', 'ignore::DeprecationWarning')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split('\n')[:-1],
                         ['correct 300', 'parent-backend-used False', 'several-workers True',
                          'session-picklable False', 'parent-session-ok 1'])
        self.assertNotIn('ResourceWarning', result.stderr)


if __name__ == '__main__':
    unittest.main()
