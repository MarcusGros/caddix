import os
import queue

import psycopg

import caddix
from caddix.config import Configs
from caddix.pool import PGPool


# Port of the test server; CADDIX_TEST_PORT runs the suite against another local server.
TEST_PORT = int(os.environ.get('CADDIX_TEST_PORT', 5432))


def fresh_setup(name='default', **kwargs):
    """Register a test profile, discarding an earlier registration of the same name.

    Caddix forbids registering a name twice. Test classes reuse names such as
    'default' with different settings, so the old profile and its idle pooled
    connections are removed first. Only for tests.
    """
    pool = PGPool.queues.pop(name, None)
    while pool is not None:
        try:
            con, _ = pool.get_nowait()
        except queue.Empty:
            break
        try:
            con.close()
        except psycopg.Error:
            pass
    # Configs.configs is read-only; tests reach into the private store on purpose.
    Configs._configs.pop(name, None)
    # CADDIX_TEST_PORT runs the suite against another local server, e.g. a PostgreSQL 18 test cluster
    if 'hostname' in kwargs and 'port' not in kwargs and os.environ.get('CADDIX_TEST_PORT'):
        kwargs['port'] = int(os.environ['CADDIX_TEST_PORT'])
    return caddix.Setup(name=name, **kwargs)
