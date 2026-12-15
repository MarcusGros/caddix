import psycopg
from decimal import Decimal
import unittest
import caddix
from testhelpers import fresh_setup
from caddix.base import DatabaseSession, CaddixError


class TestCRUDOperations(unittest.TestCase):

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
            db.execute("DROP TABLE IF EXISTS test_crud_table CASCADE")
            db.execute("""
                CREATE TABLE test_crud_table (
                    id serial primary key,
                    name text,
                    category text,
                    price numeric(10, 2),
                    in_stock bool default true,
                    "from" text,
                    "order" int
                )
            """)
            db.execute("INSERT INTO test_crud_table (name, category, price, in_stock, \"from\", \"order\") VALUES ('Book A', 'books', 19.99, true, 'Berlin', 1)")
            db.execute("INSERT INTO test_crud_table (name, category, price, in_stock, \"from\", \"order\") VALUES ('Book B', 'books', 29.99, true, 'Munich', 2)")
            db.execute("INSERT INTO test_crud_table (name, category, price, in_stock, \"from\", \"order\") VALUES ('Pen X', 'stationery', 3.50, false, 'Hamburg', 3)")
            db.execute("INSERT INTO test_crud_table (name, category, price, in_stock, \"from\", \"order\") VALUES ('Notebook Y', 'stationery', 12.00, true, 'Berlin', 4)")
            db.commit()

    def test_select_all(self):
        with DatabaseSession() as db:
            # All rows
            all_rows = db.select_all('test_crud_table')
            self.assertEqual(len(all_rows), 4)

            # Filtered by category
            books = db.select_all('test_crud_table', category='books')
            self.assertCountEqual([b['name'] for b in books], ['Book A', 'Book B'])

            # Projected columns: only the requested keys are returned
            names = db.select_all('test_crud_table', columns=['name', 'price'], category='books')
            self.assertCountEqual(names, [{'name': 'Book A', 'price': Decimal('19.99')},
                                          {'name': 'Book B', 'price': Decimal('29.99')}])

            # Several filters are combined with AND
            self.assertEqual([r['name'] for r in db.select_all('test_crud_table', category='stationery',
                                                               in_stock=True)], ['Notebook Y'])
            # Column lists as comma-separated string
            self.assertEqual(db.select_one('test_crud_table', columns='name, price', name='Pen X'),
                             {'name': 'Pen X', 'price': Decimal('3.50')})

    def test_select_one(self):
        with DatabaseSession() as db:
            row = db.select_one('test_crud_table', name='Pen X')
            self.assertIsNotNone(row)
            self.assertEqual(row['category'], 'stationery')
            self.assertFalse(row['in_stock'])

            # Not found returns None
            none_row = db.select_one('test_crud_table', name='Nonexistent')
            self.assertIsNone(none_row)

    def test_select_many(self):
        with DatabaseSession() as db:
            # 4 rows match; size limits the result
            self.assertEqual(len(db.select_many('test_crud_table', 3)), 3)
            self.assertEqual(len(db.select_many('test_crud_table', 10)), 4)
            for bad_size in (0, -1, None):
                with self.assertRaises(caddix.CaddixSessionError):
                    db.select_many('test_crud_table', bad_size)

    def test_select_scalar(self):
        with DatabaseSession() as db:
            price = db.select_scalar('test_crud_table', 'price', name='Book A')
            self.assertEqual(price, Decimal('19.99'))

    def test_select_list(self):
        with DatabaseSession() as db:
            names = db.select_list('test_crud_table', 'name', in_stock=True)
            self.assertCountEqual(names, ['Book A', 'Book B', 'Notebook Y'])
            self.assertEqual(db.select_list('test_crud_table', 'name', name='nobody'), [])

    def test_select_dict(self):
        with DatabaseSession() as db:
            catalog = db.select_dict('test_crud_table', 'name', 'price', category='books')
            self.assertEqual(catalog, {'Book A': Decimal('19.99'), 'Book B': Decimal('29.99')})

    def test_insert_with_various_returning_modes(self):
        with DatabaseSession() as db:
            # 1. Returning single column name
            ret1 = db.insert('test_crud_table', returning='id', name='Ruler Z', category='stationery', price=2.00)
            self.assertIn('id', ret1)

            # 2. Returning list of columns
            ret2 = db.insert('test_crud_table', returning=['id', 'name'], name='Eraser E', category='stationery', price=1.50)
            self.assertIn('id', ret2)
            self.assertEqual(ret2['name'], 'Eraser E')

            # 3. Returning '*'
            ret3 = db.insert('test_crud_table', returning='*', name='Mug M', category='merch', price=9.99)
            self.assertEqual(ret3['category'], 'merch')

            # 4. Returning None (no returning clause)
            ret_none = db.insert('test_crud_table', name='Folder F', category='stationery', price=4.00)
            self.assertIsNone(ret_none)

            db.commit()

        # Verify inserted count
        with DatabaseSession() as db:
            total = db.execute_fetchscalar("SELECT COUNT(*) FROM test_crud_table")
            self.assertEqual(total, 8)

    def test_update_operation(self):
        with DatabaseSession() as db:
            # Update price with returning
            res = db.update(
                'test_crud_table',
                values={'price': 24.99, 'in_stock': False},
                returning=['name', 'price', 'in_stock'],
                name='Book A'
            )
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]['name'], 'Book A')
            self.assertEqual(res[0]['price'], Decimal('24.99'))
            self.assertFalse(res[0]['in_stock'])

            # Update without returning returns None
            ret = db.update('test_crud_table', values={'in_stock': True}, category='stationery')
            self.assertIsNone(ret)
            db.commit()

        # Verify persistence
        with DatabaseSession() as db:
            row = db.select_one('test_crud_table', name='Book A')
            self.assertEqual(row['price'], Decimal('24.99'))

    def test_update_check_changes(self):
        with DatabaseSession() as db:
            # Updating with same values and check_changes=True -> returns empty list if returning, rowcount=0
            res = db.update(
                'test_crud_table',
                values={'price': 19.99, 'category': 'books'},
                returning=['id', 'name'],
                check_changes=True,
                name='Book A'
            )
            self.assertEqual(len(res), 0)

            # Updating with different value and check_changes=True -> performs update
            res = db.update(
                'test_crud_table',
                values={'price': 25.00},
                returning=['id', 'name', 'price'],
                check_changes=True,
                name='Book A'
            )
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]['price'], Decimal('25.00'))

    def test_delete_operation(self):
        with DatabaseSession() as db:
            # Delete single item
            db.delete('test_crud_table', name='Pen X')
            
            # Verify deleted
            self.assertIsNone(db.select_one('test_crud_table', name='Pen X'))

            # Delete by category
            db.delete('test_crud_table', category='books')
            books = db.select_all('test_crud_table', category='books')
            self.assertEqual(len(books), 0)
            db.commit()

    def test_delete_safety_protection(self):
        with DatabaseSession() as db:
            # Attempting to delete all rows without criteria and without allow_all=True must raise CaddixSessionError
            with self.assertRaises(caddix.CaddixSessionError) as ctx:
                db.delete('test_crud_table')
            self.assertIn("allow_all=True", str(ctx.exception))

            # Explicit allow_all=False also raises CaddixSessionError
            with self.assertRaises(caddix.CaddixSessionError):
                db.delete('test_crud_table', allow_all=False)

            # Explicit allow_all=True allows deleting all rows
            deleted = db.delete('test_crud_table', allow_all=True, returning='*')
            self.assertEqual(len(deleted), 4)

            # Table is now empty
            remaining = db.select_all('test_crud_table')
            self.assertEqual(len(remaining), 0)
            db.commit()

    def test_update_safety_protection(self):
        with DatabaseSession() as db:
            # Updating all rows without criteria and without allow_all=True must raise CaddixSessionError
            with self.assertRaises(caddix.CaddixSessionError) as ctx:
                db.update('test_crud_table', values={'in_stock': False})
            self.assertIn("allow_all=True", str(ctx.exception))

            # Empty values still run no query and do not raise
            self.assertEqual(db.update('test_crud_table', values={}), 0)

            # Explicit allow_all=True updates every row
            updated = db.update('test_crud_table', values={'in_stock': False}, allow_all=True, returning='id')
            self.assertEqual(len(updated), 4)
            self.assertEqual(db.select_list('test_crud_table', 'in_stock'), [False] * 4)

    def test_reserved_keywords_in_column_names(self):
        with DatabaseSession() as db:
            # Columns "from" and "order"
            row = db.select_one('test_crud_table', _from='Berlin', _order=1)
            self.assertIsNotNone(row)
            self.assertEqual(row['name'], 'Book A')

            # Insert with leading underscores
            inserted = db.insert('test_crud_table', returning='*', name='Special Item', _from='Frankfurt', _order=99)
            self.assertEqual(inserted['from'], 'Frankfurt')
            self.assertEqual(inserted['order'], 99)

            # Update using leading underscore
            db.update('test_crud_table', values={'from': 'Cologne', 'order': 100}, name='Special Item')
            updated = db.select_one('test_crud_table', name='Special Item')
            self.assertEqual(updated['from'], 'Cologne')
            self.assertEqual(updated['order'], 100)

    def test_leading_underscore_columns_via_dicts(self):
        with DatabaseSession() as db:
            db.execute('DROP TABLE IF EXISTS test_underscore_table')
            db.execute('CREATE TABLE test_underscore_table (id serial primary key, "_intern" text, "intern" text)')

            # values= and where= are used verbatim; keywords still strip one underscore
            row = db.insert('test_underscore_table', returning='*', values={'_intern': 'raw'}, _intern='kw')
            self.assertEqual((row['_intern'], row['intern']), ('raw', 'kw'))

            self.assertEqual(db.select_one('test_underscore_table', where={'_intern': 'raw'})['id'], row['id'])
            self.assertEqual(db.select_scalar('test_underscore_table', '_intern', intern='kw'), 'raw')
            self.assertTrue(db.exists('test_underscore_table', where={'_intern': 'raw'}))
            self.assertEqual(db.select_list('test_underscore_table', '_intern', where={'_intern': 'raw'}), ['raw'])

            updated = db.update('test_underscore_table', values={'_intern': 'new'}, where={'_intern': 'raw'},
                                returning='_intern')
            self.assertEqual(updated, [{'_intern': 'new'}])

            # Batch rows are verbatim too
            self.assertEqual(db.insert_batch('test_underscore_table', [{'_intern': 'b1'}, {'_intern': 'b2'}]), 2)
            db.update_batch('test_underscore_table', [{'_intern': 'b1', 'intern': 'x'}],
                            update_columns=['intern'], where_columns=['_intern'])
            self.assertEqual(db.select_scalar('test_underscore_table', 'intern', where={'_intern': 'b1'}), 'x')

            deleted = db.delete('test_underscore_table', where={'_intern': 'b2'}, returning='_intern')
            self.assertEqual(deleted, [{'_intern': 'b2'}])

            # The same column in both forms is rejected
            with self.assertRaises(caddix.CaddixSessionError):
                db.select_all('test_underscore_table', where={'intern': 'a'}, _intern='b')
            with self.assertRaises(caddix.CaddixSessionError):
                db.insert('test_underscore_table', values={'intern': 'a'}, intern='b')

            # where= counts as a filter for the allow_all guard
            self.assertIsNone(db.delete('test_underscore_table', where={'_intern': 'none'}))
            with self.assertRaises(caddix.CaddixSessionError):
                db.delete('test_underscore_table', where={})
            db.execute('DROP TABLE test_underscore_table')
            db.commit()

    def test_none_filters_mean_is_null(self):
        with DatabaseSession() as db:
            db.insert('test_crud_table', name='No Category', category=None, price=1)
            self.assertEqual([r['name'] for r in db.select_all('test_crud_table', category=None)], ['No Category'])
            self.assertTrue(db.exists('test_crud_table', category=None))
            self.assertEqual(db.update('test_crud_table', values={'price': 2}, category=None, returning='name'),
                             [{'name': 'No Category'}])
            self.assertEqual(db.delete('test_crud_table', category=None, returning='name'),
                             [{'name': 'No Category'}])
            self.assertFalse(db.exists('test_crud_table', category=None))
            self.assertEqual(db.execute_fetchscalar("SELECT count(*) FROM test_crud_table"), 4)

    def test_update_check_changes_treats_null_correctly(self):
        with DatabaseSession() as db:
            db.update('test_crud_table', values={'category': None}, name='Book A')
            # NULL -> NULL is not a change, NULL -> value is
            self.assertEqual(db.update('test_crud_table', values={'category': None}, name='Book A',
                                       check_changes=True, returning='id'), [])
            self.assertEqual(len(db.update('test_crud_table', values={'category': 'x'}, name='Book A',
                                           check_changes=True, returning='id')), 1)

    def test_update_affects_only_matching_rows(self):
        with DatabaseSession() as db:
            updated = db.update('test_crud_table', values={'price': 1}, returning='name', category='books')
            self.assertCountEqual([r['name'] for r in updated], ['Book A', 'Book B'])
            self.assertEqual(db.select_dict('test_crud_table', 'name', 'price', category='stationery'),
                             {'Pen X': Decimal('3.50'), 'Notebook Y': Decimal('12.00')})
            self.assertEqual(db.update('test_crud_table', values={'price': 1}, returning='id', name='nobody'), [])

    def test_crud_does_not_commit(self):
        with DatabaseSession() as db:
            db.insert('test_crud_table', name='temp')
            db.update('test_crud_table', values={'price': 0}, name='Book A')
            db.delete('test_crud_table', name='Book B')
        with DatabaseSession() as db:
            self.assertFalse(db.exists('test_crud_table', name='temp'))
            self.assertEqual(db.select_scalar('test_crud_table', 'price', name='Book A'), Decimal('19.99'))
            self.assertTrue(db.exists('test_crud_table', name='Book B'))

    def test_schema_qualified_tables(self):
        with DatabaseSession() as db:
            db.execute("DROP SCHEMA IF EXISTS crud_schema CASCADE")
            db.execute("CREATE SCHEMA crud_schema")
            db.execute('CREATE TABLE crud_schema.items (id int primary key, "Name" text)')
            db.commit()
        try:
            with DatabaseSession() as db:
                db.insert('crud_schema.items', id=1, Name='Mixed Case')
                db.insert_batch('crud_schema.items', [{'id': 2, 'Name': 'b'}])
                db.upsert_batch('crud_schema.items', [{'id': 2, 'Name': 'B'}], conflict_columns='id')
                db.update('crud_schema.items', values={'Name': 'one'}, id=1)
                self.assertEqual(db.select_dict('crud_schema.items', 'id', 'Name'), {1: 'one', 2: 'B'})
                self.assertTrue(db.exists('crud_schema.items', id=2))
                for missing in ('crud_schema.missing', 'missing_schema.items'):
                    with DatabaseSession() as other, self.assertRaises(CaddixError) as ctx:
                        other.exists(missing)
                    self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedTable)
                db.delete('crud_schema.items', id=2)
                self.assertEqual(db.select_list('crud_schema.items', 'id'), [1])
                desc = db.tabledesc('crud_schema.items', asdict=True)
                self.assertTrue(desc['id']['primarykey'])
                self.assertEqual(desc['Name']['type'], 'text')
                # Unqualified names resolve through the search_path ("public" here), like in queries
                with DatabaseSession() as other, self.assertRaises(CaddixError) as ctx:
                    other.tabledesc('items')
                self.assertIsInstance(ctx.exception.orig, psycopg.errors.UndefinedTable)
        finally:
            with DatabaseSession() as db:
                db.execute("DROP SCHEMA crud_schema CASCADE")
                db.commit()

    def test_column_sets_and_empty_column_lists_are_rejected(self):
        with DatabaseSession() as db:
            with self.assertRaises(caddix.CaddixSessionError):
                db.select_all('test_crud_table', columns={'name', 'price'})
            with self.assertRaises(caddix.CaddixSessionError):
                db.select_all('test_crud_table', columns=[])
            with self.assertRaises(caddix.CaddixSessionError):
                db.insert('test_crud_table', returning={'id'}, name='x')
            self.assertIsNone(db.last_query)
            # Tuples, lists and comma strings keep their order
            for columns in (('price', 'name'), ['price', 'name'], 'price, name'):
                self.assertEqual(list(db.select_one('test_crud_table', columns=columns, name='Pen X')), ['price', 'name'])

    def test_legacy_kwargs_helper_name_still_works(self):
        self.assertEqual(DatabaseSession.__kwargs__({'_from': 1, '__x': 2}), {'from': 1, '__x': 2})
        self.assertIs(DatabaseSession.__kwargs__, DatabaseSession._strip_underscore)


if __name__ == '__main__':
    unittest.main()
