import threading
import unittest

import psycopg
from psycopg.rows import tuple_row
from psycopg.pq import TransactionStatus

import caddix
from testhelpers import fresh_setup
from caddix.base import DatabaseSession, CaddixError, CaddixSessionError
from caddix.utils import get_column_names


class TestSessionBasics(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        fresh_setup(
            databasename='caddix',
            hostname='localhost',
            username='caddix',
            password='caddix',
            verbose=True
        )

    def setUp(self):
        with DatabaseSession() as db:
            db.execute("DROP TABLE IF EXISTS test_session_table CASCADE")
            db.execute("""
                CREATE TABLE test_session_table (
                    id serial primary key,
                    title text,
                    is_active bool default true,
                    score int,
                    notes text
                )
            """)
            db.execute("INSERT INTO test_session_table (title, is_active, score, notes) VALUES ('Item A', true, 100, 'first')")
            db.execute("INSERT INTO test_session_table (title, is_active, score, notes) VALUES ('Item B', false, 200, 'second')")
            db.execute("INSERT INTO test_session_table (title, is_active, score, notes) VALUES ('Item C', true, 300, 'third')")
            db.execute("INSERT INTO test_session_table (title, is_active, score, notes) VALUES ('Item D', true, 400, 'fourth')")
            db.commit()

    def test_context_manager_auto_rollback(self):
        with DatabaseSession() as db:
            db.execute("INSERT INTO test_session_table (title, is_active, score) VALUES ('Uncommitted', true, 999)")
            # Exiting without db.commit()

        # In a new session, verify the record was rolled back
        with DatabaseSession() as db:
            db.execute("SELECT * FROM test_session_table WHERE title = 'Uncommitted'")
            self.assertIsNone(db.fetchone())

    def test_explicit_commit_persists_data(self):
        with DatabaseSession() as db:
            db.execute("INSERT INTO test_session_table (title, is_active, score) VALUES ('Committed', true, 777)")
            db.commit()

        with DatabaseSession() as db:
            db.execute("SELECT score FROM test_session_table WHERE title = 'Committed'")
            self.assertEqual(db.fetchscalar(), 777)

    def test_manual_rollback(self):
        with DatabaseSession() as db:
            db.execute("INSERT INTO test_session_table (title, is_active, score) VALUES ('WillRollback', true, 888)")
            db.rollback()
            db.execute("SELECT * FROM test_session_table WHERE title = 'WillRollback'")
            self.assertIsNone(db.fetchone())

    def test_raw_fetch_methods(self):
        with DatabaseSession() as db:
            db.execute("SELECT * FROM test_session_table ORDER BY id")
            
            # fetchone
            first = db.fetchone()
            self.assertEqual(first['title'], 'Item A')
            self.assertEqual(first['score'], 100)

            # fetchmany
            next_two = db.fetchmany(2)
            self.assertEqual(len(next_two), 2)
            self.assertEqual(next_two[0]['title'], 'Item B')
            self.assertEqual(next_two[1]['title'], 'Item C')

            # fetchall remainder
            rest = db.fetchall()
            self.assertEqual(len(rest), 1)
            self.assertEqual(rest[0]['title'], 'Item D')

    def test_fetchscalar_and_fetchlist(self):
        with DatabaseSession() as db:
            # fetchscalar
            db.execute("SELECT score FROM test_session_table WHERE id = 1")
            self.assertEqual(db.fetchscalar(), 100)

            # fetchlist
            db.execute("SELECT title FROM test_session_table ORDER BY id")
            self.assertEqual(db.fetchlist(), ['Item A', 'Item B', 'Item C', 'Item D'])

    def test_fetchdict(self):
        with DatabaseSession() as db:
            db.execute("SELECT title, score FROM test_session_table ORDER BY id")
            d = db.fetchdict()
            self.assertEqual(d, {
                'Item A': 100,
                'Item B': 200,
                'Item C': 300,
                'Item D': 400
            })

    def test_execute_and_fetch_convenience_methods(self):
        with DatabaseSession() as db:
            # execute_fetchone
            one = db.execute_fetchone("SELECT * FROM test_session_table WHERE id = 2")
            self.assertEqual(one['title'], 'Item B')

            # execute_fetchall
            all_rows = db.execute_fetchall("SELECT * FROM test_session_table ORDER BY id")
            self.assertEqual(len(all_rows), 4)

            # execute_fetchmany
            many_rows = db.execute_fetchmany("SELECT * FROM test_session_table ORDER BY id", 3)
            self.assertEqual(len(many_rows), 3)

            # execute_fetchscalar
            scalar = db.execute_fetchscalar("SELECT COUNT(*) FROM test_session_table")
            self.assertEqual(scalar, 4)

            # execute_fetchlist
            lst = db.execute_fetchlist("SELECT score FROM test_session_table ORDER BY id")
            self.assertEqual(lst, [100, 200, 300, 400])

            # execute_fetchdict
            dct = db.execute_fetchdict("SELECT title, score FROM test_session_table ORDER BY id")
            self.assertEqual(dct['Item C'], 300)

    def test_parameterized_queries_safety(self):
        with DatabaseSession() as db:
            # Positional parameter
            db.execute("SELECT title FROM test_session_table WHERE score = %s", (200,))
            self.assertEqual(db.fetchscalar(), 'Item B')

            # Named parameter via kwargs
            db.execute("SELECT title FROM test_session_table WHERE score = %(sc)s AND is_active = %(act)s", sc=300, act=True)
            self.assertEqual(db.fetchscalar(), 'Item C')

    def test_schema_introspection_exists(self):
        with DatabaseSession() as db:
            self.assertTrue(db.exists('test_session_table'))
            self.assertTrue(db.exists('public.test_session_table'))
            self.assertTrue(db.exists('test_session_table', title='Item A'))
            self.assertFalse(db.exists('test_session_table', title='Non-Existent'))

    def test_missing_table_raises(self):
        # Also a differently cased name: identifiers are case-sensitive, "Test_Session_Table" does not exist
        for missing in ('non_existent_table_xyz', 'Test_Session_Table', 'public.non_existent_table_xyz'):
            for call in (lambda db: db.exists(missing), lambda db: db.exists(missing, title='x'),
                         lambda db: db.tabledesc(missing), lambda db: db.tabledesc(missing, asdict=True)):
                with DatabaseSession() as db:
                    with self.assertRaises(CaddixError) as ctx:
                        call(db)
                    self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedTable)

    def test_schema_introspection_tabledesc(self):
        with DatabaseSession() as db:
            desc_dict = db.tabledesc('test_session_table', asdict=True)
            self.assertIn('id', desc_dict)
            self.assertIn('title', desc_dict)
            self.assertIn('is_active', desc_dict)
            self.assertIn('score', desc_dict)
            self.assertEqual(desc_dict['score']['type'], 'integer')
            self.assertEqual(desc_dict['title']['type'], 'text')

            self.assertTrue(desc_dict['id']['primarykey'])
            self.assertTrue(desc_dict['id']['notnull'])
            self.assertIn('nextval', desc_dict['id']['default'])
            self.assertEqual(desc_dict['is_active']['default'], 'true')
            self.assertFalse(desc_dict['title']['notnull'])
            self.assertIsNone(desc_dict['title']['length'])
            self.assertEqual(desc_dict['score']['length'], 4)

            desc_rows = db.tabledesc('test_session_table', asdict=False)
            self.assertEqual([r['name'] for r in desc_rows], ['id', 'title', 'is_active', 'score', 'notes'])

    def test_tabledesc_one_row_per_column_with_several_constraints(self):
        # PostgreSQL 18 stores NOT NULL as constraints, and a column can be key and foreign key at once;
        # neither may duplicate rows or make the dict result depend on row order.
        with DatabaseSession() as db:
            db.execute("DROP TABLE IF EXISTS td_child, td_parent CASCADE")
            db.execute("CREATE TABLE td_parent (id int PRIMARY KEY, code text UNIQUE NOT NULL)")
            db.execute("CREATE TABLE td_child (id int PRIMARY KEY REFERENCES td_parent (id), "
                       "code text NOT NULL UNIQUE REFERENCES td_parent (code), gone int, note text DEFAULT 'x')")
            db.execute("ALTER TABLE td_child DROP COLUMN gone")
            rows = db.tabledesc('td_child')
            self.assertEqual([r['name'] for r in rows], ['id', 'code', 'note'])
            flags = {r['name']: (r['primarykey'], r['uniquekey'], r['foreignkey'], r['notnull']) for r in rows}
            self.assertEqual(flags, {'id': (True, False, True, True),
                                     'code': (False, True, True, True),
                                     'note': (False, False, False, False)})
            self.assertEqual(db.tabledesc('td_child', asdict=True)['note']['default'], "'x'::text")
            # Partitioned tables are described too
            db.execute("CREATE TABLE td_part (id int, at date) PARTITION BY RANGE (at)")
            self.assertEqual([r['name'] for r in db.tabledesc('public.td_part')], ['id', 'at'])
            # Views resolve too; unqualified names follow the search_path like queries do
            db.execute("CREATE SCHEMA td_other")
            db.execute("CREATE TABLE td_other.td_hidden (x int, \"Mixed\" text)")
            db.execute("CREATE VIEW td_view AS SELECT id, note FROM td_child")
            self.assertEqual([r['name'] for r in db.tabledesc('td_view')], ['id', 'note'])
            db.execute("SET LOCAL search_path TO td_other, public")
            self.assertEqual([r['name'] for r in db.tabledesc('td_hidden')], ['x', 'Mixed'])
            self.assertEqual(db.select_all('td_hidden'), [])

    def test_exists_missing_table_aborts_transaction_like_any_error(self):
        with DatabaseSession() as db:
            db.insert('test_session_table', title='Discarded-by-error')
            with self.assertRaises(CaddixError):
                db.exists('non_existent_table_xyz')
            self.assertEqual(db.con.info.transaction_status, TransactionStatus.INERROR)
            db.rollback()
            self.assertFalse(db.exists('test_session_table', title='Discarded-by-error'))

    def test_exists_in_aborted_transaction_raises_and_keeps_state(self):
        # No silent rollback: an aborted transaction stays aborted until the caller rolls back.
        with DatabaseSession() as db:
            with self.assertRaises(CaddixError) as ctx:
                db.execute("SELECT 1/0")
            self.assertIsInstance(ctx.exception.orig, psycopg.errors.DivisionByZero)
            for table in ('test_session_table', 'non_existent_table_xyz'):
                with self.assertRaises(CaddixError) as ctx:
                    db.exists(table)
                self.assertIsInstance(ctx.exception.orig, psycopg.errors.InFailedSqlTransaction)
                self.assertEqual(db.con.info.transaction_status, TransactionStatus.INERROR)
            db.rollback()
            self.assertTrue(db.exists('test_session_table'))

    def test_debug_logging_hides_params_unless_verbose(self):
        fresh_setup(databasename='caddix', hostname='localhost', username='caddix', password='caddix',
                     name='log_quiet', verbose=False)
        with self.assertLogs('caddix', level='DEBUG') as logs:
            with DatabaseSession('log_quiet') as db:
                db.select_one('test_session_table', title='secret-value')
        self.assertTrue(any('SELECT' in line for line in logs.output))
        self.assertFalse(any('secret-value' in line for line in logs.output))

        with self.assertLogs('caddix', level='DEBUG') as logs:
            with DatabaseSession() as db:
                db.select_one('test_session_table', title='visible-value')
        self.assertTrue(any('visible-value' in line for line in logs.output))

    def test_get_column_names_helper(self):
        with DatabaseSession() as db:
            cols = get_column_names(db, 'test_session_table')
            self.assertListEqual(sorted(cols), sorted(['id', 'title', 'is_active', 'score', 'notes']))

    def test_exceptions_available_at_top_level(self):
        import caddix
        self.assertTrue(hasattr(caddix, 'CaddixError'))
        self.assertTrue(hasattr(caddix, 'CaddixSessionError'))
        self.assertIs(caddix.CaddixError, caddix.base.CaddixError)
        self.assertIs(caddix.CaddixSessionError, caddix.base.CaddixSessionError)
        self.assertIs(caddix.CaddixError, caddix.errors.CaddixError)
        self.assertTrue(issubclass(caddix.CaddixError, Exception))
        self.assertTrue(issubclass(caddix.CaddixSessionError, Exception))

    def test_unregistered_config_raises_caddix_session_error(self):
        with self.assertRaises(caddix.CaddixSessionError) as ctx:
            with DatabaseSession('unregistered_profile_xyz'):
                pass
        self.assertIn('unregistered_profile_xyz', str(ctx.exception))

    def test_caddix_error_formatting_modes(self):
        # 1. Verbose mode includes statement and params
        orig_err = ValueError("Something failed")
        err_verbose = caddix.CaddixError(orig_err, "SELECT * FROM test", {'p': 1}, verbose=True)
        self.assertIn("SELECT * FROM test", str(err_verbose))
        self.assertIn("{'p': 1}", str(err_verbose))
        self.assertIn("ValueError: Something failed", str(err_verbose))

        # 2. Non-verbose mode without diag keeps orig error message
        err_non_verbose = caddix.CaddixError(orig_err, "SELECT * FROM test", {'p': 1}, verbose=False)
        self.assertNotIn("SELECT * FROM test", str(err_non_verbose))
        self.assertIn("ValueError: Something failed", str(err_non_verbose))

    # ----- session lifecycle -----

    def test_closed_session_cannot_touch_a_reused_connection(self):
        fresh_setup(name='single_con', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=1)
        stale = DatabaseSession('single_con')
        stale.close()
        other = DatabaseSession('single_con')
        try:
            other.insert('test_session_table', title='other-uncommitted')
            # A stale session must not commit or roll back the next owner's transaction
            for call in (stale.commit, stale.rollback, lambda: stale.execute("SELECT 1"),
                         lambda: stale.select_all('test_session_table'),
                         lambda: stale.exists('test_session_table'),
                         lambda: stale.insert_batch('test_session_table', [{'title': 'x'}]),
                         stale.fetchone, stale.fetchall, stale.fetchall_results, lambda: stale.fetchmany(1),
                         stale.fetchscalar, stale.fetchlist, stale.fetchdict):
                with self.assertRaises(caddix.CaddixSessionError):
                    call()
        finally:
            other.close()
        with DatabaseSession('single_con') as db:
            self.assertFalse(db.exists('test_session_table', title='other-uncommitted'))

    def test_close_is_idempotent_and_returns_connection_once(self):
        fresh_setup(name='close_twice', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=5)
        db = DatabaseSession('close_twice')
        db.close()
        db.close()
        self.assertEqual(caddix.PGPool.queues['close_twice'].qsize(), 1)

    def test_exception_in_with_block_rolls_back_and_connection_is_reusable(self):
        fresh_setup(name='exc_reuse', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', max_connections=1)
        with self.assertRaises(RuntimeError):
            with DatabaseSession('exc_reuse') as db:
                db.insert('test_session_table', title='lost')
                pid = db.execute_fetchscalar("SELECT pg_backend_pid()")
                raise RuntimeError('application error')
        with DatabaseSession('exc_reuse') as db:
            self.assertEqual(db.execute_fetchscalar("SELECT pg_backend_pid()"), pid)
            self.assertFalse(db.exists('test_session_table', title='lost'))

    def test_failed_statement_aborts_transaction_until_rollback(self):
        with DatabaseSession() as db:
            db.insert('test_session_table', title='before-error')
            with self.assertRaises(CaddixError):
                db.execute("SELECT * FROM no_such_table_abc")
            with self.assertRaises(CaddixError) as ctx:
                db.execute("SELECT 1")
            self.assertIsInstance(ctx.exception.orig, psycopg.errors.InFailedSqlTransaction)
            db.rollback()
            self.assertFalse(db.exists('test_session_table', title='before-error'))
            self.assertEqual(db.execute_fetchscalar("SELECT 1"), 1)

    def test_session_continues_with_new_transaction_after_commit(self):
        with DatabaseSession() as db:
            db.insert('test_session_table', title='first')
            db.commit()
            db.insert('test_session_table', title='second')
            # leaving without commit discards only the second transaction
        with DatabaseSession() as db:
            self.assertTrue(db.exists('test_session_table', title='first'))
            self.assertFalse(db.exists('test_session_table', title='second'))

    def test_sequential_use_from_different_threads(self):
        results = []
        with DatabaseSession() as db:
            db.insert('test_session_table', title='thread-visible')
            for _ in range(4):
                worker = threading.Thread(
                    target=lambda: results.append(db.exists('test_session_table', title='thread-visible')))
                worker.start()
                worker.join()
        self.assertEqual(results, [True] * 4)

    # ----- execute and fetch -----

    def test_execute_parameter_styles_and_last_query(self):
        with DatabaseSession() as db:
            self.assertEqual(db.execute_fetchscalar("SELECT %s + %s", 1, 2), 3)
            self.assertEqual(db.execute_fetchscalar("SELECT %s::int * 2", (21,)), 42)
            self.assertEqual(db.execute_fetchscalar("SELECT %s::int - %s::int", [10, 4]), 6)
            self.assertEqual(db.execute_fetchscalar("SELECT %(a)s::text", {'a': 'dict'}), 'dict')
            self.assertEqual(db.execute_fetchscalar("SELECT %(a)s::text", a='kw'), 'kw')
            # A single list is a parameter sequence; wrap it to pass an array
            self.assertEqual(db.execute_fetchscalar("SELECT %s::int[]", ([1, 2],)), [1, 2])
            # Keyword parameters lose one leading underscore
            self.assertEqual(db.execute_fetchscalar("SELECT %(from)s::text", _from='x'), 'x')
            self.assertEqual(db.last_query, "SELECT %(from)s::text")

    def test_fetch_methods_without_result_set(self):
        with DatabaseSession() as db:
            db.execute("UPDATE test_session_table SET score = score WHERE false")
            self.assertIsNone(db.fetchone())
            self.assertEqual(db.fetchall(), [])
            self.assertEqual(db.fetchmany(5), [])
            self.assertIsNone(db.fetchscalar())
            self.assertEqual(db.fetchlist(), [])
            self.assertEqual(db.fetchdict(), {})
            self.assertEqual(db.fetchall_results(), [])
            # And on an empty result set
            self.assertIsNone(db.execute_fetchscalar("SELECT 1 WHERE false"))
            self.assertEqual(db.execute_fetchdict("SELECT 1, 2 WHERE false"), {})

    def test_temporary_row_factories_are_restored_after_errors(self):
        with DatabaseSession(cursor_factory=tuple_row) as db:
            db.execute("SELECT 1, 2, 3")
            with self.assertRaises(ValueError):
                db.fetchdict()          # three columns cannot form key/value pairs
            self.assertIs(db.cur.row_factory, tuple_row)
            # tabledesc switches to dict rows; an error inside must restore the factory
            with self.assertRaises(CaddixError):
                db.execute("SELECT * FROM no_such_table_rf")
            with self.assertRaises(CaddixError):
                db.tabledesc('test_session_table')      # fails: transaction is aborted
            db.rollback()
            self.assertIs(db.cur.row_factory, tuple_row)
            self.assertEqual(db.execute_fetchone("SELECT 1, 2"), (1, 2))

    def test_verbose_error_contains_statement_and_parameters(self):
        with DatabaseSession() as db:      # 'default' profile uses verbose=True
            with self.assertRaises(CaddixError) as ctx:
                db.execute("SELECT * FROM missing_tbl_v WHERE x = %(token)s", token='visible-token')
        message = str(ctx.exception)
        self.assertIn("SELECT * FROM missing_tbl_v", message)
        self.assertIn("visible-token", message)
        self.assertIn("UndefinedTable", message)

    def test_application_name_is_reported_to_server(self):
        fresh_setup(name='app_named', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', application_name='caddix-test-app')
        with DatabaseSession('app_named') as db:
            self.assertEqual(db.execute_fetchscalar(
                "SELECT application_name FROM pg_stat_activity WHERE pid = pg_backend_pid()"), 'caddix-test-app')


if __name__ == '__main__':
    unittest.main()
