import unittest

import psycopg

import caddix
from testhelpers import fresh_setup
from caddix.base import DatabaseSession


class TestBatchAndBulk(unittest.TestCase):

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
            db.execute("DROP TABLE IF EXISTS test_batch_table CASCADE")
            db.execute("""
                CREATE TABLE test_batch_table (
                    id int primary key,
                    code text,
                    label text,
                    score int,
                    description text
                )
            """)
            db.commit()

    def test_insert_batch_basic(self):
        records = [
            {'id': 1, 'code': 'A1', 'label': 'Alpha', 'score': 100, 'description': 'First'},
            {'id': 2, 'code': 'B2', 'label': 'Beta', 'score': 200, 'description': 'Second'},
            {'id': 3, 'code': 'C3', 'label': 'Gamma', 'score': 300, 'description': 'Third'},
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', records)
            db.commit()

        with DatabaseSession() as db:
            count = db.execute_fetchscalar("SELECT COUNT(*) FROM test_batch_table")
            self.assertEqual(count, 3)
            row = db.select_one('test_batch_table', id=2)
            self.assertEqual(row['code'], 'B2')
            self.assertEqual(row['label'], 'Beta')

    def test_insert_batch_with_nulls(self):
        records = [
            {'id': 10, 'code': 'X1', 'label': 'NullScore', 'score': None, 'description': None},
            {'id': 20, 'code': 'X2', 'label': 'WithValue', 'score': 999, 'description': 'Has desc'},
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', records)
            db.commit()

        with DatabaseSession() as db:
            r1 = db.select_one('test_batch_table', id=10)
            self.assertIsNone(r1['score'])
            self.assertIsNone(r1['description'])

            r2 = db.select_one('test_batch_table', id=20)
            self.assertEqual(r2['score'], 999)

    def test_insert_batch_special_characters_escaping(self):
        records = [
            {'id': 100, 'code': 'TAB\tTEST', 'label': 'Line1\nLine2\r\nLine3', 'score': 1, 'description': 'Backslash\\and"quotes\'and emojis 🔥🚀🎉'},
            {'id': 101, 'code': 'JSON{"k":"v"}', 'label': '<xml>data</xml>', 'score': 2, 'description': 'Special ; -- DROP TABLE;'}
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', records)
            db.commit()

        with DatabaseSession() as db:
            r1 = db.select_one('test_batch_table', id=100)
            self.assertEqual(r1['code'], 'TAB\tTEST')
            self.assertEqual(r1['label'], 'Line1\nLine2\r\nLine3')
            self.assertEqual(r1['description'], 'Backslash\\and"quotes\'and emojis 🔥🚀🎉')

            r2 = db.select_one('test_batch_table', id=101)
            self.assertEqual(r2['description'], 'Special ; -- DROP TABLE;')

    def test_update_batch(self):
        # Insert initial data
        initial = [
            {'id': 1, 'code': 'C1', 'label': 'Old1', 'score': 10, 'description': 'init'},
            {'id': 2, 'code': 'C2', 'label': 'Old2', 'score': 20, 'description': 'init'},
            {'id': 3, 'code': 'C3', 'label': 'Old3', 'score': 30, 'description': 'init'},
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', initial)
            db.commit()

        # Update batch with update_columns and where_columns
        updates = [
            {'id': 1, 'label': 'New1', 'score': 110},
            {'id': 3, 'label': 'New3', 'score': 330},
        ]
        with DatabaseSession() as db:
            db.update_batch('test_batch_table', updates, update_columns=['label', 'score'], where_columns=['id'])
            db.commit()

        with DatabaseSession() as db:
            r1 = db.select_one('test_batch_table', id=1)
            self.assertEqual(r1['label'], 'New1')
            self.assertEqual(r1['score'], 110)

            # Unchanged row 2
            r2 = db.select_one('test_batch_table', id=2)
            self.assertEqual(r2['label'], 'Old2')
            self.assertEqual(r2['score'], 20)

            # Updated row 3
            r3 = db.select_one('test_batch_table', id=3)
            self.assertEqual(r3['label'], 'New3')
            self.assertEqual(r3['score'], 330)

    def test_update_batch_check_changes(self):
        initial = [
            {'id': 1, 'code': 'C1', 'label': 'L1', 'score': 10, 'description': 'init'},
            {'id': 2, 'code': 'C2', 'label': 'L2', 'score': 20, 'description': 'init'},
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', initial)
            db.commit()

        # Update where id=1 is identical, id=2 is changed
        updates = [
            {'id': 1, 'label': 'L1', 'score': 10},
            {'id': 2, 'label': 'L2_CHANGED', 'score': 20},
        ]
        with DatabaseSession() as db:
            count = db.update_batch(
                'test_batch_table', updates,
                update_columns=['label', 'score'],
                where_columns=['id'],
                check_changes=True
            )
            self.assertEqual(count, 1)

    def test_upsert_batch_check_changes(self):
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', [
                {'id': 1, 'code': 'U1', 'label': 'Orig1', 'score': 100, 'description': 'd1'},
                {'id': 2, 'code': 'U2', 'label': 'Orig2', 'score': 200, 'description': 'd2'},
            ])
            db.commit()

        with DatabaseSession() as db:
            # 1 unchanged, 2 changed, 3 new: only 2 and 3 are written and returned
            ret = db.upsert_batch('test_batch_table', [
                {'id': 1, 'code': 'U1', 'label': 'Orig1', 'score': 100},
                {'id': 2, 'code': 'U2', 'label': 'Changed', 'score': 200},
                {'id': 3, 'code': 'U3', 'label': 'New', 'score': 300},
            ], conflict_columns=['id'], update_columns=['code', 'label', 'score'], returning=['id', 'label'],
                check_changes=True)
            self.assertEqual(ret, [{'id': 2, 'label': 'Changed'}, {'id': 3, 'label': 'New'}])
            # NULL -> NULL counts as unchanged, NULL -> value as changed
            db.execute("UPDATE test_batch_table SET description = NULL WHERE id IN (1, 2)")
            count = db.upsert_batch('test_batch_table', [{'id': 1, 'description': None},
                                                         {'id': 2, 'description': 'filled'}],
                                    conflict_columns='id', check_changes=True)
            self.assertEqual(count, 1)

    def test_executemany_error_reporting(self):
        with DatabaseSession() as db:
            bad_values = [{'id': 'not_an_int', 'code': 'ERR'}]
            with self.assertRaises(caddix.CaddixError) as ctx:
                db.executemany("INSERT INTO test_batch_table (id, code) VALUES (%(id)s, %(code)s)", bad_values)
            err_msg = str(ctx.exception)
            self.assertIn('not_an_int', err_msg)
            self.assertIn('ERR', err_msg)

    def test_upsert_batch_on_conflict_update(self):
        initial = [
            {'id': 1, 'code': 'U1', 'label': 'Orig1', 'score': 100, 'description': 'd1'},
            {'id': 2, 'code': 'U2', 'label': 'Orig2', 'score': 200, 'description': 'd2'},
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', initial)
            db.commit()

        # Upsert: 1 exists (update), 3 is new (insert)
        upsert_data = [
            {'id': 1, 'code': 'U1_MOD', 'label': 'Modified1', 'score': 999, 'description': 'd1_mod'},
            {'id': 3, 'code': 'U3_NEW', 'label': 'New3', 'score': 300, 'description': 'd3'},
        ]
        with DatabaseSession() as db:
            db.upsert_batch(
                'test_batch_table',
                upsert_data,
                conflict_target=['id'],
                update_columns=['code', 'label', 'score']
            )
            db.commit()

        with DatabaseSession() as db:
            # 1 should be updated (except description wasn't in update_columns)
            r1 = db.select_one('test_batch_table', id=1)
            self.assertEqual(r1['code'], 'U1_MOD')
            self.assertEqual(r1['label'], 'Modified1')
            self.assertEqual(r1['score'], 999)
            self.assertEqual(r1['description'], 'd1')

            # 3 should be inserted
            r3 = db.select_one('test_batch_table', id=3)
            self.assertEqual(r3['code'], 'U3_NEW')
            self.assertEqual(r3['label'], 'New3')

    def test_upsert_batch_on_conflict_nothing(self):
        initial = [
            {'id': 1, 'code': 'N1', 'label': 'Orig1', 'score': 10, 'description': 'd1'}
        ]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', initial)
            db.commit()

        # Conflict -> do nothing (update_columns=None)
        upsert_data = [
            {'id': 1, 'code': 'N1_CHANGED', 'label': 'ShouldNotChange', 'score': 999, 'description': 'd1'},
            {'id': 2, 'code': 'N2', 'label': 'ShouldBeInserted', 'score': 20, 'description': 'd2'}
        ]
        with DatabaseSession() as db:
            db.upsert_batch(
                'test_batch_table',
                upsert_data,
                conflict_target='id',
                update_columns=None
            )
            db.commit()

        with DatabaseSession() as db:
            r1 = db.select_one('test_batch_table', id=1)
            self.assertEqual(r1['label'], 'Orig1')
            self.assertEqual(r1['score'], 10)

            r2 = db.select_one('test_batch_table', id=2)
            self.assertEqual(r2['label'], 'ShouldBeInserted')


    def test_insert_batch_error_reporting(self):
        with DatabaseSession() as db:
            with self.assertRaises(caddix.CaddixError) as ctx:
                db.insert_batch('test_batch_table', [{'id': 'not_an_int', 'code': 'ERR'}])
            self.assertIsInstance(ctx.exception.orig, psycopg.errors.InvalidTextRepresentation)
            self.assertIn('COPY', db.last_query)
            # The transaction is aborted until rolled back, then the session works again
            with self.assertRaises(caddix.CaddixError) as ctx:
                db.select_all('test_batch_table')
            self.assertIsInstance(ctx.exception.orig, psycopg.errors.InFailedSqlTransaction)
            db.rollback()
            self.assertEqual(db.insert_batch('test_batch_table', [{'id': 1, 'code': 'OK'}]), 1)

    def test_insert_batch_returning_returns_all_rows_in_order(self):
        records = [{'id': i, 'code': f'R{i}'} for i in (5, 3, 9)]
        with DatabaseSession() as db:
            self.assertEqual(db.insert_batch('test_batch_table', records, returning='id'),
                             [{'id': 5}, {'id': 3}, {'id': 9}])
            self.assertEqual(db.insert_batch('test_batch_table', [{'id': 10, 'code': 'x'}], returning='*'),
                             [{'id': 10, 'code': 'x', 'label': None, 'score': None, 'description': None}])
            db.commit()
        with DatabaseSession() as db:
            self.assertCountEqual(db.select_list('test_batch_table', 'id'), [5, 3, 9, 10])

    def test_insert_batch_missing_keys_become_null(self):
        # Columns come from the first row; later rows may omit keys
        with DatabaseSession() as db:
            self.assertEqual(db.insert_batch('test_batch_table', [{'id': 1, 'code': 'a', 'label': 'first'},
                                                                  {'id': 2, 'code': 'b'}]), 2)
            ret = db.insert_batch('test_batch_table', [{'id': 3, 'code': 'c', 'label': 'x'}, {'id': 4, 'code': 'd'}],
                                  returning=['id', 'label'])
            self.assertEqual(ret, [{'id': 3, 'label': 'x'}, {'id': 4, 'label': None}])
            self.assertEqual(db.select_dict('test_batch_table', 'id', 'label'), {1: 'first', 2: None, 3: 'x', 4: None})

    def test_batch_rejects_keys_missing_from_first_row(self):
        # A later row with an extra key would silently lose data, so all batch methods refuse it
        rows = [{'id': 1, 'code': 'a'}, {'id': 2, 'code': 'b', 'label': 'would be lost'}]
        calls = [
            lambda db: db.insert_batch('test_batch_table', rows),
            lambda db: db.insert_batch('test_batch_table', rows, returning='id'),
            lambda db: db.update_batch('test_batch_table', rows, ['code'], ['id']),
            lambda db: db.upsert_batch('test_batch_table', rows, conflict_columns='id'),
        ]
        for call in calls:
            with DatabaseSession() as db:
                with self.assertRaises(caddix.CaddixSessionError) as ctx:
                    call(db)
                self.assertIn("'label'", str(ctx.exception))
                self.assertIn('Row 1', str(ctx.exception))
                self.assertIsNone(db.last_query)    # nothing was sent to the server

    def test_insert_batch_does_not_modify_input(self):
        rows = [{'id': 1, 'code': 'a'}, {'id': 2}]
        snapshot = [dict(r) for r in rows]
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', rows, returning='id')
        self.assertEqual(rows, snapshot)

    def test_update_batch_returning_and_rowcount(self):
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', [{'id': i, 'code': f'C{i}', 'score': i} for i in range(1, 5)])
            # id 99 does not exist and contributes nothing
            updates = [{'id': 2, 'score': 20}, {'id': 99, 'score': 990}, {'id': 4, 'score': 40}]
            self.assertEqual(db.update_batch('test_batch_table', updates, ['score'], ['id'],
                                             returning=['id', 'score']),
                             [{'id': 2, 'score': 20}, {'id': 4, 'score': 40}])
            self.assertEqual(db.update_batch('test_batch_table', updates, 'score', 'id'), 2)

    def test_update_batch_star_and_string_columns(self):
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', [{'id': 1, 'code': 'A', 'label': 'a', 'score': 1}])
            # '*' = all keys of the first row except the WHERE columns
            db.update_batch('test_batch_table', [{'id': 1, 'code': 'B', 'label': 'b'}], '*', 'id')
            self.assertEqual(db.select_one('test_batch_table', columns='code, label, score', id=1),
                             {'code': 'B', 'label': 'b', 'score': 1})
            # Comma-separated strings, multi-column WHERE
            db.update_batch('test_batch_table', [{'id': 1, 'code': 'B', 'score': 7}], 'score', 'id, code')
            self.assertEqual(db.select_scalar('test_batch_table', 'score', id=1), 7)

    def test_update_batch_star_with_string_where_is_not_a_substring_match(self):
        with DatabaseSession() as db:
            db.execute("CREATE TEMP TABLE tb_sub (id int primary key, i int, d int)")
            db.insert('tb_sub', id=1, i=0, d=0)
            # 'i' and 'd' are substrings of 'id' but must still be updated
            db.update_batch('tb_sub', [{'id': 1, 'i': 5, 'd': 6}], '*', 'id')
            self.assertEqual(db.select_one('tb_sub', columns='i, d', id=1), {'i': 5, 'd': 6})

    def test_column_sets_are_rejected(self):
        with DatabaseSession() as db:
            for call in (lambda: db.update_batch('test_batch_table', [{'id': 1, 'code': 'x'}], {'code'}, ['id']),
                         lambda: db.update_batch('test_batch_table', [{'id': 1, 'code': 'x'}], ['code'], {'id'}),
                         lambda: db.upsert_batch('test_batch_table', [{'id': 1}], conflict_columns={'id'}),
                         lambda: db.upsert_batch('test_batch_table', [{'id': 1, 'code': 'x'}], conflict_columns='id',
                                                 update_columns={'code'}),
                         lambda: db.insert_batch('test_batch_table', [{'id': 1}], returning={'id'})):
                with self.assertRaises(caddix.CaddixSessionError):
                    call()

    def test_update_batch_rejects_columns_missing_from_first_row(self):
        with DatabaseSession() as db:
            with self.assertRaises(caddix.CaddixSessionError):
                db.update_batch('test_batch_table', [{'id': 1, 'code': 'x'}], ['score'], ['id'])
            with self.assertRaises(caddix.CaddixSessionError):
                db.update_batch('test_batch_table', [{'code': 'x'}], ['code'], ['id'])

    def test_upsert_batch_returning_and_rowcount(self):
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', [{'id': 1, 'code': 'old'}])
            ret = db.upsert_batch('test_batch_table', [{'id': 1, 'code': 'upd'}, {'id': 2, 'code': 'new'}],
                                  conflict_columns='id', returning='id, code')
            self.assertEqual(ret, [{'id': 1, 'code': 'upd'}, {'id': 2, 'code': 'new'}])
            # DO NOTHING: conflicting rows are neither counted nor returned
            self.assertEqual(db.upsert_batch('test_batch_table', [{'id': 1, 'code': 'x'}, {'id': 3, 'code': 'y'}],
                                             conflict_columns=['id'], update_columns=None), 1)
            self.assertEqual(db.upsert_batch('test_batch_table', [{'id': 1, 'code': 'x'}], conflict_columns=['id'],
                                             update_columns=[], returning='id'), [])
            self.assertEqual(db.select_dict('test_batch_table', 'id', 'code'), {1: 'upd', 2: 'new', 3: 'y'})

    def test_upsert_batch_requires_conflict_columns(self):
        with DatabaseSession() as db:
            with self.assertRaises(caddix.CaddixSessionError):
                db.upsert_batch('test_batch_table', [{'id': 1}])
            # An empty input is a no-op even without conflict columns
            self.assertEqual(db.upsert_batch('test_batch_table', []), 0)

    def test_batches_do_not_commit(self):
        with DatabaseSession() as db:
            db.insert_batch('test_batch_table', [{'id': 1, 'code': 'a'}])
            db.upsert_batch('test_batch_table', [{'id': 2, 'code': 'b'}], conflict_columns='id')
        with DatabaseSession() as db:
            self.assertEqual(db.select_all('test_batch_table'), [])

if __name__ == '__main__':
    unittest.main()
