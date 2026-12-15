import os
import runpy
import tempfile
import types
import time
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row, tuple_row

import caddix
from testhelpers import TEST_PORT, fresh_setup
from caddix.config import Configs
from caddix.pool import PGPool


class TestConfigAndPool(unittest.TestCase):

    def test_setup_single_and_multi_config(self):
        # Default config (without verbose -> defaults to False)
        fresh_setup(
            databasename='caddix',
            hostname='localhost',
            username='caddix',
            password='caddix',
            ttl=5,
            max_connections=3
        )
        self.assertIn('default', caddix.Setup.configs)
        self.assertEqual(caddix.Setup.configs['default']['dbname'], 'caddix')
        self.assertEqual(caddix.Setup.configs['default']['user'], 'caddix')
        self.assertEqual(caddix.Setup.configs['default']['max_connections'], 3)
        self.assertEqual(caddix.Setup.configs['default']['ttl'], 5)
        self.assertEqual(caddix.Setup.configs['default']['verbose'], False)

        # Secondary named config with explicit verbose=True
        fresh_setup(
            name='analytics_db',
            databasename='caddix',
            hostname='localhost',
            username='caddix',
            password='caddix',
            verbose=True,
            ttl=10,
            max_connections=10,
            cursor_factory=tuple_row
        )
        self.assertIn('analytics_db', caddix.Setup.configs)
        self.assertEqual(caddix.Setup.configs['analytics_db']['verbose'], True)
        self.assertEqual(caddix.Setup.configs['analytics_db']['default_rowfactory'], tuple_row)

    def test_dsn_escaping_special_characters(self):
        password = 'complex\'password"with spaces & symbols @#$% =x'
        fresh_setup(name='complex_auth', databasename='caddix', hostname='localhost', username='caddix',
                    password=password, verbose=True)
        parsed = conninfo_to_dict(caddix.Setup.configs['complex_auth']['dsn'])
        self.assertEqual(parsed['password'], password)
        self.assertEqual((parsed['user'], parsed['dbname'], parsed['host']), ('caddix', 'caddix', 'localhost'))

    def test_defaults_and_unset_values(self):
        fresh_setup(name='defaults_only', databasename='caddix')
        cnf = caddix.Setup.configs['defaults_only']
        parsed = conninfo_to_dict(cnf['dsn'])
        # None values are left to libpq, not written as empty strings
        for key in ('user', 'password', 'host', 'options', 'client_encoding'):
            self.assertNotIn(key, parsed)
        self.assertEqual(parsed['port'], '5432')
        self.assertEqual(parsed['connect_timeout'], '10')
        self.assertEqual((cnf['ttl'], cnf['max_connections'], cnf['verbose'], cnf['pre_ping']), (10, 10, False, False))
        self.assertIs(cnf['default_rowfactory'], dict_row)

    def test_optional_client_encoding_in_dsn(self):
        from psycopg.conninfo import conninfo_to_dict

        fresh_setup(name='encoding_default', databasename='caddix')
        fresh_setup(name='encoding_explicit', databasename='caddix', client_encoding='WIN1252')

        self.assertNotIn('client_encoding', conninfo_to_dict(Configs.configs['encoding_default']['dsn']))
        self.assertEqual(conninfo_to_dict(Configs.configs['encoding_explicit']['dsn'])['client_encoding'], 'WIN1252')

    def test_configs_store_dict_interface(self):
        fresh_setup(name='dict_iface', databasename='db1')
        configs = Configs()
        self.assertIn('dict_iface', configs)
        self.assertEqual(configs['dict_iface']['dbname'], 'db1')
        self.assertEqual(configs.get('missing_profile'), None)
        self.assertEqual(len(configs), len(Configs.configs))

        # Direct assignment is blocked for new and existing names
        for key in ('primary', 'dict_iface'):
            with self.assertRaises(caddix.CaddixSessionError):
                configs[key] = {'dbname': 'other', 'dsn': 'dbname=other'}
        self.assertNotIn('primary', configs)
        self.assertEqual(configs['dict_iface']['dbname'], 'db1')

        # The class-level registry is a read-only view
        for registry in (caddix.Setup.configs, configs.configs):
            with self.assertRaises(TypeError):
                registry['primary'] = {'dbname': 'other'}
            with self.assertRaises(AttributeError):
                registry.pop('dict_iface')
        self.assertEqual(caddix.Setup.configs['dict_iface']['dbname'], 'db1')

        # Each registered profile is read-only as well
        original_dsn = caddix.Setup.configs['dict_iface']['dsn']
        with self.assertRaises(TypeError):
            caddix.Setup.configs['dict_iface']['dsn'] = 'dbname=evil'
        self.assertEqual(caddix.Setup.configs['dict_iface']['dsn'], original_dsn)

    @staticmethod
    def _pid(profile):
        with caddix.DatabaseSession(profile) as db:
            return db.execute_fetchscalar("SELECT pg_backend_pid()")

    def test_pool_reuses_open_connection(self):
        fresh_setup(name='pool_test', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=5, ttl=10)
        first = self._pid('pool_test')
        self.assertEqual([self._pid('pool_test') for _ in range(5)], [first] * 5)

    def test_ttl_is_absolute_age_not_idle_time(self):
        fresh_setup(name='pool_ttl_test', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=5, ttl=1.0)
        first = self._pid('pool_ttl_test')
        time.sleep(0.6)
        # Still younger than ttl: reused, and this use does not reset the age
        self.assertEqual(self._pid('pool_ttl_test'), first)
        time.sleep(0.6)
        # Older than ttl although it was used 0.6 s ago: replaced
        self.assertNotEqual(self._pid('pool_ttl_test'), first)

    def test_expired_connection_is_closed_not_leaked(self):
        fresh_setup(name='pool_ttl_close', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=5, ttl=0.2)
        with caddix.DatabaseSession('pool_ttl_close') as db:
            old_con = db.con
        time.sleep(0.3)
        with caddix.DatabaseSession('pool_ttl_close') as db:
            self.assertIsNot(db.con, old_con)
        self.assertTrue(old_con.closed)

    def test_pool_never_waits_and_keeps_at_most_max_connections_idle(self):
        fresh_setup(name='pool_limit', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=2)
        sessions = [caddix.DatabaseSession('pool_limit') for _ in range(4)]
        pids = {s.execute_fetchscalar("SELECT pg_backend_pid()") for s in sessions}
        self.assertEqual(len(pids), 4)      # four active connections despite max_connections=2
        connections = [s.con for s in sessions]
        for s in sessions:
            s.close()
        self.assertEqual(PGPool.queues['pool_limit'].qsize(), 2)
        self.assertEqual([c.closed for c in connections], [False, False, True, True])

    def test_dirty_connection_is_rolled_back_before_reuse(self):
        fresh_setup(name='pool_dirty', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=1)
        # Bypass the session (which rolls back on close) and return a connection mid-transaction
        pool = PGPool('pool_dirty')
        pool.con.execute("SELECT 1")
        self.assertNotEqual(pool.con.info.transaction_status, psycopg.pq.TransactionStatus.IDLE)
        pool.release(pool.con, pool.expire)
        with caddix.DatabaseSession('pool_dirty') as db:
            self.assertIs(db.con, pool.con)
            self.assertEqual(db.con.info.transaction_status, psycopg.pq.TransactionStatus.IDLE)

    def test_closed_connection_is_not_returned_to_pool(self):
        fresh_setup(name='pool_closed', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=3)
        with caddix.DatabaseSession('pool_closed') as db:
            db.con.close()
        self.assertEqual(PGPool.queues['pool_closed'].qsize(), 0)
        with caddix.DatabaseSession('pool_closed') as db:
            self.assertEqual(db.execute_fetchscalar("SELECT 1"), 1)

    def test_unknown_profile_raises_session_error_everywhere(self):
        for factory in (PGPool, caddix.DatabaseSession):
            with self.assertRaises(caddix.CaddixSessionError) as ctx:
                factory('no_such_profile_for_pool')
            self.assertIn('no_such_profile_for_pool', str(ctx.exception))

    def test_pool_thread_safety(self):
        fresh_setup(name='pool_thread_test', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=4, ttl=10)

        def worker(n):
            pids = []
            for i in range(20):
                with caddix.DatabaseSession('pool_thread_test') as db:
                    self.assertEqual(db.execute_fetchscalar("SELECT %s::int", (n * 100 + i,)), n * 100 + i)
                    pids.append(db.execute_fetchscalar("SELECT pg_backend_pid()"))
            return pids

        with ThreadPoolExecutor(max_workers=8) as executor:
            # .result() re-raises any exception or failed assertion from a worker thread
            all_pids = [pid for future in [executor.submit(worker, n) for n in range(8)]
                        for pid in future.result()]

        self.assertEqual(len(all_pids), 160)
        # Connections were reused across threads, and the pool never holds more than max_connections
        self.assertLess(len(set(all_pids)), 160)
        self.assertLessEqual(PGPool.queues['pool_thread_test'].qsize(), 4)

    def test_same_name_identical_settings_is_accepted(self):
        settings = dict(name='dup_same', databasename='caddix', hostname='localhost', port=TEST_PORT,
                        username='caddix', password='caddix', max_connections=2)
        fresh_setup(**settings)
        profile = Configs.configs['dup_same']
        with caddix.DatabaseSession('dup_same') as db:
            pooled = db.con

        # Code that runs twice (module imported twice, startup hook per app) registers again: no-op
        caddix.Setup(**settings)
        caddix.Setup(**dict(settings, cursor_factory=dict_row))  # same effective row factory
        self.assertIs(Configs.configs['dup_same'], profile)
        with caddix.DatabaseSession('dup_same') as db:
            self.assertIs(db.con, pooled)

    def test_same_name_different_settings_is_rejected(self):
        settings = dict(name='dup_diff', databasename='caddix', hostname='localhost', port=TEST_PORT,
                        username='caddix', password='caddix', max_connections=2)
        fresh_setup(**settings)
        profile = Configs.configs['dup_diff']
        with caddix.DatabaseSession('dup_diff') as db:
            pooled = db.con

        cases = [({'max_connections': 5}, ['max_connections']),
                 ({'hostname': '127.0.0.1', 'port': 5433}, ['hostname', 'port']),
                 ({'password': 'top-secret-pw'}, ['password']),
                 ({'options': '-c statement_timeout=1000'}, ['options']),
                 ({'cursor_factory': tuple_row}, ['default_rowfactory/cursor_factory'])]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                with self.assertRaises(caddix.CaddixSessionError) as ctx:
                    caddix.Setup(**dict(settings, **changes))
                message = str(ctx.exception)
                self.assertIn("'dup_diff' is already registered with different settings", message)
                self.assertIn(f"({', '.join(expected)})", message)
                self.assertNotIn('top-secret-pw', message)

        # Original profile and its open pooled connection stay untouched
        self.assertIs(Configs.configs['dup_diff'], profile)
        with caddix.DatabaseSession('dup_diff') as db:
            self.assertIs(db.con, pooled)

    def test_concurrent_identical_setup_registers_once(self):
        settings = dict(name='dup_threads', databasename='caddix', hostname='localhost', port=TEST_PORT,
                        username='caddix', password='caddix')
        Configs._configs.pop('dup_threads', None)
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(caddix.Setup, **settings) for _ in range(32)]
            for future in futures:
                future.result()
        self.assertEqual(Configs.configs['dup_threads']['dbname'], 'caddix')

    def test_module_imported_twice_registers_once(self):
        # `python main.py` that calls uvicorn.run("main:app") runs main.py as __main__ and again as main
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'app_main.py')
            with open(path, 'w') as f:
                f.write("import caddix\n"
                        f"caddix.Setup(name='dup_import', databasename='caddix', hostname='localhost', port={TEST_PORT},\n"
                        "             username='caddix', password='caddix')\n")
            Configs._configs.pop('dup_import', None)
            runpy.run_path(path, run_name='__main__')
            runpy.run_path(path, run_name='app_main')
        with caddix.DatabaseSession('dup_import') as db:
            self.assertEqual(db.execute_fetchscalar("SELECT 1"), 1)

    def test_module_with_row_factory_imported_twice(self):
        # class_row(User) is a new function each time, and the second run defines User again
        source = ("from dataclasses import dataclass\n"
                  "import caddix\n"
                  "from psycopg.rows import class_row\n"
                  "@dataclass\n"
                  "class User:\n"
                  "    id: int\n"
                  "    name: str\n"
                  f"caddix.Setup(name='dup_rowfactory', databasename='caddix', hostname='localhost', port={TEST_PORT},\n"
                  "             username='caddix', password='caddix', default_rowfactory=class_row({cls}))\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'app_rf.py')
            with open(path, 'w') as f:
                f.write(source.format(cls='User'))
            Configs._configs.pop('dup_rowfactory', None)
            runpy.run_path(path, run_name='__main__')
            runpy.run_path(path, run_name='app_rf')
            with caddix.DatabaseSession('dup_rowfactory') as db:
                row = db.execute_fetchone("SELECT 1 AS id, 'a' AS name")
                self.assertEqual((type(row).__name__, row.id, row.name), ('User', 1, 'a'))
            # A different class is still a conflict
            with open(path, 'w') as f:
                f.write(source.replace("class User:", "class Order:").format(cls='Order'))
            with self.assertRaises(caddix.CaddixSessionError) as ctx:
                runpy.run_path(path, run_name='app_rf')
            self.assertIn('(default_rowfactory/cursor_factory)', str(ctx.exception))

    def test_row_factory_comparison(self):
        from caddix.config import _callable_key
        from dataclasses import dataclass
        import functools
        from psycopg.rows import class_row, kwargs_row

        @dataclass
        class A:
            x: int

        @dataclass
        class B:
            x: int

        def f(**kw):
            return kw

        def g(**kw):
            return dict(kw)

        same = [(class_row(A), class_row(A)), (kwargs_row(f), kwargs_row(f)), (dict_row, dict_row),
                (functools.partial(class_row, A), functools.partial(class_row, A))]
        different = [(class_row(A), class_row(B)), (kwargs_row(f), kwargs_row(g)), (dict_row, tuple_row),
                     ((lambda cur: 1), (lambda cur: 2))]
        for a, b in same:
            self.assertEqual(_callable_key(a), _callable_key(b))
        for a, b in different:
            self.assertNotEqual(_callable_key(a), _callable_key(b))

    def test_connection_errors_are_wrapped(self):
        fresh_setup(name='unreachable', databasename='caddix', hostname='127.0.0.1', port=1,
                    username='caddix', password='very-secret-pw', connect_timeout=2, verbose=True)
        with self.assertRaises(caddix.CaddixError) as ctx:
            caddix.DatabaseSession('unreachable')
        self.assertIsInstance(ctx.exception.orig, psycopg.OperationalError)
        self.assertNotIn('very-secret-pw', str(ctx.exception))  # never the DSN, even with verbose
        with self.assertRaises(caddix.CaddixError) as ctx:
            PGPool.single_connect(types.SimpleNamespace(configname='unreachable'))
        self.assertIsInstance(ctx.exception.orig, psycopg.OperationalError)
        self.assertNotIn('very-secret-pw', str(ctx.exception))

    def test_setup_without_databasename(self):
        before = dict(Configs.configs)
        # Without any arguments: read-only accessor, nothing registered
        accessor = caddix.Setup()
        self.assertEqual(len(accessor), len(before))
        self.assertEqual(dict(Configs.configs), before)
        # Settings without databasename are a configuration error, not a silent no-op
        for kwargs in ({'name': 'no_db_profile'}, {'hostname': 'db.example'}, {'port': 5433}, {'pre_ping': True}):
            with self.assertRaises(caddix.CaddixSessionError) as ctx:
                caddix.Setup(**kwargs)
            self.assertIn(next(iter(kwargs)), str(ctx.exception))
        self.assertEqual(dict(Configs.configs), before)

    def _terminate_backend(self, profile, pid):
        # Simulates a server restart / idle timeout for one pooled connection
        with psycopg.connect(Configs.configs[profile]['dsn']) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
            admin.commit()
        time.sleep(0.2)

    def test_pre_ping_replaces_connection_closed_by_server(self):
        fresh_setup(name='ping_on', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=1, pre_ping=True)
        with caddix.DatabaseSession('ping_on') as db:
            old_pid = db.execute_fetchscalar("SELECT pg_backend_pid()")
        self._terminate_backend('ping_on', old_pid)

        with caddix.DatabaseSession('ping_on') as db:
            new_pid = db.execute_fetchscalar("SELECT pg_backend_pid()")
        self.assertNotEqual(new_pid, old_pid)

        # A live connection is still reused with pre_ping enabled
        with caddix.DatabaseSession('ping_on') as db:
            self.assertEqual(db.execute_fetchscalar("SELECT pg_backend_pid()"), new_pid)

    def test_without_pre_ping_dead_connection_fails_once(self):
        fresh_setup(name='ping_off', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=1)
        self.assertFalse(Configs.configs['ping_off']['pre_ping'])
        with caddix.DatabaseSession('ping_off') as db:
            old_pid = db.execute_fetchscalar("SELECT pg_backend_pid()")
        self._terminate_backend('ping_off', old_pid)

        with self.assertRaises(caddix.CaddixError):
            with caddix.DatabaseSession('ping_off') as db:
                db.execute("SELECT 1")
        with caddix.DatabaseSession('ping_off') as db:
            self.assertNotEqual(db.execute_fetchscalar("SELECT pg_backend_pid()"), old_pid)

    def test_options_set_server_parameters(self):
        fresh_setup(name='with_options', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', options='-c statement_timeout=1234 -c lock_timeout=567')
        with caddix.DatabaseSession('with_options') as db:
            self.assertEqual(db.execute_fetchscalar("SHOW statement_timeout"), '1234ms')
            self.assertEqual(db.execute_fetchscalar("SHOW lock_timeout"), '567ms')


if __name__ == '__main__':
    unittest.main()
