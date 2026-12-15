# Caddix - User Guide & Manual

This guide provides a comprehensive, practical walkthrough of **Caddix**, covering configuration management, connection pooling, transaction lifecycles, query execution, bulk operations, stored routines, and custom row mapping.

---

## 📑 Table of Contents

1. [Configuration Management (`caddix.Setup`)](#1-configuration-management-caddixsetup)
   - [Basic Setup](#basic-setup)
   - [Managing Multiple Databases](#managing-multiple-databases)
   - [Configuration Parameters](#configuration-parameters)
2. [Connection Pool (`caddix.PGPool`)](#2-connection-pool-caddixpgpool)
3. [Database Sessions & Transactions (`caddix.DatabaseSession`)](#3-database-sessions--transactions-caddixdatabasesession)
   - [Context Manager & Rollback-by-Default](#context-manager--rollback-by-default)
   - [Committing Transactions](#committing-transactions)
   - [Explicit / Non-Context Usage](#explicit--non-context-usage)
   - [Transaction Lifetime](#transaction-lifetime)
   - [Isolation Level and Session Settings](#isolation-level-and-session-settings)
   - [Web Frameworks & Repeated Setup](#web-frameworks--repeated-setup)
   - [Processes & fork](#processes--fork)
   - [Threading](#threading)
4. [Executing Raw SQL Queries](#4-executing-raw-sql-queries)
   - [Parameterized Execution (`execute`, `executemany`)](#parameterized-execution-execute-executemany)
   - [Cursor Fetch Methods](#cursor-fetch-methods)
   - [Combined Execute & Fetch Helpers](#combined-execute--fetch-helpers)
5. [SQL-Free Query Helpers (SELECT API)](#5-sql-free-query-helpers-select-api)
   - [Selecting Rows (`select_all`, `select_one`, `select_many`)](#selecting-rows-select_all-select_one-select_many)
   - [Scalar, List & Dict SELECTs (`select_scalar`, `select_list`, `select_dict`)](#scalar-list--dict-selects-select_scalar-select_list-select_dict)
   - [Python Keywords as Column Names (`_from`, `_class`, etc.)](#python-keywords-as-column-names-_from-_class-etc)
   - [NULL Value Handling](#null-value-handling)
   - [Current Scope, Complex Queries & Future Outlook](#current-scope-complex-queries--future-outlook)
6. [Data Manipulation (CRUD)](#6-data-manipulation-crud)
   - [Inserting Rows (`insert`)](#inserting-rows-insert)
   - [Updating Rows (`update`)](#updating-rows-update)
   - [Deleting Rows (`delete`)](#deleting-rows-delete)
7. [High-Performance Bulk Operations](#7-high-performance-bulk-operations)
   - [Lightning-Fast Batch Insert with PostgreSQL COPY (`insert_batch`)](#lightning-fast-batch-insert-with-postgresql-copy-insert_batch)
   - [Batch Update (`update_batch`)](#batch-update-update_batch)
   - [Batch Upsert / ON CONFLICT (`upsert_batch`)](#batch-upsert--on-conflict-upsert_batch)
8. [Stored Functions & Procedures](#8-stored-functions--procedures)
   - [Calling Functions (`func_scalar`, `func_one`, `func_all`, `call_func`)](#calling-functions-func_scalar-func_one-func_all-call_func)
   - [Positional and Named Arguments in Functions](#positional-and-named-arguments-in-functions)
   - [List and Dictionary Functions (`func_list`, `func_dict`)](#list-and-dictionary-functions-func_list-func_dict)
   - [Calling Stored Procedures (`call_proc`, `call_procedure`)](#calling-stored-procedures-call_proc-call_procedure)
9. [Result Mapping & Custom Row Factories](#9-result-mapping--custom-row-factories)
   - [Dictionaries (`dict_row`)](#dictionaries-dict_row---default)
   - [Tuples & Scalars (`tuple_row`, `scalar_row`)](#tuples--scalars-tuple_row-scalar_row)
   - [NamedTuples (`namedtuple_row`)](#namedtuples-namedtuple_row)
   - [Dataclasses & Custom Classes (`class_row`)](#dataclasses--custom-classes-class_row)
10. [Database Introspection & Utilities](#10-database-introspection--utilities)
    - [Check Existence (`exists`)](#check-existence-exists)
    - [Inspect Table Structure (`tabledesc`)](#inspect-table-structure-tabledesc)
11. [Error Handling & Debugging](#11-error-handling--debugging)
    - [Concurrency Errors (Deadlocks, Serialization, Timeouts)](#concurrency-errors-deadlocks-serialization-timeouts)
    - [Windows Notes](#windows-notes)
    - [Logging SQL Statements](#logging-sql-statements)
    - [Session Validation Errors (`CaddixSessionError`)](#session-validation-errors-caddixsessionerror)
12. [Complete Real-World Example](#12-complete-real-world-example)
13. [Related Documentation](#13-related-documentation)

---

## 1. Configuration Management (`caddix.Setup`)

### Basic Setup

Before opening sessions, register your database connection details via `caddix.Setup`:

```python
import caddix

caddix.Setup(
    databasename='mydatabase',
    username='myusername',
    password='mysecretpassword',
    hostname='localhost',
    port=5432,
    connect_timeout=10,
    application_name='my_service',
    ttl=30,               # Max. age of a pooled connection (from opening), checked on reuse
    max_connections=15,   # Max. idle connections kept in the pool (no limit on active ones)
    verbose=False         # Set to True for detailed query/param debug messages
)
```

### Managing Multiple Databases

You can register multiple independent database configurations using the `name` parameter:

```python
import caddix

# Primary read/write database (default)
caddix.Setup(
    name='default',
    databasename='production_db',
    username='app_user',
    password='app_password',
    hostname='primary-db.internal'
)

# Read-only replica or analytics database
caddix.Setup(
    name='analytics',
    databasename='warehouse_db',
    username='analyst',
    password='analyst_password',
    hostname='analytics-db.internal',
    ttl=60,
    max_connections=20
)

# Use the analytics database in a session
with caddix.DatabaseSession(configname='analytics') as db:
    report = db.execute_fetchall("SELECT date, SUM(revenue) FROM daily_sales GROUP BY date")
```

### Configuration Parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| `databasename` | `str` | *(required)* | Name of the PostgreSQL database. |
| `username` | `str` | `None` | Database user; `None` uses libpq's default (e.g. `PGUSER` or the OS user). |
| `password` | `str` | `None` | Database password; `None` uses libpq's default (e.g. `PGPASSWORD`, `.pgpass`). |
| `hostname` | `str` | `None` | Hostname or IP address of the database server; `None` uses libpq's default (local socket). |
| `port` | `int` | `5432` | Port number of the PostgreSQL server. |
| `name` | `str` | `'default'` | Unique identifier for this configuration setup. |
| `connect_timeout` | `int` | `10` | Timeout in seconds when connecting to PostgreSQL. |
| `application_name` | `str` | `'python'` | Application name displayed in `pg_stat_activity` and logs. |
| `ttl` | `int` | `10` | Maximum age in seconds of a pooled connection, counted from when it was opened. It is not an idle timeout and is not reset when the connection returns to the pool. It is checked only when a connection is taken from the pool (see [§2](#2-connection-pool-caddixpgpool)). |
| `max_connections` | `int` | `10` | Maximum number of idle connections kept in the pool. It does not limit simultaneous connections. A connection returned while the pool already holds this many idle connections is closed. |
| `verbose` | `bool` | `False` | Include full SQL statement and parameters in exception messages (disabled by default; intended for developer debugging). |
| `default_rowfactory` | `callable` | `dict_row` | Default cursor row factory (`dict_row`, `tuple_row`, etc.). |
| `cursor_factory` | `callable` | `None` | If set, overrides `default_rowfactory`. |
| `client_encoding` | `str` | `None` | PostgreSQL client encoding passed to libpq (see [§11](#11-error-handling--debugging)). |
| `options` | `str` | `None` | libpq `options` string with server settings for every connection of this profile, e.g. `'-c statement_timeout=5000 -c lock_timeout=2000'`. |
| `pre_ping` | `bool` | `False` | Test each pooled connection with `SELECT 1` before handing it out and replace it if the server has closed it (see [§2](#2-connection-pool-caddixpgpool)). |
| `reset_on_release` | `bool` | `True` | Run `DISCARD ALL` when a connection returns to the pool, so session state (see [§2](#2-connection-pool-caddixpgpool)) never reaches the next session. One extra round trip per session; `False` skips it. |
| `prepare_threshold` | `int \| None` | `5` | Passed to psycopg: executions after which a query is prepared on the server. `None` disables preparing (PgBouncer in transaction mode without prepared statement support). |

---

## 2. Connection Pool (`caddix.PGPool`)

Caddix manages connections via a thread-safe `queue.Queue` backed pool.

- **Automatic Lifecycle**: `DatabaseSession` borrows a connection from the pool when it is created and returns it on exit. Already open connections are reused, which avoids the cost of connecting for every session.
- **Never Waits**: If no idle connection is available, a new one is opened immediately. The pool does not limit or queue active sessions; the limit is the server's `max_connections`.
- **Checks on Acquisition**: Each idle candidate taken from the pool is checked in this order, and skipped (and closed) if a check fails:
  1. The connection is closed or marked broken by psycopg.
  2. It is older than `ttl` seconds.
  3. It is not idle and cannot be rolled back.
  4. With `pre_ping=True` only: `SELECT 1` fails.

  If no candidate passes, a new connection is opened. There is no background thread; nothing is checked while connections sit idle.
- **TTL Semantics**: `ttl` is the maximum age of a connection, counted from when it was opened. It is not an idle timeout and is not reset when the connection returns to the pool. A session that takes a connection just before it expires keeps it until the session ends.
- **Returning Connections**: On exit the session rolls back and returns the connection. If the pool already holds `max_connections` idle connections, the returned one is closed instead. Closed or broken connections are not returned.
- **Clean Connections**: With `reset_on_release=True` (default) a returned connection is cleaned with `DISCARD ALL`: settings changed with `SET` (`search_path`, `statement_timeout`, `SET ROLE`, ...), temporary tables, session-level advisory locks and `LISTEN` registrations end with the session that created them, even if it committed. This costs one round trip per session. With `reset_on_release=False` such state stays on the connection and is seen by whichever session gets it next. Caddix deliberately has no autocommit, isolation level or read-only mode; do not change these flags on `db.con` (set the isolation level through `options` instead, see [Isolation Level and Session Settings](#isolation-level-and-session-settings)).
- **PgBouncer**: In transaction pooling mode, consecutive transactions of one session may run on different server connections. If PgBouncer does not track prepared statements (`max_prepared_statements = 0`, or versions before 1.21), set `prepare_threshold=None` to avoid errors such as `prepared statement "_pg3_0" does not exist`.
- **Connections Closed by the Server**: If the server ends an idle connection (restart, `pg_terminate_backend`, `idle_session_timeout`, a firewall or NAT timeout), psycopg only notices on the next query. Without `pre_ping`, the first query of the next session using that connection fails with a `CaddixError`; the broken connection is then discarded and later sessions work again. With `pre_ping=True` the dead connection is detected and replaced before the session gets it, at the cost of one extra round trip per session. A `ttl` shorter than the server's or network's idle timeout reduces, but does not remove, the risk.
- **Standalone Connection**: You can obtain a direct, unmanaged `psycopg.Connection` using `single_connect()` if needed:
  ```python
  with caddix.PGPool(configname='default') as pool:
      raw_conn = pool.single_connect()
  try:
      ...
  finally:
      raw_conn.close()
  ```
  Creating a `PGPool` checks out a pooled connection; the `with` block returns it.
- **Closing Idle Connections**: `caddix.PGPool.close_all()` closes the idle connections of all profiles, `close_all('name')` those of one profile, and returns how many were closed. Connections used by an open session are not affected; they return to the pool when the session ends, and the pool refills on demand. It runs automatically when the interpreter exits, so pooled connections end cleanly. Call it yourself in a framework shutdown hook if you want to close them earlier, e.g. Litestar `on_shutdown=[lambda: caddix.PGPool.close_all()]`. Wrap it in a `lambda`: Litestar passes the app object to hooks that accept an argument, which `close_all` would take as a profile name.
- **One Pool per Profile**: Each profile name owns exactly one pool and keeps the settings of its first registration. Calling `Setup` again with the same name and **identical** settings does nothing, so code that runs more than once is safe (see [Web Frameworks & Repeated Setup](#web-frameworks--repeated-setup)). Row factories count as identical when name, code and the classes or functions they use match, so `class_row(User)` registered twice is fine, also when the module defining `User` runs twice. A second `Setup` with the same name but **different** settings raises `CaddixSessionError` naming the differing parameters (never their values); register other settings under another name. Assigning a profile directly via `Setup()['name'] = {...}` raises too. `Setup.configs` and every profile in it are read-only.

---

## 3. Database Sessions & Transactions (`caddix.DatabaseSession`)

`caddix.DatabaseSession` is your main gateway for executing queries and managing transactions.

### Context Manager & Rollback-by-Default

Caddix enforces a **safe-by-default** transaction model:

```python
with caddix.DatabaseSession() as db:
    db.insert('orders', user_id=42, total=99.95)
    # If an exception occurs, or if db.commit() is omitted,
    # Caddix automatically rolls back all changes upon leaving this block!
    db.commit()  # Explicitly commit to persist changes
```

### Committing Transactions

Call `db.commit()` at any logical checkpoint within your session to save your operations to disk.

```python
with caddix.DatabaseSession() as db:
    db.update('accounts', values={'balance': 100}, id=1)
    db.update('accounts', values={'balance': 200}, id=2)
    db.commit()
```

### Explicit / Non-Context Usage

While the `with` statement is strongly recommended, you can also manage sessions manually:

```python
db = caddix.DatabaseSession()
try:
    users = db.select_all('users', active=True)
    db.commit()
finally:
    db.close()   # rolls back anything uncommitted and returns the connection to the pool
```

After `close()` the session is finished: further calls, including the `fetch*` methods, raise `CaddixSessionError`, because the connection may already belong to another session.

### Transaction Lifetime

Caddix uses psycopg's default, non-autocommit mode:

- The first statement in a session starts a transaction. All further statements run in that transaction until `db.commit()` or `db.rollback()`.
- After `commit()` or `rollback()`, the session stays usable; the next statement starts a new transaction.
- If a statement fails, PostgreSQL aborts the transaction. Further statements raise `InFailedSqlTransaction` until you call `db.rollback()`.
- Leaving the `with` block rolls back whatever is not committed.

### Isolation Level and Session Settings

Caddix uses the server default isolation level (normally `READ COMMITTED`) unless you change it. Because connections are reused, settings that outlive a transaction would leak into later sessions of the same profile. Use one of these patterns:

- **Per profile** (applies to every connection of the profile), via `options`:
  ```python
  caddix.Setup(
      name='billing',
      databasename='billing',
      options='-c default_transaction_isolation=serializable -c lock_timeout=2000 -c statement_timeout=30000',
  )
  ```
- **Per transaction** (reset automatically at commit or rollback):
  ```python
  with caddix.DatabaseSession() as db:
      db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")  # must be the first statement
      db.execute("SET LOCAL lock_timeout = '2s'")
      ...
      db.commit()
  ```

Avoid plain `SET ...` and `db.con.isolation_level = ...` in pooled sessions, because they stay active on the connection after it returns to the pool.

How deadlocks, serialization failures and timeouts surface is shown in [Concurrency Errors](#concurrency-errors-deadlocks-serialization-timeouts).

### Web Frameworks & Repeated Setup

Some setups run the code that calls `caddix.Setup(...)` more than once in the same process:

- `python main.py` where `main.py` calls `uvicorn.run("main:app")`: the file runs once as `__main__` and again when uvicorn imports `main` (with `reload=True` in the worker process as well).
- Startup or lifespan hooks (Litestar `on_startup`, FastAPI/Starlette `lifespan`) run once per app instance, e.g. for every `TestClient` in a test suite.
- Notebook cells that are run again, or a module importable under two names (`src.app.db` and `app.db`).

With identical settings this is harmless: the profile and its pool are kept. Register profiles in one place, at module level or in a startup hook:

```python
# db.py
import caddix

caddix.Setup(databasename='shop', username='app', password='secret', hostname='db', name='default')
```

```python
# app.py
from litestar import Litestar, get
import caddix
import db  # registers the profile

@get("/users", sync_to_thread=True)  # caddix is blocking: run the handler in a worker thread
def list_users() -> list[dict]:
    with caddix.DatabaseSession() as session:
        return session.select_all('users')

app = Litestar([list_users])
```

Worker processes each have their own pool, whether they import the app themselves (`uvicorn --workers`, `litestar run --wc`) or are forked from a preloaded parent (gunicorn `--preload`, see [Processes & fork](#processes--fork)). If settings legitimately differ (e.g. read from an environment that changed), the second `Setup` raises; use a different profile name for the other settings.

### Processes & fork

Each process has its own pool. A process started with `fork()` (gunicorn `--preload`, Celery prefork workers, `multiprocessing` with the `fork` start method, `os.fork()`) starts with empty pools and opens its own connections. Connections inherited from the parent are never used by the child, and dropping them never ends the parent's server sessions.

- A `DatabaseSession` opened before the fork belongs to the parent. In the child, using it raises `CaddixSessionError`; `close()` in the child only drops it and never rolls back the parent's transaction. Open a new session in the child.
- Profiles registered before the fork are inherited and can be used directly. Registering the same profile again in the child (identical settings) is harmless.
- Processes started with `spawn` or `forkserver` (`uvicorn --workers`, `litestar run --wc`, Windows, macOS default) import everything fresh and are not affected.

### Threading

- The pool is thread-safe; any number of threads can open their own sessions at the same time.
- A `DatabaseSession` has no thread affinity or thread-local state. Using one session **sequentially** from different threads is supported, for example an asyncio application that runs each blocking call via `anyio.to_thread.run_sync` or `asyncio.to_thread`. Uncommitted changes stay visible to the following calls because it is the same connection and transaction.
- Using one session **concurrently** from several threads is not supported. All calls share one cursor and `last_query`, so results and errors of different threads would mix. Open one session per thread or task instead.

---

## 4. Executing Raw SQL Queries

For complex queries (JOINs, aggregations, window functions), you can execute raw SQL with secure named parameter binding.

### Parameterized Execution (`execute`, `executemany`)

```python
with caddix.DatabaseSession() as db:
    # Single query with named parameters %(param)s
    db.execute(
        """
        SELECT u.id, u.username, COUNT(o.id) AS order_count
        FROM users u
        LEFT JOIN orders o ON o.user_id = u.id
        WHERE u.created_at >= %(since)s
        GROUP BY u.id, u.username
        HAVING COUNT(o.id) > %(min_orders)s
        """,
        since='2025-01-01',
        min_orders=5
    )

    # Batch execution with executemany
    db.executemany(
        "INSERT INTO audit_log (action, user_id) VALUES (%(action)s, %(uid)s)",
        [
            {'action': 'LOGIN', 'uid': 1},
            {'action': 'LOGOUT', 'uid': 2},
        ]
    )

    # Collect RETURNING rows of every execution
    db.executemany(
        "INSERT INTO audit_log (action, user_id) VALUES (%(action)s, %(uid)s) RETURNING id",
        [{'action': 'LOGIN', 'uid': 3}, {'action': 'LOGIN', 'uid': 4}],
        returning=True,
    )
    new_ids = db.fetchall_results()   # rows from both inserts
    db.commit()
```

### Cursor Fetch Methods

After calling `db.execute()`, fetch results using any of the specialized fetch helpers:

```python
with caddix.DatabaseSession() as db:
    db.execute("SELECT id, username, email FROM users WHERE role = %(role)s", role='admin')

    # 1. Fetch single row (as dict) or None
    first_admin = db.fetchone()

    # 2. Fetch all rows (as list of dicts)
    all_admins = db.fetchall()

    # 3. Fetch up to N rows
    batch = db.fetchmany(10)

    # 4. Fetch single scalar value from the first column of the first row
    db.execute("SELECT COUNT(*) FROM users")
    total_users = db.fetchscalar()  # e.g. 1500

    # 5. Fetch a flat list of values from the first column across all rows
    db.execute("SELECT email FROM users WHERE active = true")
    email_list = db.fetchlist()     # ['a@test.com', 'b@test.com', ...]

    # 6. Fetch a dictionary mapping column 1 (key) -> column 2 (value)
    db.execute("SELECT id, username FROM users")
    id_to_user_map = db.fetchdict() # {1: 'alice', 2: 'bob', ...}
```

### Combined Execute & Fetch Helpers

Execute SQL and fetch results in a single concise call:

```python
with caddix.DatabaseSession() as db:
    # Execute and fetch one row
    user = db.execute_fetchone("SELECT * FROM users WHERE id = %(id)s", id=42)

    # Execute and fetch all rows
    active_users = db.execute_fetchall("SELECT * FROM users WHERE active = %(a)s", a=True)

    # Execute and fetch multiple rows
    sample = db.execute_fetchmany("SELECT * FROM events", size=5)

    # Execute and fetch a scalar
    user_count = db.execute_fetchscalar("SELECT COUNT(*) FROM users")

    # Execute and fetch flat list
    emails = db.execute_fetchlist("SELECT email FROM users WHERE active = %(a)s", a=True)

    # Execute and fetch key-value dictionary
    sku_price_map = db.execute_fetchdict("SELECT sku, price FROM products")
```

---

## 5. SQL-Free Query Helpers (SELECT API)

Caddix provides expressive, SQL-injection-proof helpers for common `SELECT` operations.

### Selecting Rows (`select_all`, `select_one`, `select_many`)

```python
with caddix.DatabaseSession() as db:
    # 1. select_all: get all matching records
    all_admins = db.select_all('users', role='admin', active=True)

    # Select specific columns only
    user_names = db.select_all('users', columns=['id', 'username'], active=True)

    # 2. select_one: get first matching record (or None)
    user = db.select_one('users', id=10)

    # 3. select_many: limit result set size
    recent_signups = db.select_many('users', size=5, active=True)
```

`select_one`, `select_scalar` and `select_many` add `LIMIT 1` or `LIMIT size`, so only the rows returned are transferred. None of them adds an ordering: without `ORDER BY` (raw SQL) PostgreSQL may return any matching rows.

### Scalar, List & Dict SELECTs (`select_scalar`, `select_list`, `select_dict`)

```python
with caddix.DatabaseSession() as db:
    # Get a single column's value
    email = db.select_scalar('users', column='email', id=42)

    # Get a list of column values
    all_tags = db.select_list('tags', column='name', category='tech')

    # Get a dictionary mapping primary key to a column value
    id_name_dict = db.select_dict('users', column_key='id', column_value='username', active=True)
```

### Python Keywords as Column Names (`_from`, `_class`, etc.)

If your database table has column names that collide with Python reserved keywords (such as `from`, `class`, `type`, `import`, `order`, `group`), prefix the argument with an underscore `_`:

```python
with caddix.DatabaseSession() as db:
    # '_from' is automatically mapped to column 'from'
    # '_type' is automatically mapped to column 'type'
    messages = db.select_all('messages', _from='support@example.com', _type='urgent')
```

Exactly one leading underscore is removed from keyword arguments. **Dictionaries are always used verbatim.** To address a column whose real name starts with an underscore (for example `_intern`), pass it in a dict: `where=` for filters (all `select_*` methods, `exists`, `update`, `delete`), `values=` for `insert` and `update`, and the row dicts of the batch methods:

```python
with caddix.DatabaseSession() as db:
    db.insert('contracts', values={'_intern': 'x'}, title='Contract A')  # dict + keywords can be combined
    row = db.select_one('contracts', where={'_intern': 'x'})
    db.update('contracts', values={'_intern': 'y'}, where={'_intern': 'x'})
    db.delete('contracts', where={'_intern': 'y'})
    db.commit()
```

Giving the same column both in a dict and as a keyword raises `CaddixSessionError`.

### NULL Value Handling

Passing `None` as a value automatically translates to SQL `IS NULL`:

```python
with caddix.DatabaseSession() as db:
    # Generates: WHERE deleted_at IS NULL AND verified = true
    active_users = db.select_all('users', deleted_at=None, verified=True)
```

### Current Scope, Complex Queries & Future Outlook

The SQL-free `select_*` helpers are intentionally lightweight and focused on exact-match equality filters (`column=value`) and `IS NULL` checks (`column=None`).

#### Handling Advanced Queries with Raw SQL
When your application requires advanced SQL query capabilities, use Caddix's parameterized `execute_*` helpers (such as `execute_fetchall` or `execute_fetchone`):
- **Comparison operators**: `>`, `<`, `>=`, `<=`, `!=` / `<>`
- **Set inclusion & pattern matching**: `IN (...)`, `LIKE`, `ILIKE`
- **Complex boolean logic**: `OR` conditions, parentheses, expressions
- **Sorting & Pagination**: Explicit `ORDER BY`, `LIMIT`, and `OFFSET`

```python
with caddix.DatabaseSession() as db:
    # Advanced filtering, pattern matching, ordering, and pagination
    active_users = db.execute_fetchall(
        """
        SELECT id, username, email, score
        FROM users
        WHERE (score > %(min_score)s OR role = %(role)s)
          AND status IN (%(s1)s, %(s2)s)
          AND email LIKE %(pattern)s
        ORDER BY score DESC, created_at ASC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        min_score=100,
        role='admin',
        s1='active',
        s2='verified',
        pattern='%@company.com',
        limit=25,
        offset=50
    )
```

#### Note on Future Enhancements
Extended query-building features (such as comparison operators, custom ordering, or pagination syntax) may be considered and introduced in future versions. However, this is an open possibility without guarantees or fixed schedules; currently, parameterized Raw SQL is the standard and recommended approach for non-trivial querying.

---

## 6. Data Manipulation (CRUD)

### Inserting Rows (`insert`)

Insert single records and optionally return generated values (`id`, timestamps, etc.):

```python
with caddix.DatabaseSession() as db:
    # Simple insert
    db.insert('users', username='alice', email='alice@example.com', role='member')
    db.commit()

    # Insert with RETURNING (e.g. auto-incremented ID)
    result = db.insert('users', returning='id', username='bob', email='bob@example.com')
    print("New User ID:", result['id'])
    db.commit()

    # Insert with RETURNING all columns
    new_user = db.insert('users', returning='*', username='charlie', email='charlie@example.com')
    print("Created at:", new_user['created_at'])
    db.commit()
```

### Updating Rows (`update`)

Update rows matching specific filter criteria:

```python
with caddix.DatabaseSession() as db:
    # Update active status for guest accounts
    db.update('users', values={'active': False}, role='guest')
    db.commit()

    # Update with RETURNING clause
    updated_rows = db.update(
        'users',
        values={'last_login': '2025-11-19'},
        returning='id, email',
        id=42
    )
    db.commit()

    # Intentionally updating all rows in a table requires allow_all=True
    db.update('users', values={'newsletter': False}, allow_all=True)
    db.commit()
```

> 🛡️ **Safety Guard**: Calling `db.update('table_name', values=...)` without WHERE filter criteria raises a `CaddixSessionError`, just like `delete()`. To intentionally update all rows, pass `allow_all=True`.

### Deleting Rows (`delete`)

Delete specific rows matching filter arguments:

```python
with caddix.DatabaseSession() as db:
    # Delete specific user
    db.delete('users', id=99)
    db.commit()

    # Delete all inactive guest accounts
    db.delete('users', role='guest', active=False)
    db.commit()

    # Intentionally deleting all rows in a table requires allow_all=True
    db.delete('temp_logs', allow_all=True)
    db.commit()
```

> 🛡️ **Safety Guard**: Calling `db.delete('table_name')` without WHERE filter criteria will raise a `CaddixSessionError` to prevent accidental full-table data loss. To intentionally delete all rows, pass `allow_all=True`.

---

## 7. High-Performance Bulk Operations

When inserting or updating hundreds, thousands, or millions of records, standard loops are too slow. Caddix provides dedicated high-performance batch methods.

### Lightning-Fast Batch Insert with PostgreSQL COPY (`insert_batch`)

When `returning=None`, `insert_batch` uses PostgreSQL's native streaming **`COPY FROM STDIN`** protocol:

```python
records = [
    {'device_id': 1, 'temperature': 21.4, 'humidity': 45.2, 'recorded_at': '2025-11-19 12:00:00'},
    {'device_id': 2, 'temperature': 22.1, 'humidity': 43.8, 'recorded_at': '2025-11-19 12:00:01'},
    # ... thousands of sensor readings
]

with caddix.DatabaseSession() as db:
    # Ingests large datasets in milliseconds
    count = db.insert_batch('telemetry', records)
    db.commit()
    print(f"Successfully ingested {count} telemetry records.")
```

Columns are taken from the first row. Later rows may leave keys out (they are stored as `NULL`), but a key that the first row does not have raises `CaddixSessionError`, so no value is dropped silently. Put every column into the first row, with `None` if needed.

If you need returned IDs or values, pass `returning='id'`:
```python
with caddix.DatabaseSession() as db:
    new_ids = db.insert_batch('users', records, returning='id')
    db.commit()
```

### Batch Update (`update_batch`)

Update multiple records in a single batch query:

```python
updates = [
    {'id': 1, 'status': 'PROCESSED', 'attempts': 3},
    {'id': 2, 'status': 'FAILED', 'attempts': 5},
    {'id': 3, 'status': 'PROCESSED', 'attempts': 1},
]

with caddix.DatabaseSession() as db:
    # Update 'status' and 'attempts' matching by 'id'
    db.update_batch(
        'job_queue',
        values=updates,
        update_columns=['status', 'attempts'],
        where_columns=['id']
    )
    db.commit()
```

`where_columns` are compared with `=`. A row whose key column is NULL is never matched, even if the mapping contains `None` for that key.

### Batch Upsert / ON CONFLICT (`upsert_batch`)

Insert rows or update them automatically on primary key or unique constraint conflicts (`INSERT ... ON CONFLICT DO UPDATE`):

```python
products = [
    {'sku': 'PRD-001', 'title': 'Mechanical Keyboard', 'price': 129.99, 'stock': 45},
    {'sku': 'PRD-002', 'title': 'Wireless Mouse', 'price': 39.99, 'stock': 120},
]

with caddix.DatabaseSession() as db:
    # If 'sku' conflicts, update 'price' and 'stock'
    db.upsert_batch(
        'products',
        values=products,
        conflict_columns=['sku'],
        update_columns=['price', 'stock']
    )
    db.commit()

    # Or update ALL non-conflict columns by passing update_columns='*'
    db.upsert_batch('products', products, conflict_columns=['sku'], update_columns='*')
    db.commit()
```

---

## 8. Stored Functions & Procedures

Caddix provides first-class, secure methods for executing PostgreSQL stored functions and stored procedures directly, eliminating the need to write boilerplate SQL (`SELECT * FROM ...` or `CALL ...`).

### Calling Functions (`func_scalar`, `func_one`, `func_all`, `call_func`)

Depending on what your PostgreSQL function returns, Caddix provides intuitive helper methods:

- **`func_scalar(funcname, *args, **kwargs)`**: Executes `SELECT funcname(...)` and returns a single scalar value.
- **`func_one(funcname, *args, **kwargs)`**: Executes `SELECT * FROM funcname(...)` and returns a single row.
- **`func_all(funcname, *args, **kwargs)`** (or **`call_func`** / **`call_function`**): Executes `SELECT * FROM funcname(...)` and returns all rows as a list.
- **`func_many(funcname, size, *args, **kwargs)`**: Executes `SELECT * FROM funcname(...)` and returns up to `size` rows.

```python
with caddix.DatabaseSession() as db:
    # 1. Scalar function: returns single value (e.g. integer)
    total = db.func_scalar('calculate_order_total', 101, discount=0.10)
    print("Total:", total)

    # 2. Table function returning a single row
    profile = db.func_one('get_user_profile', user_id=42)
    print("User profile:", profile)

    # 3. Table function returning multiple rows
    active_users = db.func_all('get_active_users', min_rank=3)
    # or using call_func:
    # active_users = db.call_func('get_active_users', min_rank=3)
    for u in active_users:
        print(u['id'], u['name'])
```

### Positional and Named Arguments in Functions

Caddix supports positional arguments (`*args`), PostgreSQL named arguments (`name => value` via `**kwargs`), and Python keyword sanitization (`_from`, `_class`, etc.):

```python
with caddix.DatabaseSession() as db:
    # Positional arguments: calculate_distance(lat1, lon1, lat2, lon2)
    dist = db.func_scalar('calculate_distance', 52.5200, 13.4050, 48.8566, 2.3522)

    # Named arguments (rendered safely as calculate_distance(lat1 => ..., ...))
    dist = db.func_scalar('calculate_distance', lat1=52.5200, lon1=13.4050, lat2=48.8566, lon2=2.3522)

    # Schema-qualified function names
    result = db.func_scalar('geo.calculate_distance', 52.52, 13.40, 48.85, 2.35)

    # Reserved Python keywords in argument names
    db.func_scalar('filter_logs', _from='2025-01-01', _to='2025-01-31')
```

### List and Dictionary Functions (`func_list`, `func_dict`)

- **`func_list(funcname, *args, **kwargs)`**: Extracts the first column of all returned rows into a flat Python list.
- **`func_dict(funcname, *args, **kwargs)`**: Converts 2-column result rows into a Python key-value dictionary.

```python
with caddix.DatabaseSession() as db:
    # Returns [101, 102, 103]
    active_ids = db.func_list('get_active_user_ids')

    # Function returning key/value pairs -> {'tax_rate': 0.19, 'currency': 'EUR'}
    settings = db.func_dict('get_app_settings', category='billing')
```

### Calling Stored Procedures (`call_proc`, `call_procedure`)

Use **`call_proc(procname, *args, **kwargs)`** (or alias **`call_procedure`**) to execute PostgreSQL stored procedures (`CALL proc(...)`):

- **Procedures without return values**: Executes the procedure and returns `None`.
- **Procedures with `OUT` / `INOUT` parameters**: Returns the output values as a dictionary (or row-factory format).

```python
with caddix.DatabaseSession() as db:
    # 1. Procedure performing database modifications (requires commit)
    db.call_proc('archive_old_records', threshold_days=90)
    db.commit()

    # 2. Procedure with OUT parameters (sum, prod)
    result = db.call_proc('calculate_stats', 10, 20, None, None)
    print("Stats:", result)  # {'sum': 30, 'prod': 200}
```

---

## 9. Result Mapping & Custom Row Factories

By default, Caddix returns rows as Python `dict` objects. You can easily switch to any psycopg-compatible row factory globally in `Setup` or per-session.

### Dictionaries (`dict_row`) - Default

```python
with caddix.DatabaseSession() as db:
    user = db.select_one('users', id=1)
    print(user['username'], user['email'])
```

### Tuples & Scalars (`tuple_row`, `scalar_row`)

```python
with caddix.DatabaseSession(cursor_factory=caddix.tuple_row) as db:
    row = db.select_one('users', id=1)
    print(row[0], row[1])  # (1, 'alice')
```

### NamedTuples (`namedtuple_row`)

```python
with caddix.DatabaseSession(cursor_factory=caddix.namedtuple_row) as db:
    user = db.select_one('users', id=1)
    print(user.id, user.username, user.email)
```

### Dataclasses & Custom Classes (`class_row`)

Automatically map query results directly into your Python `@dataclass` or custom classes:

```python
from dataclasses import dataclass
import caddix

@dataclass
class User:
    id: int
    username: str
    email: str
    active: bool

with caddix.DatabaseSession(cursor_factory=caddix.class_row(User)) as db:
    user_obj: User = db.select_one('users', id=1)
    print(isinstance(user_obj, User))  # True
    print(f"User: {user_obj.username} <{user_obj.email}>")
```

---

## 10. Database Introspection & Utilities

### Check Existence (`exists`)

Quickly check if at least one row matching your conditions exists:

```python
with caddix.DatabaseSession() as db:
    if db.exists('users', email='test@example.com'):
        print("An account with this email already exists.")
```

`exists()` runs `SELECT EXISTS (...)`: the server stops at the first match and returns one boolean, however large the table is. A table that does not exist raises `CaddixError` (`e.orig` is `psycopg.errors.UndefinedTable`) and, like any failed statement, aborts the transaction until `db.rollback()`. Table and column names are case-sensitive identifiers: `exists('Users')` looks for a table created as `"Users"`, not for `users`.

### Inspect Table Structure (`tabledesc`)

Read column names, data types, length, primary keys, foreign keys, and defaults directly from PostgreSQL's system catalog:

```python
with caddix.DatabaseSession() as db:
    # Get column metadata as a dictionary indexed by column name
    schema = db.tabledesc('users', asdict=True)
    
    print("Email type:", schema['email']['type'])          # e.g. 'character varying(255)'
    print("Is ID primary key?", schema['id']['primarykey']) # True
    print("Is email nullable?", not schema['email']['notnull'])
    print("Default value for created_at:", schema['created_at']['default'])
```

`tabledesc()` resolves names like a query does: schema-qualified names directly, unqualified names through the `search_path`, case-sensitive. It describes tables, partitioned tables, views, materialized views and foreign tables. A table that does not exist raises `CaddixError` (`e.orig` is `psycopg.errors.UndefinedTable`).

---

## 11. Error Handling & Debugging

Connection errors may show `�` if Psycopg decodes a message with the wrong encoding before a connection is established. If you know the message encoding, set `client_encoding` in `Setup`. For example, use `client_encoding='WIN1252'` only when the message is known to use Windows-1252; it is not correct for every Windows installation. This setting also affects successful sessions. By default it is unset, so existing connection behavior is unchanged.

If PostgreSQL reports too many connections, check the server and role connection limits as well as other processes using the database. `max_connections` only limits how many idle connections Caddix keeps; it does not limit simultaneous connections. Idle connections are checked for expiry when acquired again.

Errors during SQL execution (such as syntax errors or constraint violations) and errors while opening a connection (server unreachable, wrong password, `too many clients`) are wrapped in a `CaddixError`; `e.orig` holds the original Psycopg exception, e.g. `psycopg.OperationalError`. Connection error messages never contain the connection string, even with `verbose=True`.

By default, `verbose=False` is set to prevent SQL queries and sensitive parameters from unintentionally leaking into application logs or production outputs.

When `verbose=True` is explicitly enabled (recommended during development and debugging), the error message contains:
1. The exact SQL statement that failed.
2. The parameters passed to the statement.
3. The original psycopg exception class and message.

When `verbose=False` (default), only the sanitized primary database error message is included in the exception text. The original exception object remains accessible via `e.orig`.

```python
import caddix

try:
    with caddix.DatabaseSession() as db:
        db.execute("SELECT * FROM non_existing_table WHERE id = %(id)s", id=123)
except caddix.CaddixError as e:
    print("--- Caddix SQL Error ---")
    print("Original Exception:", e.orig)
    print("Full Debug Message:\n", e)
```

### Concurrency Errors (Deadlocks, Serialization, Timeouts)

Deadlocks, serialization failures, lock timeouts and statement timeouts are raised as `CaddixError`. The psycopg exception is available as `e.orig`, its SQLSTATE as `e.orig.sqlstate`:

| SQLSTATE | psycopg class (`e.orig`) | Cause |
|---|---|---|
| `40P01` | `psycopg.errors.DeadlockDetected` | Deadlock between transactions |
| `40001` | `psycopg.errors.SerializationFailure` | Conflict under `REPEATABLE READ` / `SERIALIZABLE` |
| `55P03` | `psycopg.errors.LockNotAvailable` | `lock_timeout` exceeded or `NOWAIT` lock not available |
| `57014` | `psycopg.errors.QueryCanceled` | `statement_timeout` exceeded |

The transaction is aborted afterwards. Roll back, then retry the whole transaction:

```python
import caddix

RETRYABLE = {'40P01', '40001'}

def transfer(amount, src, dst, attempts=3):
    with caddix.DatabaseSession() as db:
        for attempt in range(attempts):
            try:
                db.execute("UPDATE accounts SET balance = balance - %s WHERE id = %s", amount, src)
                db.execute("UPDATE accounts SET balance = balance + %s WHERE id = %s", amount, dst)
                db.commit()
                return
            except caddix.CaddixError as e:
                db.rollback()
                if e.orig.sqlstate not in RETRYABLE or attempt == attempts - 1:
                    raise
```

### Windows Notes

- **`localhost` can double the connect timeout.** `localhost` resolves to `::1` and `127.0.0.1`, and libpq tries both. Windows also does not fail fast on a closed port. If the server is unreachable, a connection attempt can take twice `connect_timeout`. Use `hostname='127.0.0.1'` for local servers if this matters.
- **Console encoding.** Data is transferred correctly, but printing non-ASCII results to a redirected or piped console may use a legacy code page (e.g. cp1252) and garble the output. Set `PYTHONUTF8=1` or run `python -X utf8`.

### Logging SQL Statements

Caddix logs each statement at DEBUG level on the `caddix` logger. Parameters are only logged when the profile uses `verbose=True`, so switching on DEBUG logging in production does not expose values by itself:

```python
import logging

logging.basicConfig()
logging.getLogger('caddix').setLevel(logging.DEBUG)
```

### Session Validation Errors (`CaddixSessionError`)

Logical errors (e.g. registering a profile name twice, calling `select_many()` without a size, `update()`/`delete()` without filters and without `allow_all=True`, or missing columns during batch updates) raise a `CaddixSessionError`:

```python
try:
    with caddix.DatabaseSession() as db:
        db.select_many('users', size=None)
except caddix.CaddixSessionError as e:
    print("Session Error:", e)
```

---

## 12. Complete Real-World Example

Here is a full, end-to-end example demonstrating user management with Caddix:

```python
from dataclasses import dataclass
import caddix

# 1. Setup Database Connection
caddix.Setup(
    databasename='myapp',
    username='postgres',
    password='secretpassword',
    hostname='localhost',
    port=5432,
    application_name='user_service',
    ttl=20
)

# 2. Define Domain Dataclass
@dataclass
class User:
    id: int
    username: str
    email: str
    role: str
    active: bool

def register_user(username: str, email: str, role: str = 'member') -> int:
    with caddix.DatabaseSession() as db:
        # Check if email is already taken
        if db.exists('users', email=email):
            raise ValueError(f"Email '{email}' is already registered.")

        # Insert new user and fetch generated ID
        result = db.insert('users', returning='id', username=username, email=email, role=role, active=True)
        db.commit()
        return result['id']

def get_active_admins() -> list[User]:
    # Query directly into Dataclass instances
    with caddix.DatabaseSession(cursor_factory=caddix.class_row(User)) as db:
        return db.select_all('users', role='admin', active=True)

def import_user_batch(user_records: list[dict]) -> int:
    with caddix.DatabaseSession() as db:
        # High-speed COPY ingestion
        count = db.insert_batch('users', user_records)
        db.commit()
        return count

# Run workflow
if __name__ == '__main__':
    new_id = register_user('marcus', 'marcus@example.com', role='admin')
    print(f"Registered admin with ID {new_id}")

    admins = get_active_admins()
    for admin in admins:
        print(f"Admin: {admin.username} ({admin.email})")
```

---

## 13. Related Documentation

- [**API Reference**](https://github.com/MarcusGros/caddix/blob/main/docs/API_REFERENCE.md): Full technical reference of all classes, methods, parameters, and exceptions.
- [**Architecture & Internals**](https://github.com/MarcusGros/caddix/blob/main/docs/ARCHITECTURE.md): Component mapping, lifecycle workflows, and security architecture.
- [**Developer & Contributor Guide**](https://github.com/MarcusGros/caddix/blob/main/docs/DEVELOPER_GUIDE.md): Setup instructions, testing guidelines, and conventions for contributors.
- [**Changelog**](https://github.com/MarcusGros/caddix/blob/main/CHANGELOG.md): Release history, breaking changes, and migration notes.
