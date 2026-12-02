import unittest

import psycopg
from psycopg.conninfo import conninfo_to_dict

import caddix
from testhelpers import fresh_setup
from caddix.base import DatabaseSession, CaddixError


class TestSecurityPenetration(unittest.TestCase):
    """Injection attempts must end up as one quoted identifier or as a bound value.

    Checking afterwards that a table still exists proves nothing, because the
    session's automatic rollback would undo a successful DROP as well. These
    tests therefore assert the exact PostgreSQL error: an "undefined" error that
    names the complete payload shows it was treated as a single identifier and
    no part of it was executed as SQL.
    """

    PAYLOAD = '; DROP TABLE pen_secret_table; --'

    @classmethod
    def setUpClass(cls):
        fresh_setup(name='pen_test_secure', databasename='caddix', hostname='localhost',
                    username='caddix', password='caddix', verbose=True)
        fresh_setup(name='pen_test_redacted', databasename='caddix', hostname='localhost',
                    username='caddix', password='caddix', verbose=False)

    def setUp(self):
        with DatabaseSession('pen_test_secure') as db:
            db.execute("DROP TABLE IF EXISTS pen_target_table CASCADE")
            db.execute("DROP TABLE IF EXISTS pen_secret_table CASCADE")
            db.execute("CREATE TABLE pen_target_table (id serial primary key, username text, email text, "
                       "role text, balance int)")
            db.execute("CREATE TABLE pen_secret_table (id serial primary key, secret_token text)")
            db.execute("INSERT INTO pen_target_table (username, email, role, balance) "
                       "VALUES ('victim', 'victim@corp.com', 'user', 1000)")
            db.execute("INSERT INTO pen_secret_table (secret_token) VALUES ('TOP_SECRET')")
            db.execute("CREATE OR REPLACE FUNCTION pen_echo(a text, b text DEFAULT '') RETURNS text "
                       "LANGUAGE sql AS $$ SELECT a || b $$")
            db.commit()

    def assertRejectedAsIdentifier(self, ctx, error_class, payload):
        """The payload appears verbatim inside the 'does not exist' error.

        PostgreSQL truncates identifiers to 63 bytes, so only that prefix is compared.
        """
        self.assertIsInstance(ctx.exception.orig, error_class)
        self.assertIn(payload[:63], ctx.exception.orig.diag.message_primary)

    def test_table_name_is_one_identifier(self):
        malicious = 'pen_target_table' + self.PAYLOAD
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.select_all(malicious)
        self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedTable, malicious)

    def test_schema_qualified_table_name_is_one_identifier_per_part(self):
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.select_one('public.pen_target_table' + self.PAYLOAD, id=1)
            self.assertIn('"public"."pen_target_table; DROP TABLE pen_secret_table; --"', db.last_query)
        self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedTable)

    def test_table_name_in_write_operations(self):
        malicious = 'pen_target_table' + self.PAYLOAD
        calls = [
            lambda db: db.insert(malicious, username='x'),
            lambda db: db.update(malicious, values={'role': 'admin'}, id=1),
            lambda db: db.delete(malicious, id=1),
            lambda db: db.insert_batch(malicious, [{'username': 'x'}]),
            lambda db: db.update_batch(malicious, [{'id': 1, 'role': 'admin'}], ['role'], ['id']),
            lambda db: db.upsert_batch(malicious, [{'id': 1, 'role': 'admin'}], conflict_columns=['id']),
        ]
        for call in calls:
            with DatabaseSession('pen_test_secure') as db:
                with self.assertRaises(CaddixError) as ctx:
                    call(db)
            self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedTable, malicious)

    def test_column_names_are_identifiers(self):
        subquery = 'username, (SELECT secret_token FROM pen_secret_table LIMIT 1) AS leaked'
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.select_all('pen_target_table', columns=[subquery])
        self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedColumn, subquery)

        malicious_col = 'role = role' + self.PAYLOAD
        for call in (lambda db: db.select_all('pen_target_table', **{malicious_col: 'x'}),
                     lambda db: db.update('pen_target_table', values={malicious_col: 'x'}, id=1),
                     lambda db: db.insert('pen_target_table', values={malicious_col: 'x'})):
            with DatabaseSession('pen_test_secure') as db:
                with self.assertRaises(CaddixError) as ctx:
                    call(db)
            self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedColumn, malicious_col)

    def test_returning_clause_is_identifiers(self):
        malicious = 'id' + self.PAYLOAD
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.insert('pen_target_table', returning=malicious, username='attacker')
        self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedColumn, malicious)

        subquery = '(SELECT secret_token FROM pen_secret_table LIMIT 1)'
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.insert('pen_target_table', returning=['id', subquery], username='attacker')
        self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedColumn, subquery)

    def test_filter_values_are_bound_parameters(self):
        with DatabaseSession('pen_test_secure') as db:
            for payload in ("victim' OR '1'='1",
                            "victim'; UPDATE pen_target_table SET balance = 999999; --"):
                self.assertEqual(db.select_all('pen_target_table', username=payload), [])
                self.assertNotIn(payload, db.last_query)
                self.assertEqual(db.delete('pen_target_table', username=payload, returning='id'), [])
            db.commit()
        with DatabaseSession('pen_test_secure') as db:
            self.assertEqual(db.select_one('pen_target_table', username='victim')['balance'], 1000)

    def test_update_values_are_stored_literally(self):
        evil = "x', balance = 999999 WHERE username='victim' --"
        with DatabaseSession('pen_test_secure') as db:
            db.update('pen_target_table', values={'email': evil}, username='victim')
            db.commit()
        with DatabaseSession('pen_test_secure') as db:
            row = db.select_one('pen_target_table', username='victim')
        self.assertEqual((row['email'], row['balance']), (evil, 1000))

    def test_batch_values_are_stored_literally(self):
        evil = "a'); DROP TABLE pen_secret_table; --"
        with DatabaseSession('pen_test_secure') as db:
            self.assertEqual(db.insert_batch('pen_target_table', [{'username': evil}]), 1)
            ret = db.insert_batch('pen_target_table', [{'username': evil + '2'}], returning='username')
            self.assertEqual(ret, [{'username': evil + '2'}])
            db.commit()
        with DatabaseSession('pen_test_secure') as db:
            self.assertEqual(len(db.select_all('pen_target_table', username=evil)), 1)
            self.assertEqual(db.execute_fetchscalar("SELECT count(*) FROM pen_secret_table"), 1)

    def test_function_and_procedure_names_and_argument_names(self):
        malicious_fn = 'public.gen_random_uuid()' + self.PAYLOAD
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.func_scalar(malicious_fn)
        self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedFunction)

        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.call_proc('some_proc' + self.PAYLOAD)
        self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedFunction)

        malicious_arg = 'a, 1)' + self.PAYLOAD
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.func_scalar('abs', **{malicious_arg: 42})
        self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedFunction, malicious_arg)

    def test_function_argument_values_are_bound_parameters(self):
        evil = "hello'; DROP TABLE pen_secret_table; --"
        with DatabaseSession('pen_test_secure') as db:
            self.assertEqual(db.func_scalar('pen_echo', evil), evil)
            self.assertEqual(db.func_scalar('pen_echo', evil, b=evil), evil + evil)

    def test_upsert_conflict_target_is_identifier(self):
        malicious = 'id) DO UPDATE SET balance = 999999; --'
        with DatabaseSession('pen_test_secure') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.upsert_batch('pen_target_table', [{'id': 1, 'username': 'hacked'}],
                                conflict_columns=[malicious], update_columns=['username'])
        self.assertRejectedAsIdentifier(ctx, psycopg.errors.UndefinedColumn, malicious)

    def test_no_query_or_parameters_in_error_when_verbose_is_false(self):
        secret = "HIGHLY_CONFIDENTIAL_KEY_123456789"
        with DatabaseSession('pen_test_redacted') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.execute("SELECT * FROM non_existent_table WHERE token = %(secret)s", secret=secret)
        message = str(ctx.exception)
        self.assertEqual(message, 'UndefinedTable: relation "non_existent_table" does not exist')
        self.assertNotIn(secret, message)
        # The original error stays available for programmatic handling
        self.assertEqual(ctx.exception.orig.sqlstate, '42P01')

    def test_no_parameters_in_batch_error_when_verbose_is_false(self):
        secret = 'BATCH_SECRET_987'
        with DatabaseSession('pen_test_redacted') as db:
            with self.assertRaises(CaddixError) as ctx:
                db.insert_batch('pen_target_table', [{'username': secret, 'balance': 'not-a-number'}])
        self.assertNotIn(secret, str(ctx.exception))

    def test_dsn_injection_with_malicious_credentials(self):
        evil_password = "secret_pwd' host=evil.com port=6666 dbname=compromised '"
        fresh_setup(name='pen_dsn_inject', databasename='caddix', hostname='localhost',
                    username='caddix', password=evil_password)
        parsed = conninfo_to_dict(caddix.Setup.configs['pen_dsn_inject']['dsn'])
        self.assertEqual(parsed['password'], evil_password)
        self.assertEqual(parsed['host'], 'localhost')
        self.assertEqual(parsed['dbname'], 'caddix')
        self.assertEqual(parsed['port'], '5432')


if __name__ == '__main__':
    unittest.main()
