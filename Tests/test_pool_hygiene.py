import os
import unittest

import psycopg

from testhelpers import TEST_PORT, fresh_setup
from caddix.base import DatabaseSession, CaddixError

PROFILE = dict(databasename='caddix', hostname='localhost', port=TEST_PORT, username='caddix', password='caddix')


class TestResetOnRelease(unittest.TestCase):

    def _leak_session_state(self, profile):
        with DatabaseSession(profile) as db:
            pid = db.execute_fetchscalar("SELECT pg_backend_pid()")
            db.execute("SET search_path TO pg_catalog")
            db.execute("SET statement_timeout = '1234ms'")
            db.execute("CREATE TEMP TABLE hygiene_tmp (secret text)")
            db.execute("INSERT INTO hygiene_tmp VALUES ('from session 1')")
            db.execute("SELECT pg_advisory_lock(4711)")
            db.execute("LISTEN hygiene_channel")
            db.execute("DECLARE hygiene_cur CURSOR WITH HOLD FOR SELECT 1")
            db.commit()
        return pid

    def test_next_session_starts_clean(self):
        fresh_setup(name='hygiene_reset', max_connections=1, **PROFILE)
        pid = self._leak_session_state('hygiene_reset')
        with DatabaseSession('hygiene_reset') as db:
            self.assertEqual(db.execute_fetchscalar("SELECT pg_backend_pid()"), pid)  # same pooled connection
            self.assertEqual(db.execute_fetchscalar("SHOW search_path"), '"$user", public')
            self.assertEqual(db.execute_fetchscalar("SHOW statement_timeout"), '0')
            self.assertEqual(db.execute_fetchscalar(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"), 0)
            self.assertEqual(db.execute_fetchscalar("SELECT count(*) FROM pg_listening_channels()"), 0)
            self.assertEqual(db.execute_fetchscalar("SELECT count(*) FROM pg_cursors"), 0)
            with self.assertRaises(CaddixError) as ctx:
                db.execute("SELECT secret FROM hygiene_tmp")
            self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedTable)

    def test_reset_keeps_autocommit_setting_and_prepared_statements_work(self):
        fresh_setup(name='hygiene_prepared', max_connections=1, prepare_threshold=1, **PROFILE)
        for _ in range(3):  # statements prepared in one session must not break the next after the reset
            with DatabaseSession('hygiene_prepared') as db:
                for i in range(3):
                    self.assertEqual(db.execute_fetchscalar("SELECT %s::int * 2", (i,)), i * 2)
                self.assertFalse(db.con.autocommit)

    def test_prepared_statements_stay_valid_across_committed_sessions(self):
        # Regression: a reset with DEALLOCATE ALL left psycopg using prepared statements the server
        # no longer had, once a session ended after commit() (rollback() is then a no-op in psycopg)
        fresh_setup(name='hygiene_commits', max_connections=1, **PROFILE)
        with DatabaseSession('hygiene_commits') as db:
            db.execute("DROP TABLE IF EXISTS hygiene_rows")
            db.execute("CREATE TABLE hygiene_rows (id int PRIMARY KEY, v int)")
            db.execute("INSERT INTO hygiene_rows VALUES (1, 0), (2, 0)")
            db.commit()
        with DatabaseSession('hygiene_commits') as db:
            db.execute("SELECT 1")
        for n in range(1, 6):
            with DatabaseSession('hygiene_commits') as db:
                self.assertEqual(db.update_batch('hygiene_rows', [{'id': 1, 'v': n}, {'id': 2, 'v': n}], ['v'], ['id']), 2)
                self.assertEqual(db.execute_fetchscalar("SELECT sum(v) FROM hygiene_rows"), 2 * n)
                db.commit()
        with DatabaseSession('hygiene_commits') as db:
            db.execute("DROP TABLE hygiene_rows")
            db.commit()

    def test_reset_disabled_keeps_previous_behavior(self):
        fresh_setup(name='hygiene_noreset', max_connections=1, reset_on_release=False, **PROFILE)
        with DatabaseSession('hygiene_noreset') as db:
            db.execute("SET search_path TO pg_catalog")
            db.commit()
        with DatabaseSession('hygiene_noreset') as db:
            self.assertEqual(db.execute_fetchscalar("SHOW search_path"), 'pg_catalog')
            db.execute("RESET ALL")
            db.commit()

    def test_prepare_threshold_is_passed_to_psycopg(self):
        fresh_setup(name='prep_default', **PROFILE)
        fresh_setup(name='prep_off', prepare_threshold=None, **PROFILE)
        with DatabaseSession('prep_default') as db:
            self.assertEqual(db.con.prepare_threshold, 5)
        with DatabaseSession('prep_off') as db:
            self.assertIsNone(db.con.prepare_threshold)


class TestLimitedTransfer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        fresh_setup(name='limits', **PROFILE)
        with DatabaseSession('limits') as db:
            db.execute('DROP TABLE IF EXISTS limit_rows')
            db.execute('CREATE TABLE limit_rows (id int, "limit" int, flag boolean)')
            db.execute('INSERT INTO limit_rows SELECT g, g % 3, g % 2 = 0 FROM generate_series(1, 1000) g')
            db.commit()

    def test_only_needed_rows_are_transferred(self):
        with DatabaseSession('limits') as db:
            self.assertIsNotNone(db.select_one('limit_rows', flag=True))
            self.assertEqual(db.cur.rowcount, 1)
            self.assertIn(db.select_scalar('limit_rows', 'id', flag=False) % 2, (1,))
            self.assertEqual(db.cur.rowcount, 1)
            self.assertEqual(len(db.select_many('limit_rows', 7, flag=True)), 7)
            self.assertEqual(db.cur.rowcount, 7)
            self.assertTrue(db.exists('limit_rows', flag=True))
            self.assertEqual(db.cur.rowcount, 1)
            self.assertEqual(len(db.select_all('limit_rows', flag=True)), 500)  # select_all still returns everything

    def test_exists_results_and_column_named_limit(self):
        with DatabaseSession('limits') as db:
            self.assertTrue(db.exists('limit_rows'))
            self.assertTrue(db.exists('limit_rows', id=1000))
            self.assertFalse(db.exists('limit_rows', id=1001))
            self.assertFalse(db.exists('limit_rows', flag=None))  # IS NULL
            self.assertTrue(db.exists('limit_rows', where={'limit': 2}))
            # A filter column called "limit" is a filter, not the LIMIT clause
            self.assertEqual(db.select_one('limit_rows', columns='id', limit=0, id=3), {'id': 3})
            self.assertEqual(len(db.select_many('limit_rows', 2, limit=1)), 2)
            self.assertEqual(len(db.select_all('limit_rows', limit=1)), 334)


@unittest.skipUnless(os.environ.get('CADDIX_PGBOUNCER_PORT'), 'set CADDIX_PGBOUNCER_PORT to test through PgBouncer')
class TestPgBouncer(unittest.TestCase):
    """Opt-in: PgBouncer in transaction mode, ideally with max_prepared_statements = 0."""

    def test_many_commits_per_session_with_preparing_disabled(self):
        port = int(os.environ['CADDIX_PGBOUNCER_PORT'])
        fresh_setup(name='bouncer', databasename='caddix', hostname='127.0.0.1', port=port, username='caddix',
                    password='caddix', prepare_threshold=None)
        with DatabaseSession('bouncer') as db:
            db.execute("DROP TABLE IF EXISTS bouncer_rows")
            db.execute("CREATE TABLE bouncer_rows (v int)")
            db.commit()
            for i in range(50):
                db.insert('bouncer_rows', v=i)
                db.commit()
            self.assertEqual(db.execute_fetchscalar("SELECT count(*) FROM bouncer_rows"), 50)
            db.execute("DROP TABLE bouncer_rows")
            db.commit()


if __name__ == '__main__':
    unittest.main()
