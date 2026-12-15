# Caddix User Guide

This guide explains how to use Caddix to work with a PostgreSQL database from Python. It starts with the basics and needs no prior database experience. Sections marked as advanced can be skipped until you need them.

For exact signatures and return values of every method, see the [API Reference](API_REFERENCE.md).

---

## Contents

1. [What Caddix does for you](#1-what-caddix-does-for-you)
2. [A few words first](#2-a-few-words-first)
3. [Installation](#3-installation)
4. [Connecting to a database](#4-connecting-to-a-database)
5. [Sessions and saving changes](#5-sessions-and-saving-changes)
6. [Reading data](#6-reading-data)
7. [Adding, changing and deleting rows](#7-adding-changing-and-deleting-rows)
8. [Working with many rows at once](#8-working-with-many-rows-at-once)
9. [Writing your own SQL](#9-writing-your-own-sql)
10. [Stored functions and procedures](#10-stored-functions-and-procedures)
11. [Choosing the result format](#11-choosing-the-result-format)
12. [Checking tables](#12-checking-tables)
13. [Errors](#13-errors)
14. [Using Caddix in applications (advanced)](#14-using-caddix-in-applications-advanced)
15. [How the connection pool works (advanced)](#15-how-the-connection-pool-works-advanced)
16. [Complete example](#16-complete-example)

---

## 1. What Caddix does for you

Caddix is a small Python library for PostgreSQL. It sits on top of [psycopg 3](https://www.psycopg.org/psycopg3/docs/), the standard PostgreSQL driver for Python, and takes care of the parts that are tedious or easy to get wrong:

- **Simple methods instead of SQL** for everyday tasks: `select_all`, `insert`, `update`, `delete` and more.
- **Safe by default**: changes are only saved when you call `commit()`. If something goes wrong, nothing is saved.
- **Protection against SQL injection**: table names, column names and values are always passed safely.
- **Protection against accidents**: `update()` and `delete()` refuse to change a whole table unless you say so.
- **Fast**: open connections are reused (connection pool), and bulk inserts use PostgreSQL's fastest method (`COPY`).
- **Full SQL when you need it**: for complex queries you can still write your own SQL.

Caddix is not an ORM: you work with tables and rows, not with mapped classes.

---

## 2. A few words first

If you are new to databases, these terms appear throughout the guide:

| Term | Meaning |
|---|---|
| **Table** | Stores data in rows and columns, like a spreadsheet. Example: a `users` table. |
| **Row** | One entry in a table, e.g. one user. Caddix returns rows as Python dicts by default: `{'id': 1, 'name': 'Alice'}`. |
| **Column** | One field of every row, e.g. `name` or `email`. |
| **Query** | A request to the database, written in SQL, e.g. `SELECT * FROM users`. |
| **Transaction** | A group of changes that is saved completely or not at all. |
| **Commit** | Saves the changes of the current transaction permanently. |
| **Rollback** | Throws away the changes of the current transaction. |
| **Connection** | An open line between your program and the database server. Opening one takes time, so Caddix keeps them open and reuses them. |
| **Profile** | A named set of connection settings registered with `caddix.Setup`. |

---

## 3. Installation

Caddix needs **Python 3.10 or newer** and a PostgreSQL server.

```bash
pip install caddix
# or
uv add caddix
```

The PostgreSQL driver `psycopg` (including its precompiled binary part) is installed automatically. `pip install "caddix[c]"` additionally builds psycopg's C implementation from source; this needs a C compiler and the PostgreSQL development files and is rarely necessary.

---

## 4. Connecting to a database

### Register your connection once

Before you can use the database, tell Caddix how to reach it. Do this once when your program starts:

```python
import caddix

caddix.Setup(
    databasename='shop',
    username='shop_user',
    password='secret',
    hostname='localhost',
    port=5432,
)
```

`Setup` does not connect yet. It only stores the settings under the profile name `'default'`. The first connection is opened when you start a session.

> [!TIP]
> Do not write passwords into your code. Read them from environment variables, e.g. `password=os.environ['DB_PASSWORD']`. If you leave `username`, `password` or `hostname` out, the standard PostgreSQL environment variables (`PGUSER`, `PGPASSWORD`, `PGHOST`) and the `.pgpass` file are used.

### Several databases

Give each database its own profile name and choose it when you open a session:

```python
caddix.Setup(name='default', databasename='shop', hostname='db.internal')
caddix.Setup(name='reports', databasename='warehouse', hostname='reports.internal')

with caddix.DatabaseSession('reports') as db:
    ...
```

> [!NOTE]
> A profile name can be registered only once with a given set of settings. Calling `Setup` again with the **same** name and the **same** settings does nothing, so it is harmless if your setup code runs twice. Calling it with the same name but **different** settings raises `CaddixSessionError`. Use a different name instead.

### All settings

You only need the first few for a start. The rest have sensible defaults.

| Setting | Default | What it does |
|---|---|---|
| `databasename` | *(required)* | Name of the database. |
| `username` | `None` | Database user. `None` uses `PGUSER` or your system user name. |
| `password` | `None` | Password. `None` uses `PGPASSWORD` or `.pgpass`. |
| `hostname` | `None` | Server address. `None` uses `PGHOST` or a local socket. |
| `port` | `5432` | Server port. |
| `name` | `'default'` | Profile name. |
| `connect_timeout` | `10` | Seconds to wait when connecting. |
| `application_name` | `'python'` | Name shown in PostgreSQL's activity view and logs. |
| `verbose` | `False` | Put SQL and values into error messages. Useful while developing, see [Errors](#13-errors). |
| `default_rowfactory` | `dict_row` | Format of returned rows, see [Choosing the result format](#11-choosing-the-result-format). |
| `cursor_factory` | `None` | Same as `default_rowfactory`; wins if both are given. |
| `options` | `None` | Server settings for every connection, e.g. `'-c statement_timeout=5000'`. |
| `client_encoding` | `None` | Character encoding of the connection. Leave it unset unless you have a reason. |
| `ttl` | `10` | Advanced: maximum age of a pooled connection in seconds. See [§15](#15-how-the-connection-pool-works-advanced). |
| `max_connections` | `10` | Advanced: how many **idle** connections the pool keeps. Not a limit on simultaneous connections. |
| `pre_ping` | `False` | Advanced: test a pooled connection before using it. |
| `reset_on_release` | `True` | Advanced: clean a connection before it is reused. |
| `prepare_threshold` | `5` | Advanced: set to `None` when you use PgBouncer, see [§14](#pgbouncer). |

---

## 5. Sessions and saving changes

### Open a session

All database work happens inside a **session**. Use it with `with`, so it is always closed properly:

```python
with caddix.DatabaseSession() as db:
    users = db.select_all('users')
```

`DatabaseSession()` uses the profile `'default'`. Pass a name to use another profile: `DatabaseSession('reports')`.

### Nothing is saved without commit()

> [!IMPORTANT]
> Changes are only saved when you call `db.commit()`. When the `with` block ends, everything that was not committed is thrown away (rolled back). This also happens if an error occurs. This is on purpose: a half-finished change never ends up in the database.

```python
with caddix.DatabaseSession() as db:
    db.insert('orders', customer_id=42, total=99.95)
    db.update('customers', values={'last_order': 'today'}, id=42)
    db.commit()   # both changes are saved together
```

If you forget `commit()`, your program runs without an error, but the data is not there afterwards. This is the most common beginner mistake.

You can commit several times in one session. After `commit()` or `rollback()`, the session keeps working and the next statement starts a new transaction.

### When a statement fails

If a statement fails (for example a duplicate key), PostgreSQL cancels the whole current transaction. Every further statement then fails with `InFailedSqlTransaction` until you call `db.rollback()`:

```python
with caddix.DatabaseSession() as db:
    try:
        db.insert('users', email='alice@example.com')
        db.commit()
    except caddix.CaddixError:
        db.rollback()   # required before the session can be used again
    db.select_all('users')
```

> [!TIP]
> PostgreSQL uses its default isolation level (normally `READ COMMITTED`). If you need another one, set it per profile: `options='-c default_transaction_isolation=serializable'`. Caddix deliberately has no autocommit, isolation-level or read-only switch; do not change those settings on `db.con`.

### Without `with`

If you cannot use `with`, close the session yourself:

```python
db = caddix.DatabaseSession()
try:
    db.insert('logs', message='started')
    db.commit()
finally:
    db.close()   # rolls back what is not committed and returns the connection
```

> [!WARNING]
> After `close()` the session cannot be used anymore. Every method, including `fetchone()` and friends, raises `CaddixSessionError`. Open a new session instead.

---

## 6. Reading data

### Rows

```python
with caddix.DatabaseSession() as db:
    # all rows of a table
    users = db.select_all('users')

    # only rows that match: WHERE role = 'admin' AND active = true
    admins = db.select_all('users', role='admin', active=True)

    # only some columns
    names = db.select_all('users', columns=['id', 'name'], active=True)

    # the first matching row, or None if there is none
    user = db.select_one('users', id=10)

    # at most 5 matching rows
    some = db.select_many('users', 5, active=True)
```

Each row is a dict: `user['name']`.

> [!NOTE]
> `select_one` and `select_many` do not sort. Without sorting, PostgreSQL may return any matching rows. If the order matters (e.g. "the 5 newest"), write your own SQL with `ORDER BY`, see [Writing your own SQL](#9-writing-your-own-sql).

### Single values, lists and dicts

```python
with caddix.DatabaseSession() as db:
    # one value: 'alice@example.com'
    email = db.select_scalar('users', 'email', id=42)

    # one column as list: ['python', 'sql', ...]
    tags = db.select_list('tags', 'name', category='tech')

    # two columns as dict: {1: 'alice', 2: 'bob'}
    names = db.select_dict('users', 'id', 'name')
```

### How filters work

Filters are written as `column=value` and combined with AND:

| You write | Caddix asks the database for |
|---|---|
| `db.select_all('users', role='admin')` | `WHERE role = 'admin'` |
| `db.select_all('users', role='admin', active=True)` | `WHERE role = 'admin' AND active = true` |
| `db.select_all('users', deleted_at=None)` | `WHERE deleted_at IS NULL` |

For anything else (greater than, `LIKE`, `IN`, `OR`, sorting, paging) write your own SQL, see [§9](#9-writing-your-own-sql).

### Column names that are Python keywords

Python does not allow `from=` or `class=` as argument names. Put an underscore in front; Caddix removes exactly one:

```python
db.select_all('messages', _from='support@example.com', _type='urgent')
# WHERE "from" = ... AND "type" = ...
```

If a column really starts with an underscore (e.g. `_intern`), pass it in a dict. Dicts are always used exactly as written:

```python
db.select_one('contracts', where={'_intern': 'x'})
```

`where=` works for all `select_*` methods, `exists`, `update` and `delete`. You can combine it with normal filters; naming the same column in both raises `CaddixSessionError`.

### Table names

- Use `schema.table` for tables outside the default schema: `db.select_all('billing.invoices')`.
- Names are **case-sensitive** and used exactly as written. A table created with `CREATE TABLE Users (...)` is stored by PostgreSQL as `users` (lower case), so use `'users'`.

---

## 7. Adding, changing and deleting rows

### Insert

```python
with caddix.DatabaseSession() as db:
    db.insert('users', name='Alice', email='alice@example.com')

    # get generated values back, e.g. the new id
    row = db.insert('users', returning='id', name='Bob', email='bob@example.com')
    print(row['id'])

    db.commit()
```

`returning` accepts a column name, several names (`'id, created_at'` or a list) or `'*'` for all columns.

### Update

```python
with caddix.DatabaseSession() as db:
    # values= says what to change, the other arguments say which rows
    db.update('users', values={'active': False}, role='guest')

    # get the changed rows back
    changed = db.update('users', values={'name': 'Alice B.'}, returning='id, name', id=1)

    db.commit()
```

With `check_changes=True` only rows where a value actually differs are updated (useful for triggers and "last modified" columns).

### Delete

```python
with caddix.DatabaseSession() as db:
    db.delete('users', id=99)
    db.delete('sessions', user_id=42, active=False)
    db.commit()
```

> [!CAUTION]
> `update()` and `delete()` without any filter would change or delete **every row** of the table. Caddix refuses this and raises `CaddixSessionError`. If you really mean it, say so explicitly:
> ```python
> db.delete('temp_import', allow_all=True)
> db.update('users', values={'newsletter': False}, allow_all=True)
> ```

### Special data types

| Python value | PostgreSQL column | How to pass it |
|---|---|---|
| `int`, `float`, `Decimal`, `str`, `bool` | numbers, text, boolean | directly |
| `datetime`, `date`, `time` | timestamps and dates | directly (prefer timezone-aware datetimes) |
| `list` | arrays, e.g. `text[]` | directly: `tags=['a', 'b']` |
| `uuid.UUID`, `bytes` | `uuid`, `bytea` | directly |
| `dict` | `json` / `jsonb` | wrap it: `data=Jsonb({'a': 1})` |

> [!WARNING]
> A plain Python `dict` cannot be stored directly and raises an error. Wrap it with psycopg's `Jsonb`:
> ```python
> from psycopg.types.json import Jsonb
> db.insert('events', payload=Jsonb({'type': 'login', 'user': 42}))
> ```

---

## 8. Working with many rows at once

For hundreds or millions of rows, use the batch methods. Each takes a list of dicts, one dict per row.

### Insert many rows

```python
rows = [
    {'device': 1, 'temperature': 21.4},
    {'device': 2, 'temperature': 22.1},
    # ... many more
]

with caddix.DatabaseSession() as db:
    count = db.insert_batch('readings', rows)   # number of inserted rows
    db.commit()
```

This uses PostgreSQL's `COPY`, the fastest way to load data. If you need values back (e.g. new ids), pass `returning='id'`; this is slower because each row becomes its own `INSERT`.

> [!IMPORTANT]
> The **first row decides which columns are written**. Later rows may leave a column out (it becomes `NULL`), but a column that the first row does not have raises `CaddixSessionError`, so no value is lost silently. Put every column into the first row, with `None` where needed.

### Update many rows

```python
updates = [
    {'id': 1, 'status': 'done'},
    {'id': 2, 'status': 'failed'},
]

with caddix.DatabaseSession() as db:
    db.update_batch('jobs', updates, update_columns=['status'], where_columns=['id'])
    db.commit()
```

`where_columns` identify the row, `update_columns` are changed. `update_columns='*'` means "all columns of the first row except the `where_columns`".

> [!NOTE]
> Rows are matched with `=`. A row whose key column is `NULL` is never matched.

### Insert or update (upsert)

Inserts new rows and updates rows that already exist (by primary key or unique column):

```python
products = [
    {'sku': 'A-1', 'title': 'Keyboard', 'price': 129.99},
    {'sku': 'B-2', 'title': 'Mouse', 'price': 39.99},
]

with caddix.DatabaseSession() as db:
    db.upsert_batch('products', products, conflict_columns=['sku'], update_columns=['price'])
    db.commit()
```

- `update_columns='*'` (default) updates all columns except the `conflict_columns`.
- `update_columns=None` only inserts new rows and leaves existing ones unchanged.

---

## 9. Writing your own SQL

For joins, sorting, comparisons and anything else, write SQL yourself. **Never put values into the SQL text yourself.** Use placeholders and pass the values separately; Caddix and psycopg insert them safely.

```python
with caddix.DatabaseSession() as db:
    top = db.execute_fetchall(
        """
        SELECT id, name, score
        FROM users
        WHERE score > %(min_score)s AND email LIKE %(pattern)s
        ORDER BY score DESC
        LIMIT %(limit)s
        """,
        min_score=100, pattern='%@example.com', limit=10,
    )
```

> [!CAUTION]
> Never build SQL with f-strings or `+`, e.g. `f"SELECT * FROM users WHERE name = '{name}'"`. This allows SQL injection, the most common way databases get attacked. Always use `%(name)s` or `%s` placeholders.

Placeholders come in two styles:

```python
db.execute("SELECT * FROM users WHERE id = %(id)s", id=42)      # named
db.execute("SELECT * FROM users WHERE id = %s AND role = %s", 42, 'admin')   # positional
```

### Run and fetch in one step

| Method | Returns |
|---|---|
| `execute_fetchall(sql, ...)` | all rows (list) |
| `execute_fetchone(sql, ...)` | first row or `None` |
| `execute_fetchmany(sql, size, ...)` | up to `size` rows |
| `execute_fetchscalar(sql, ...)` | first value of the first row, e.g. a count |
| `execute_fetchlist(sql, ...)` | first column of all rows as list |
| `execute_fetchdict(sql, ...)` | two columns as dict |

```python
count = db.execute_fetchscalar("SELECT count(*) FROM users")
prices = db.execute_fetchdict("SELECT sku, price FROM products")
```

### Run first, fetch later

`execute()` only runs the statement. Fetch the result afterwards with `fetchone()`, `fetchall()`, `fetchmany(n)`, `fetchscalar()`, `fetchlist()` or `fetchdict()`:

```python
db.execute("SELECT id, name FROM users WHERE role = %(role)s", role='admin')
first = db.fetchone()
rest = db.fetchall()
```

### The same statement for many values

```python
db.executemany(
    "INSERT INTO audit_log (action, user_id) VALUES (%(action)s, %(uid)s)",
    [{'action': 'login', 'uid': 1}, {'action': 'logout', 'uid': 2}],
)

# with RETURNING: collect the results of all executions
db.executemany("INSERT INTO tags (name) VALUES (%(name)s) RETURNING id",
               [{'name': 'a'}, {'name': 'b'}], returning=True)
ids = db.fetchall_results()
```

---

## 10. Stored functions and procedures

PostgreSQL can store functions and procedures on the server. Caddix calls them without you writing the SQL.

| Method | Runs | Returns |
|---|---|---|
| `func_scalar(name, ...)` | `SELECT name(...)` | one value |
| `func_one(name, ...)` | `SELECT * FROM name(...)` | first row or `None` |
| `func_all(name, ...)` | `SELECT * FROM name(...)` | all rows |
| `func_many(name, size, ...)` | `SELECT * FROM name(...)` | up to `size` rows |
| `func_list(name, ...)` | `SELECT * FROM name(...)` | first column as list |
| `func_dict(name, ...)` | `SELECT * FROM name(...)` | two columns as dict |
| `call_proc(name, ...)` | `CALL name(...)` | output values as a row, or `None` |

```python
with caddix.DatabaseSession() as db:
    total = db.func_scalar('order_total', 101)                 # positional argument
    total = db.func_scalar('order_total', order_id=101)        # named: order_total(order_id => 101)
    users = db.func_all('reporting.active_users', min_rank=3)  # schema-qualified name

    db.call_proc('archive_old_orders', days=90)
    db.commit()
```

`call_func` and `call_function` are other names for `func_all`; `call_procedure` is another name for `call_proc`.

---

## 11. Choosing the result format

Rows are dicts by default. You can choose another format for one session or for a whole profile:

```python
import caddix
from dataclasses import dataclass

# tuples: (1, 'alice')
with caddix.DatabaseSession(cursor_factory=caddix.tuple_row) as db:
    row = db.select_one('users', id=1)

# named tuples: row.id, row.name
with caddix.DatabaseSession(cursor_factory=caddix.namedtuple_row) as db:
    row = db.select_one('users', id=1)

# your own class or dataclass
@dataclass
class User:
    id: int
    name: str
    email: str

with caddix.DatabaseSession(cursor_factory=caddix.class_row(User)) as db:
    user = db.select_one('users', columns='id, name, email', id=1)
    print(user.name)

# for every session of a profile
caddix.Setup(databasename='shop', default_rowfactory=caddix.namedtuple_row)
```

> [!NOTE]
> With `class_row`, the selected columns must match the fields of your class. Select exactly the columns you need.

---

## 12. Checking tables

### Does a matching row exist?

```python
with caddix.DatabaseSession() as db:
    if db.exists('users', email='alice@example.com'):
        print('Email already registered')
```

`exists()` is fast even on huge tables: the database stops at the first match.

### What columns does a table have?

```python
with caddix.DatabaseSession() as db:
    columns = db.tabledesc('users', asdict=True)
    print(columns['email']['type'])        # 'character varying(255)'
    print(columns['id']['primarykey'])     # True
```

Each column has `type`, `length`, `notnull`, `primarykey`, `uniquekey`, `foreignkey` and `default`. Without `asdict=True` you get a list with a `name` per entry. Tables, views, materialized views and foreign tables are supported.

> [!IMPORTANT]
> If the table does not exist, both methods raise `CaddixError` (it does not silently return `False` or an empty result). Check the spelling: table names are case-sensitive. Like every failed statement, this cancels the current transaction until `db.rollback()`.

---

## 13. Errors

Caddix raises two kinds of errors:

| Error | When | Example |
|---|---|---|
| `caddix.CaddixError` | The database or the connection reports a problem. | Syntax error, duplicate key, table missing, server unreachable, wrong password. |
| `caddix.CaddixSessionError` | Caddix itself is used incorrectly. | `delete()` without filter, session already closed, unknown profile name. |

The original psycopg error is available as `e.orig`, its SQLSTATE code as `e.orig.sqlstate`:

```python
import psycopg

try:
    with caddix.DatabaseSession() as db:
        db.insert('users', email='alice@example.com')
        db.commit()
except caddix.CaddixError as e:
    if isinstance(e.orig, psycopg.errors.UniqueViolation):
        print('This email is already taken.')
    else:
        raise
```

### See the failing SQL while developing

By default, error messages contain only the database's message, so passwords and personal data do not end up in logs. While developing, `verbose=True` adds the SQL statement and its values:

```python
caddix.Setup(databasename='shop', verbose=True)
```

> [!WARNING]
> Do not use `verbose=True` in production. Error messages then contain the values of your queries, which may be personal data or secrets. Connection settings and passwords are never included.

### Log every statement

Caddix logs each statement at DEBUG level on the `caddix` logger. Values are only logged when `verbose=True`:

```python
import logging
logging.basicConfig()
logging.getLogger('caddix').setLevel(logging.DEBUG)
```

### Retrying after conflicts (advanced)

When transactions run at the same time, PostgreSQL may cancel one of them. Roll back and repeat the whole transaction:

| SQLSTATE | psycopg class (`e.orig`) | Cause |
|---|---|---|
| `40P01` | `DeadlockDetected` | Two transactions block each other. |
| `40001` | `SerializationFailure` | Conflict under `REPEATABLE READ` / `SERIALIZABLE`. |
| `55P03` | `LockNotAvailable` | `lock_timeout` exceeded. |
| `57014` | `QueryCanceled` | `statement_timeout` exceeded. |

```python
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

### Windows notes

- `hostname='localhost'` can double the connect timeout when the server is unreachable, because both `::1` and `127.0.0.1` are tried. Use `'127.0.0.1'` for a local server.
- If non-ASCII text looks garbled in a redirected console, run Python with `PYTHONUTF8=1` or `python -X utf8`. The data itself is correct.
- Garbled connection error messages (`�`) can be fixed with `client_encoding`, e.g. `'WIN1252'`, but only if you know the server's message encoding.

---

## 14. Using Caddix in applications (advanced)

### Where to call Setup

Call `Setup` once, in one place, e.g. a `db.py` module that the rest of your application imports. It is fine if this code runs more than once with the same settings, which happens with:

- `python main.py` where `main.py` calls `uvicorn.run("main:app")` (the file is loaded twice),
- startup hooks that run per app instance, e.g. in tests,
- notebook cells that are run again.

### Web frameworks

Caddix is synchronous (blocking). In async frameworks, run database code in a worker thread so the event loop is not blocked:

```python
# app.py (Litestar)
from litestar import Litestar, get
import caddix
import db  # registers the profile

@get("/users", sync_to_thread=True)   # runs in a worker thread
def list_users() -> list[dict]:
    with caddix.DatabaseSession() as session:
        return session.select_all('users')

app = Litestar([list_users], on_shutdown=[lambda: caddix.PGPool.close_all()])
```

> [!NOTE]
> Wrap `close_all` in a `lambda` for Litestar: Litestar passes the app object to hook functions that accept an argument, and `close_all` would take it as a profile name. `close_all()` also runs automatically when Python exits, so the hook is optional.

### Threads

- Every thread may open its own sessions at the same time; the pool is thread-safe.
- One session may be used by several threads **one after another** (e.g. with `asyncio.to_thread`).

> [!WARNING]
> Never use one session from several threads **at the same time**. They share one cursor, so results and errors would get mixed up. Open one session per thread or task.

### Several processes

Each process has its own connection pool. This works automatically for worker processes of uvicorn, gunicorn (also with `--preload`), Celery and `multiprocessing`, whether they are started fresh or forked from a parent process.

> [!IMPORTANT]
> A session opened **before** a process is forked belongs to the parent process. Using it in the child raises `CaddixSessionError`. Open a new session in the child. Registered profiles are inherited and can be used directly.

### PgBouncer

PgBouncer is a connection pooler that often sits between applications and PostgreSQL. In **transaction mode**, consecutive transactions of one session can run on different server connections. If your PgBouncer does not support prepared statements (versions before 1.21, or `max_prepared_statements = 0`), errors like `prepared statement "_pg3_0" does not exist` appear. Turn prepared statements off for that profile:

```python
caddix.Setup(databasename='shop', hostname='pgbouncer.internal', port=6432, prepare_threshold=None)
```

### Session settings (`SET`)

Settings changed with `SET` (e.g. `SET search_path`, `SET statement_timeout`), temporary tables, advisory locks and `LISTEN` end with the session that created them, because the pool cleans each connection before it is reused (`reset_on_release=True`). To make a setting apply to every session of a profile, use `options`:

```python
caddix.Setup(databasename='shop', options='-c statement_timeout=30000 -c lock_timeout=2000')
```

For a single transaction, `SET LOCAL ...` is the cleanest choice.

---

## 15. How the connection pool works (advanced)

Opening a database connection takes time. Caddix therefore keeps connections open in a **pool** and reuses them:

1. A session takes an idle connection from the pool, or opens a new one if none is available. It never waits.
2. When the session ends, it rolls back what was not committed, cleans the connection (see `reset_on_release`) and puts it back.
3. The next session reuses it.

There is one pool per profile and per process.

| Setting | Meaning |
|---|---|
| `max_connections` | How many **idle** connections are kept. Extra connections are closed when returned. |
| `ttl` | Maximum age of a connection in seconds, counted from when it was opened. Older connections are replaced the next time they are taken from the pool. It is not an idle timeout. |
| `pre_ping` | Test each pooled connection with `SELECT 1` before use. Costs one round trip per session. |
| `reset_on_release` | Clean each connection before reuse: settings, role, temporary tables, advisory locks, `LISTEN` and open cursors are reset. Costs one round trip per session; `False` skips it. |

> [!WARNING]
> `max_connections` does **not** limit how many connections are open at the same time. With 200 parallel sessions, Caddix opens 200 connections. If that exceeds the server's limit, new sessions fail with `CaddixError` ("too many clients"). Limit parallelism in your application (e.g. the size of a thread pool) or put PgBouncer in front of the database.

**Connections closed by the server.** After a server restart or a network timeout, an idle pooled connection may be dead without anybody noticing. Without `pre_ping`, the first query of the next session using it fails with `CaddixError`; the dead connection is then discarded and later sessions work again. With `pre_ping=True` it is detected and replaced before use.

**Closing the pool.** `caddix.PGPool.close_all()` closes all idle connections (`close_all('name')` only those of one profile) and returns how many were closed. Connections in use are not affected. It runs automatically when Python exits.

**A raw connection.** If you need a plain psycopg connection outside the pool:

```python
with caddix.PGPool('default') as pool:
    con = pool.single_connect()   # not pooled: you must close it
try:
    print(con.execute("SELECT version()").fetchone())
finally:
    con.close()
```

---

## 16. Complete example

```python
import os
from dataclasses import dataclass

import psycopg
import caddix

caddix.Setup(
    databasename='shop',
    username='shop_user',
    password=os.environ['DB_PASSWORD'],
    hostname='localhost',
    application_name='user_service',
)


@dataclass
class User:
    id: int
    name: str
    email: str


def register_user(name: str, email: str) -> int:
    with caddix.DatabaseSession() as db:
        try:
            row = db.insert('users', returning='id', name=name, email=email)
            db.commit()
            return row['id']
        except caddix.CaddixError as e:
            if isinstance(e.orig, psycopg.errors.UniqueViolation):
                raise ValueError(f'{email} is already registered') from None
            raise


def active_users() -> list[User]:
    with caddix.DatabaseSession(cursor_factory=caddix.class_row(User)) as db:
        return db.select_all('users', columns='id, name, email', active=True)


def import_users(rows: list[dict]) -> int:
    with caddix.DatabaseSession() as db:
        count = db.insert_batch('users', rows)
        db.commit()
        return count


if __name__ == '__main__':
    new_id = register_user('Alice', 'alice@example.com')
    for user in active_users():
        print(user.id, user.name)
```

> [!TIP]
> Checking `exists()` first and inserting afterwards can still fail when two requests run at the same time. Letting the database refuse the duplicate (a unique constraint) and handling `UniqueViolation`, as above, is the reliable way.

---

## Further reading

- [API Reference](API_REFERENCE.md): every method with parameters, return values and errors.
- [Architecture](ARCHITECTURE.md): how Caddix works internally.
- [Developer Guide](DEVELOPER_GUIDE.md): contributing, tests, conventions.
- [AI Context](AI_CONTEXT.md): compact project facts for AI assistants.
- [Changelog](../CHANGELOG.md): what changed in each version.
