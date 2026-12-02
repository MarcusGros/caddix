import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from testhelpers import fresh_setup
from caddix.base import DatabaseSession


class TestStressAndConcurrency(unittest.TestCase):
    """Concurrent sessions on one profile.

    Worker threads run through ThreadPoolExecutor and their results are read with
    ``future.result()``, which re-raises any exception or failed assertion from
    the worker in the test thread.
    """

    @classmethod
    def setUpClass(cls):
        fresh_setup(name='stress_pool', databasename='caddix', hostname='localhost', username='caddix',
                    password='caddix', verbose=True, max_connections=15, ttl=30)

    def setUp(self):
        with DatabaseSession('stress_pool') as db:
            db.execute("DROP TABLE IF EXISTS test_stress_table CASCADE")
            db.execute("""
                CREATE TABLE test_stress_table (
                    id serial primary key,
                    worker_id int,
                    seq int,
                    payload text
                )
            """)
            db.commit()

    @staticmethod
    def run_parallel(func, args_list, workers):
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(func, *args) for args in args_list]
            return [future.result() for future in futures]

    def test_concurrent_commits_and_rollbacks(self):
        worker_count, ops = 20, 10

        def worker(w_id):
            for seq in range(ops):
                with DatabaseSession('stress_pool') as db:
                    db.insert('test_stress_table', worker_id=w_id, seq=seq, payload=f'W{w_id}S{seq}')
                    if seq % 2 == 0:
                        db.commit()
                with DatabaseSession('stress_pool') as db:
                    # A worker only ever sees its own committed rows
                    seen = db.select_list('test_stress_table', 'seq', worker_id=w_id)
                    self.assertCountEqual(seen, [s for s in range(seq + 1) if s % 2 == 0])

        self.run_parallel(worker, [(i,) for i in range(worker_count)], workers=worker_count)

        with DatabaseSession('stress_pool') as db:
            rows = db.execute_fetchall("SELECT worker_id, seq FROM test_stress_table")
        expected = {(w, s) for w in range(worker_count) for s in range(0, ops, 2)}
        self.assertEqual({(r['worker_id'], r['seq']) for r in rows}, expected)
        self.assertEqual(len(rows), len(expected))

    def test_rapid_session_recycling_reuses_few_connections(self):
        pids = set()
        for i in range(200):
            with DatabaseSession('stress_pool') as db:
                self.assertEqual(db.execute_fetchscalar("SELECT %s::int", (i,)), i)
                pids.add(db.execute_fetchscalar("SELECT pg_backend_pid()"))
        # Sequential sessions only rotate through the idle connections already in the pool
        self.assertLessEqual(len(pids), 15)

    def test_large_batch_insert_streaming(self):
        record_count = 5000
        batch = [{'worker_id': i % 10, 'seq': i, 'payload': f'Bulk_{i}_' + 'X' * 50} for i in range(record_count)]

        start = time.monotonic()
        with DatabaseSession('stress_pool') as db:
            self.assertEqual(db.insert_batch('test_stress_table', batch), record_count)
            db.commit()
        duration = time.monotonic() - start

        with DatabaseSession('stress_pool') as db:
            stats = db.execute_fetchone("SELECT count(*) AS n, count(DISTINCT seq) AS seqs, "
                                        "min(seq) AS lo, max(seq) AS hi FROM test_stress_table")
            sample = db.select_one('test_stress_table', seq=4321)
        self.assertEqual(stats, {'n': record_count, 'seqs': record_count, 'lo': 0, 'hi': record_count - 1})
        self.assertEqual((sample['worker_id'], sample['payload']), (1, 'Bulk_4321_' + 'X' * 50))
        # Generous bound: COPY of 5,000 rows normally takes well under a second
        self.assertLess(duration, 5.0, f"COPY batch insert took too long: {duration:.2f}s")

    def test_readers_never_see_uncommitted_or_rolled_back_rows(self):
        stop = threading.Event()

        def reader():
            reads = 0
            while not stop.is_set():
                with DatabaseSession('stress_pool') as db:
                    payloads = db.select_list('test_stress_table', 'payload')
                for payload in payloads:
                    self.assertTrue(payload.startswith('committed'), f'reader saw {payload!r}')
                reads += 1
            return reads

        def writer(w_id):
            for i in range(20):
                with DatabaseSession('stress_pool') as db:
                    db.insert('test_stress_table', worker_id=w_id, seq=i, payload='rolled-back')
                    db.insert('test_stress_table', worker_id=w_id, seq=i, payload='never-committed')
                    db.rollback()
                    db.insert('test_stress_table', worker_id=w_id, seq=i, payload='committed')
                    db.commit()
                    db.insert('test_stress_table', worker_id=w_id, seq=i, payload='left-open')
                    # leaving the block rolls the last insert back

        with ThreadPoolExecutor(max_workers=7) as executor:
            readers = [executor.submit(reader) for _ in range(4)]
            writers = [executor.submit(writer, w) for w in range(3)]
            for future in writers:
                future.result()
            stop.set()
            read_counts = [future.result() for future in readers]

        self.assertTrue(all(count > 0 for count in read_counts))
        with DatabaseSession('stress_pool') as db:
            self.assertEqual(db.select_list('test_stress_table', 'payload'), ['committed'] * 60)


if __name__ == '__main__':
    unittest.main()
