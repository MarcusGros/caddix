# Caddix API Reference

Exact reference for every public class and method of Caddix 1.2.1. For explanations and examples, see the [User Guide](USER_GUIDE.md).

Every method entry uses the same layout: signature, short description, parameters, return value, errors, example.

---

## Contents

- [Package exports](#package-exports)
- [Common rules](#common-rules)
- [Setup](#setup)
- [DatabaseSession](#databasesession)
  - [Lifecycle and transactions](#lifecycle-and-transactions)
  - [Raw SQL](#raw-sql)
  - [Fetch methods](#fetch-methods)
  - [Execute and fetch](#execute-and-fetch)
  - [SELECT helpers](#select-helpers)
  - [Insert, update, delete](#insert-update-delete)
  - [Batch methods](#batch-methods)
  - [Functions and procedures](#functions-and-procedures)
  - [Introspection](#introspection)
- [PGPool](#pgpool)
- [Row factories](#row-factories)
- [Exceptions](#exceptions)
- [Logging](#logging)

---

## Package exports

```python
import caddix

caddix.Setup              # register connection profiles (class Configs in caddix.config)
caddix.DatabaseSession    # session: queries and transactions
caddix.PGPool             # connection pool
caddix.CaddixError        # database or connection error
caddix.CaddixSessionError # usage error
caddix.dict_row, caddix.tuple_row, caddix.namedtuple_row, caddix.scalar_row, caddix.class_row
caddix.__version__        # '1.2.1'
```

---

## Common rules

These rules apply to all methods below.

**Filters.** Keyword arguments that are not named parameters are equality filters, combined with `AND`. `None` means `IS NULL`.

**`where=` dict.** Methods with a `where` parameter accept filters as a dict as well. Dict keys are used verbatim. A column given both in `where` and as keyword raises `CaddixSessionError`.

**Underscore stripping.** Exactly one leading underscore is removed from **keyword argument** names (`_from` → `from`, `_class` → `class`); names starting with `__` are unchanged. It is never applied to dicts (`values=`, `where=`, batch rows), so dicts can address real columns like `_intern`.

**Names.** Table, column and function names are quoted identifiers: case-sensitive, used exactly as written. `'schema.table'` is split at the dot. Unqualified names are resolved through the `search_path`.

**Column lists.** `columns`, `returning`, `update_columns`, `where_columns` and `conflict_columns` accept a list, a tuple or a comma-separated string. A `set` raises `CaddixSessionError` (undefined order). `returning='*'` returns all columns.

**No commit.** No method commits. Call `commit()` to save changes.

**Errors.** Database and connection errors raise `CaddixError` (original psycopg error in `.orig`). Usage errors raise `CaddixSessionError`. Any method called after `close()`, or in a process other than the one that opened the session, raises `CaddixSessionError`.

**Failed statements.** After a `CaddixError` from the database, the transaction is aborted: further statements raise `CaddixError` (`InFailedSqlTransaction`) until `rollback()`.

---

## Setup

```python
caddix.Setup(
    databasename: str | None = None,
    username: str | None = None,
    password: str | None = None,
    hostname: str | None = None,
    port: int = 5432,
    name: str = 'default',
    connect_timeout: int = 10,
    verbose: bool = False,
    application_name: str = 'python',
    ttl: int = 10,
    max_connections: int = 10,
    default_rowfactory = dict_row,
    cursor_factory = None,
    client_encoding: str | None = None,
    options: str | None = None,
    pre_ping: bool = False,
    reset_on_release: bool = True,
    prepare_threshold: int | None = 5,
)
```

Registers a connection profile under `name`. Opens no connection.

| Parameter | Description |
|---|---|
| `databasename` | Database name. Required to register a profile. |
| `username`, `password`, `hostname` | Connection credentials and server. `None` uses libpq defaults (`PGUSER`, `PGPASSWORD`, `.pgpass`, `PGHOST`, local socket). |
| `port` | Server port. |
| `name` | Profile name used by `DatabaseSession(name)`. |
| `connect_timeout` | Seconds to wait when connecting. |
| `verbose` | Include SQL and parameters in `CaddixError` messages and parameters in DEBUG logs. Connection settings are never included. |
| `application_name` | Shown in `pg_stat_activity`. |
| `ttl` | Maximum age in seconds of a pooled connection, counted from opening. Checked when a connection is taken from the pool. Not an idle timeout. |
| `max_connections` | Maximum number of **idle** connections kept in the pool. Not a limit on simultaneous connections. |
| `default_rowfactory` | Row factory for sessions of this profile. |
| `cursor_factory` | Overrides `default_rowfactory` if given. |
| `client_encoding` | libpq client encoding; also used by psycopg to decode connection errors. |
| `options` | libpq `options`, server settings for every connection, e.g. `'-c statement_timeout=5000 -c default_transaction_isolation=serializable'`. |
| `pre_ping` | Run `SELECT 1` on a pooled connection before handing it out; replace it if it fails. |
| `reset_on_release` | Reset a connection when it returns to the pool (clears `SET`, role, temp tables, session advisory locks, `LISTEN`, open cursors; this is `DISCARD ALL` without `DEALLOCATE ALL`, so psycopg's prepared statements stay valid). |
| `prepare_threshold` | Passed to `psycopg.connect`. `None` disables server-side prepared statements (PgBouncer in transaction mode without prepared statement support). |

**Registration rules**

- A name keeps the settings of its first registration and owns one pool per process.
- Same name, identical settings: no-op. Row factories count as identical when name, code and the classes/functions they reference match (module names are ignored), so `class_row(User)` twice is identical.
- Same name, different settings: `CaddixSessionError` listing the differing parameter names (never their values).
- `Setup()` without arguments registers nothing and returns a read-only accessor: `setup['name']`, `'name' in setup`, `len(setup)`, `setup.get('name')`.
- Settings without `databasename`: `CaddixSessionError`.
- `Setup()['name'] = ...`: `CaddixSessionError`.
- `Setup.configs`: read-only mapping of all profiles; each profile is read-only too.

---

## DatabaseSession

```python
caddix.DatabaseSession(configname: str = 'default', cursor_factory = None)
```

Takes a connection from the profile's pool and opens a cursor.

| Parameter | Description |
|---|---|
| `configname` | Registered profile name. |
| `cursor_factory` | Row factory for this session; overrides the profile's. |

**Raises:** `CaddixSessionError` for an unknown profile; `CaddixError` if a new connection cannot be opened.

**Attributes:** `con` (psycopg connection), `cur` (psycopg cursor), `configname`, `cnf` (profile), `last_query` (last SQL text).

**Context manager:** `with DatabaseSession() as db:` calls `close()` on exit, also after an exception.

### Lifecycle and transactions

#### `commit()`

Commits the current transaction. The session stays usable; the next statement starts a new transaction.

**Raises:** psycopg errors are not wrapped here; `CaddixSessionError` after `close()`.

#### `rollback()`

Rolls back the current transaction, also after a failed statement. The session stays usable.

**Raises:** `CaddixSessionError` after `close()`.

#### `close()`

Rolls back anything uncommitted and returns the connection to the pool. Calling it again does nothing. In a process forked from the one that opened the session, nothing is rolled back; only the inherited handle is dropped.

### Raw SQL

#### `execute(query, *args, **kwargs) -> None`

Runs one statement. Nothing is fetched or committed.

| Parameter | Description |
|---|---|
| `query` | SQL string or `psycopg.sql.Composable` with `%s` or `%(name)s` placeholders. |
| `*args` | Positional values. A single tuple, list or dict is passed to psycopg as is; several values form a tuple. |
| `**kwargs` | Named values, used only when no `*args` are given. Underscore stripping applies. |

**Raises:** `CaddixError`.

```python
db.execute("SELECT * FROM users WHERE id = %s", 42)
db.execute("SELECT * FROM users WHERE role = %(role)s", role='admin')
db.execute("SELECT * FROM users WHERE id = %(id)s", {'id': 42})
```

#### `executemany(query, values, returning=False) -> None`

Runs one statement once per parameter set.

| Parameter | Description |
|---|---|
| `query` | SQL with placeholders. |
| `values` | List of parameter dicts (or tuples). |
| `returning` | Keep the result of every execution; read them with `fetchall_results()`. |

**Raises:** `CaddixError`.

### Fetch methods

Read the result of the last statement. All raise `CaddixSessionError` after `close()`. If the last statement returned no result set, they return the empty value shown.

| Method | Returns | Empty value |
|---|---|---|
| `fetchone()` | next row | `None` |
| `fetchall()` | all remaining rows (list) | `[]` |
| `fetchmany(size)` | up to `size` rows (list) | `[]` |
| `fetchscalar()` | first column of the next row (SQL `NULL` → `None`) | `None` |
| `fetchlist()` | first column of all remaining rows (list) | `[]` |
| `fetchdict()` | remaining two-column rows as dict; later duplicate keys win | `{}` |
| `fetchall_results()` | rows of all result sets, e.g. after `executemany(..., returning=True)` | `[]` |

`fetchscalar`, `fetchlist` and `fetchdict` temporarily switch the row factory and restore it afterwards.

### Execute and fetch

Run a statement and fetch in one call. Parameters as in `execute()`.

| Method | Returns |
|---|---|
| `execute_fetchone(query, *args, **kwargs)` | first row or `None` |
| `execute_fetchall(query, *args, **kwargs)` | all rows |
| `execute_fetchmany(query, size, *args, **kwargs)` | up to `size` rows |
| `execute_fetchscalar(query, *args, **kwargs)` | first value of the first row |
| `execute_fetchlist(query, *args, **kwargs)` | first column of all rows |
| `execute_fetchdict(query, *args, **kwargs)` | two columns as dict |

**Raises:** `CaddixError`.

```python
count = db.execute_fetchscalar("SELECT count(*) FROM users WHERE active = %(a)s", a=True)
```

### SELECT helpers

Build `SELECT <columns> FROM <table> WHERE <filters>` safely. Filters follow the [common rules](#common-rules). None of them adds an `ORDER BY`.

#### `select_all(tablename, columns=('*',), where=None, **filters) -> list`

All matching rows.

#### `select_one(tablename, columns=('*',), where=None, **filters) -> row | None`

One matching row (`LIMIT 1`), or `None`.

#### `select_many(tablename, size, columns=('*',), where=None, **filters) -> list`

Up to `size` matching rows (`LIMIT size`).

**Raises:** `CaddixSessionError` if `size` is `None` or not positive.

#### `select_scalar(tablename, column, where=None, **filters) -> value | None`

Value of `column` in one matching row (`LIMIT 1`), or `None`.

#### `select_list(tablename, column, where=None, **filters) -> list`

Values of `column` in all matching rows.

#### `select_dict(tablename, column_key, column_value, where=None, **filters) -> dict`

`{column_key: column_value}` for all matching rows; later duplicate keys win.

**All SELECT helpers raise:** `CaddixError` (e.g. missing table or column), `CaddixSessionError` (invalid column list, duplicate filter column).

```python
db.select_all('users', columns=['id', 'name'], active=True)
db.select_one('users', id=1)
db.select_many('users', 5, role='admin')
db.select_scalar('users', 'email', id=1)
db.select_list('users', 'email', active=True)
db.select_dict('users', 'id', 'email')
db.select_one('contracts', where={'_intern': 'x'})
```

### Insert, update, delete

#### `insert(tablename, returning=None, values=None, **columns) -> row | None`

Inserts one row.

| Parameter | Description |
|---|---|
| `returning` | Columns to return (`'id'`, `'id, created_at'`, list, `'*'`). |
| `values` | Column values as dict (verbatim); combined with `**columns`. |
| `**columns` | Column values as keywords (underscore stripping applies). |

**Returns:** the returned row if `returning` is set, otherwise `None`.

**Raises:** `CaddixError`, `CaddixSessionError` (column given twice).

#### `update(tablename, values=None, returning=None, check_changes=False, allow_all=False, where=None, **filters) -> list | None | 0`

Updates matching rows.

| Parameter | Description |
|---|---|
| `values` | Dict of columns and new values (verbatim). |
| `returning` | Columns to return from the updated rows. |
| `check_changes` | Update only rows where at least one value differs (`IS DISTINCT FROM`). |
| `allow_all` | Must be `True` to update without any filter. |
| `where`, `**filters` | Row filters. |

**Returns:** list of returned rows if `returning` is set, otherwise `None`. If `values` is empty, no statement runs and `[]` (with `returning`) or `0` is returned.

**Raises:** `CaddixSessionError` without filters and without `allow_all=True` (checked after the empty-`values` shortcut); `CaddixError`.

#### `delete(tablename, returning=None, allow_all=False, where=None, **filters) -> list | None`

Deletes matching rows.

**Returns:** list of returned rows if `returning` is set, otherwise `None`.

**Raises:** `CaddixSessionError` without filters and without `allow_all=True`; `CaddixError`.

```python
row = db.insert('users', returning='id', name='Alice')
db.update('users', values={'active': False}, role='guest')
db.update('users', values={'newsletter': False}, allow_all=True)
db.delete('users', id=42)
```

### Batch methods

All take `values`: a list of dicts, one per row, used verbatim. **The columns come from the first row.** Later rows may omit keys (they become `NULL`); a key the first row lacks raises `CaddixSessionError`. Empty `values` returns `0` without running anything.

#### `insert_batch(tablename, values, returning=None) -> int | list`

Without `returning`: one `COPY ... FROM STDIN`, returns the number of rows. With `returning`: one `INSERT ... RETURNING` per row, returns the returned rows in input order.

#### `update_batch(tablename, values, update_columns, where_columns, returning=None, check_changes=False) -> int | list`

One `UPDATE` per row (`executemany`).

| Parameter | Description |
|---|---|
| `update_columns` | Columns to set; `'*'` = all columns of the first row except `where_columns`. |
| `where_columns` | Columns identifying the row, compared with `=` (a `NULL` key never matches). |
| `check_changes` | Skip rows where no value differs. |

**Returns:** number of updated rows, or the returned rows with `returning`.

**Raises:** `CaddixSessionError` if a named column is missing from the first row; `CaddixError`.

#### `upsert_batch(tablename, values, conflict_columns=None, update_columns='*', returning=None, conflict_target=None, check_changes=False) -> int | list`

`INSERT ... ON CONFLICT (conflict_columns) DO UPDATE` per row.

| Parameter | Description |
|---|---|
| `conflict_columns` | Unique or primary key columns. Required. `conflict_target` is an alias. |
| `update_columns` | Columns updated on conflict; `'*'` = all except `conflict_columns`; `None`, `''` or `[]` = `DO NOTHING`. |
| `check_changes` | Update only if a value differs from the existing row. |

**Returns:** number of inserted or updated rows, or the returned rows with `returning` (skipped rows return nothing).

**Raises:** `CaddixSessionError` without `conflict_columns`; `CaddixError`.

```python
db.insert_batch('readings', rows)
db.update_batch('jobs', rows, update_columns=['status'], where_columns=['id'])
db.upsert_batch('products', rows, conflict_columns=['sku'], update_columns=['price'])
```

### Functions and procedures

Positional arguments become positional SQL arguments; keyword arguments become named arguments (`name => value`, underscore stripping applies). The name may be schema-qualified.

| Method | SQL | Returns |
|---|---|---|
| `func_scalar(funcname, *args, **kwargs)` | `SELECT fn(...)` | one value |
| `func_one(funcname, *args, **kwargs)` | `SELECT * FROM fn(...)` | first row or `None` |
| `func_all(funcname, *args, **kwargs)` | `SELECT * FROM fn(...)` | all rows |
| `func_many(funcname, size, *args, **kwargs)` | `SELECT * FROM fn(...)` | up to `size` rows |
| `func_list(funcname, *args, **kwargs)` | `SELECT * FROM fn(...)` | first column of all rows |
| `func_dict(funcname, *args, **kwargs)` | `SELECT * FROM fn(...)` | two columns as dict |
| `call_proc(procname, *args, **kwargs)` | `CALL proc(...)` | row of `OUT`/`INOUT` values, or `None` |

Aliases: `call_func` and `call_function` = `func_all`; `call_procedure` = `call_proc`.

**Raises:** `CaddixError`.

```python
db.func_scalar('order_total', 101)
db.func_all('reporting.active_users', min_rank=3)
db.call_proc('stats', 10, 20, None, None)   # {'sum': 30, 'prod': 200}
```

### Introspection

#### `exists(tablename, where=None, **filters) -> bool`

Whether at least one matching row exists. Runs `SELECT EXISTS (...)`; the server stops at the first match.

**Raises:** `CaddixError` if the table does not exist (`orig`: `psycopg.errors.UndefinedTable`), like any failed statement this aborts the transaction.

#### `tabledesc(tablename, asdict=False) -> list | dict`

Column metadata of a table, partitioned table, view, materialized view or foreign table, one entry per column in column order (dropped columns excluded). The name is resolved like in a query.

Each entry has: `name`, `type` (e.g. `'character varying(255)'`), `length` (fixed byte length or `None`), `notnull`, `primarykey`, `uniquekey`, `foreignkey` (bools) and `default` (expression text or `None`). With `asdict=True`: `{name: {other fields}}`.

**Raises:** `CaddixError` if the table does not exist (`orig`: `psycopg.errors.UndefinedTable`).

```python
db.exists('users', email='alice@example.com')
db.tabledesc('users', asdict=True)['id']['primarykey']   # True
```

---

## PGPool

Connection pool. Normally used only through `DatabaseSession`.

```python
caddix.PGPool(configname: str = 'default')
```

Takes an idle connection of the profile, or opens a new one; never waits. Idle candidates are closed and skipped if they are closed or broken, older than `ttl`, cannot be rolled back to idle, or fail `SELECT 1` (with `pre_ping=True`).

**Raises:** `CaddixSessionError` for an unknown profile; `CaddixError` if connecting fails.

| Member | Description |
|---|---|
| `con`, `expire` | The connection and its expiry timestamp (`time.time()` based). |
| `release(con, expire)` | Return a connection: resets it if `reset_on_release`, closes it if the pool already holds `max_connections` idle connections or the reset fails. A connection acquired in another process is not pooled; only this process's handle is dropped. Closed or broken connections are ignored. |
| `single_connect()` | New unpooled psycopg connection; the caller must close it. Raises `CaddixError` on failure. |
| `PGPool.close_all(configname=None) -> int` | Classmethod. Close idle connections of one profile or of all profiles; returns the number closed. Connections in use are not affected. Unknown name: `CaddixSessionError`. Runs automatically at interpreter exit. |
| `PGPool.queues` | Class-level dict: profile name → `queue.Queue` of `(connection, expire)`. Per process: a forked child starts with empty queues. |
| context manager | `with PGPool() as pool:` releases `pool.con` on exit. |

---

## Row factories

Re-exported from `psycopg.rows`. Pass one as `cursor_factory` (session) or `default_rowfactory` (profile).

| Factory | Row type |
|---|---|
| `dict_row` (default) | `{'id': 1, 'name': 'Alice'}` |
| `tuple_row` | `(1, 'Alice')` |
| `namedtuple_row` | `Row(id=1, name='Alice')` |
| `class_row(cls)` | instance of `cls`, columns passed as keyword arguments |
| `scalar_row` | first column only |

---

## Exceptions

Defined in `caddix.errors`, exported by `caddix`.

### `CaddixError(orig, stm, params, verbose=False)`

A database, driver or connection error.

| Attribute | Description |
|---|---|
| `orig` | Original psycopg exception, e.g. `psycopg.errors.UniqueViolation`, `psycopg.OperationalError`. |
| `orig.sqlstate` | SQLSTATE code, e.g. `'23505'` (not set for client-side errors). |

Message without `verbose`: `"<ErrorClass>: <primary server message>"`. With `verbose=True` (profile setting): statement, parameters and the original error. Connection errors never contain the connection string.

### `CaddixSessionError`

Caddix used incorrectly: unknown profile, conflicting `Setup`, `update()`/`delete()` without filter and without `allow_all`, invalid size or column list, batch row with an unknown key, session used after `close()` or in another process.

---

## Logging

Statements from `execute()`, `executemany()` and the `COPY` of `insert_batch()` are logged at DEBUG level on the logger `caddix`. Parameters are logged only with `verbose=True`.

```python
import logging
logging.getLogger('caddix').setLevel(logging.DEBUG)
```
