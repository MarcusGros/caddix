# Caddix - Developer Guide & Internals

This document is intended for **developers and maintainers** who want to contribute to the **Caddix** codebase, implement new features, or understand its internal architecture and execution flows.

---

## 1. Architectural Overview & Design Principles

Caddix is designed as a lightweight, high-performance abstraction layer built on top of `psycopg 3`. Its primary goal is to provide developers with maximum speed, safety, and productivity without compromising the full power and flexibility of PostgreSQL.

### Core Principles:
1. **No Heavy ORM Overhead**: Caddix deliberately avoids complex ORM layers, session-state tracking, and identity maps. It remains lightweight and close to raw SQL.
2. **Rollback-by-Default**: Every operation inside a `DatabaseSession` context block is rolled back upon exit (`con.rollback()`), unless explicitly committed via `db.commit()`.
3. **Thread Safety**: Connection pools are built on Python's standard `queue.Queue`, providing safe concurrent access across threads.
4. **Strict SQL Injection Prevention**: Dynamic queries are constructed strictly using `psycopg.sql.Identifier` for identifiers and parameterized placeholders (`%(w0)s`, `%(p0)s`, etc.) for values.
5. **PostgreSQL-Native Capabilities**: Direct utilization of PostgreSQL-specific features such as `COPY FROM STDIN` for ultra-fast bulk inserts and `ON CONFLICT DO UPDATE` for atomic upserts.

---

## 2. Project Structure & Module Responsibilities

```
caddix/
├── caddix/
│   ├── __init__.py       # Package entry point, versioning, public exports (__all__)
│   ├── base.py           # DatabaseSession
│   ├── errors.py         # CaddixError, CaddixSessionError
│   ├── config.py         # Configs (Setup) – Configuration storage & DSN building
│   ├── pool.py           # PGPool – Connection lifecycle & queue management
│   └── utils.py          # SQL query builders & helper functions
├── Tests/
│   ├── test_batch_bulk.py
│   ├── test_config_pool.py
│   ├── test_crud_operations.py
│   ├── test_processes.py # per-process pools, fork, spawn, close_all, clean exit
│   ├── test_functions_procedures.py
│   ├── test_pool_hygiene.py # DISCARD ALL reset, LIMIT/EXISTS transfer, prepare_threshold, opt-in PgBouncer
│   ├── test_provocation_edge_cases.py
│   ├── test_row_factories.py
│   ├── test_security_penetration.py
│   ├── test_session_basics.py
│   ├── test_stress_concurrency.py
│   └── test_stress.py    # opt-in, CADDIX_STRESS=1
├── docs/                 # User guide, API reference, architecture & developer documentation
│   ├── API_REFERENCE.md
│   ├── ARCHITECTURE.md
│   ├── DEVELOPER_GUIDE.md
│   └── USER_GUIDE.md
├── pyproject.toml        # Project configuration, dependencies & build metadata (PEP 621)
└── README.md             # Project overview, key features & quickstart guide
```

### Module Responsibilities in Detail:

- **`caddix/config.py` (`Configs` / `Setup`)**:
  - Stores database configurations in the private class-level dict `Configs._configs`, keyed by unique configuration names (default: `'default'`). Each profile is stored as a `MappingProxyType`. `Configs.configs` is a read-only `MappingProxyType` view of that dict and is what the rest of the library reads.
  - Refuses a second registration of an existing name with `CaddixSessionError` (check and insert under `Configs._lock`). Item assignment on an instance (`__setitem__`) always raises; read access (`[]`, `in`, `len`, `get`) is allowed.
  - Constructs libpq key/value connection strings with `psycopg.conninfo.make_conninfo` (`dbname=... user=... host=... port=... connect_timeout=... application_name=...`).

- **`caddix/pool.py` (`PGPool`)**:
  - Manages dedicated connection queues (`queue.Queue`) per configuration name in the class attribute `PGPool.queues`.
  - Pairs each connection (`psycopg.Connection`) with an expiration timestamp (`expire = time.time() + ttl`).
  - Handles automatic reconnection and cleanup when a pooled connection has expired.

- **`caddix/base.py` (`DatabaseSession`)**:
  - The primary interface for database interactions.
  - Manages the lifecycle of connection (`con`) and cursor (`cur`, `psycopg.Cursor`).
  - Implements the Python context manager protocol (`__enter__`, `__exit__`).
  - Implements all CRUD, SELECT, fetch, batch, and function/procedure execution methods.

- **`caddix/utils.py`**:
  - `build_select_query(con, tablename, columns, **kwargs)`: Builds a parameterized SELECT query using `psycopg.sql.Identifier` and dynamic parameter mapping.
  - `build_call_func_query(con, funcname, as_table, *args, **kwargs)`: Constructs safe stored function calls (`SELECT * FROM fn(...)` or `SELECT fn(...)`) supporting positional and named parameters.
  - `build_call_proc_query(con, procname, *args, **kwargs)`: Constructs safe stored procedure calls (`CALL proc(...)`).
  - `build_insert_query`, `build_update_query`, `build_delete_query`, `build_update_batch_query`, `build_upsert_batch_query`: CRUD and batch statement builders.
  - `get_column_names(db, tablename)`: Reads column names from `information_schema` (used by tests).

---

## 3. Internal Data Flows & Lifecycles

### 3.1 Initialization and Connection Retrieval
```
Application -> DatabaseSession(configname)
                    |
                    v
                 PGPool(configname)
                    |
                    +--> Retrieves (con, expire) from queue.Queue
                    |    If queue is empty: connects via psycopg.connect(dsn), expire = now + ttl
                    |    Skips + closes candidates that are closed/broken, expired (expire < now),
                    |    not resettable to IDLE, or (pre_ping=True) fail SELECT 1
                    |
                    v
                 DatabaseSession binds active con & cur
```

### 3.2 Dynamic Query Generation (`build_select_query`)
When calling `select_all('users', columns=['id', 'name'], active=True, deleted_at=None)`:
1. `columns` are transformed into `sql.Identifier('id'), sql.Identifier('name')`.
2. `tablename` is formatted as `sql.Identifier('users')`.
3. `kwargs` are iterated:
   - If the value is `None`, `sql.SQL("{} IS NULL").format(sql.Identifier(col))` is generated.
   - Otherwise, a secure parameter key (`w0`, `w1`, ...) is generated: `sql.SQL("{} = %(w0)s").format(sql.Identifier(col))`.
4. The final query object is rendered via `query.as_string(con)` and executed with the parameter mapping dictionary.

### 3.3 Python Reserved Keywords Handling (`_strip_underscore`)
Python syntax does not allow reserved keywords like `from`, `class`, or `type` as direct keyword arguments in function calls.
`DatabaseSession._strip_underscore(kwargs)` (formerly `__kwargs__`, still available as an alias) inspects all passed keys:
- If a key starts with `_` (e.g. `_from`), the leading underscore is stripped (`from`) and mapped accordingly.
- Only keyword arguments are stripped. Dicts (`values=`, `where=`, batch rows) are used verbatim; `DatabaseSession._merge_columns` combines a dict with stripped keywords and raises `CaddixSessionError` on a column given in both.

---

## 4. Bulk Operations & Performance Internals

### 4.1 `insert_batch`
- **Streaming Mode (`returning=None`)**:
  Utilizes PostgreSQL's native streaming protocol via `with self.cur.copy("COPY table (col1, col2) FROM STDIN") as copy:`.
  Calls `copy.write_row(...)` for each record. This eliminates SQL parsing overhead on the database server and provides maximum ingestion throughput.
- **Returning Mode (`returning='id'`)**:
  Falls back to parameterized `self.executemany("INSERT INTO table ... RETURNING id", values)` and returns the fetched rows.

### 4.2 `upsert_batch`
Builds a parameterized atomic statement:
`INSERT INTO {table} ({cols}) VALUES ({vals}) ON CONFLICT ({conf}) DO UPDATE SET {set_clause}`
where `set_clause` maps each non-conflict column to `col = EXCLUDED.col`.

---

## 5. Exception Architecture

- **`CaddixError`**:
  Raised by `execute()` and `executemany()` whenever a database or driver error occurs.
  - `e.orig`: The underlying `psycopg.Error` instance.
  - Output: Displays the executed SQL query, parameter values, and error category when `verbose=True` (default is `verbose=False` to prevent sensitive query leaks in production).
- **`CaddixSessionError`**:
  Raised for logical or usage errors within the session (e.g. a duplicate profile name in `Setup`, `update()`/`delete()` without filters and without `allow_all=True`, missing required keys in batch updates or invalid arguments).
- **Logging**: `execute()`, `executemany()` and the COPY path of `insert_batch()` log the statement at DEBUG level on the `caddix` logger (guarded by `log.isEnabledFor`). Parameters are only logged when the profile has `verbose=True`.
- **`exists()`**: Runs `SELECT EXISTS (...)`. A missing table raises `CaddixError` like any failed statement; there is no savepoint.
- **Pool hygiene**: `PGPool.release()` runs `DISCARD ALL` when the profile has `reset_on_release=True` (default). Opt-in PgBouncer test: `CADDIX_PGBOUNCER_PORT=<port> uv run pytest Tests/test_pool_hygiene.py`.

---

## 6. Development Environment & Testing

The project uses **[uv](https://docs.astral.sh/uv/)** as its environment and package manager.

### Prerequisites:
- Python 3.10 or higher.
- A running PostgreSQL instance (e.g., `localhost:5432`).
- A test database configured with credentials matching your test configuration.

### Setup Development Environment:
```bash
# Create virtual environment and install all dependencies including dev tools:
uv sync --extra dev
```

### Running Tests:
The integration tests drop and recreate tables and other objects in the
`caddix` database on `localhost:5432` using the `caddix` user and password.
Use a dedicated disposable test database, never a database containing valuable data.

```bash
# Run full test suite with pytest:
uv run pytest

# Run it against another local server on localhost, e.g. a PostgreSQL 18 test cluster on port 5518:
CADDIX_TEST_PORT=5518 uv run pytest

# Or run with standard unittest:
uv run python -m unittest discover -s Tests
```

### Standard test results

The standard suite currently contains 131 tests (plus 4 opt-in stress tests). The
results below were recorded for version 1.1.1, which had 85 tests.

On 2026-11-24, the standard pytest suite was run on Linux for every combination
of the Python and PostgreSQL versions below. Each run used a fresh database in
an isolated temporary cluster, not the existing PostgreSQL 17 instance.
Each cell shows the number of passing tests.

| Python | PostgreSQL 16.15 | PostgreSQL 17.11 | PostgreSQL 18.6 |
| --- | --- | --- | --- |
| 3.10.20 | 85 passed | 85 passed | 85 passed |
| 3.11.15 | 85 passed | 85 passed | 85 passed |
| 3.12.3 | 85 passed, 2 warnings | 85 passed, 2 warnings | 85 passed, 2 warnings |
| 3.13.13 | 85 passed | 85 passed | 85 passed |
| 3.14.4 | 85 passed | 85 passed | 85 passed |

The Python 3.12 warnings were deprecations from system pytest plugins. An earlier
run on the same date also passed all 85 tests for each Python version against
PostgreSQL 18. These results cover this Linux environment, not Windows or macOS.
The CI configuration covers Python 3.10–3.14 against PostgreSQL 16–18; consult
GitHub Actions for actual CI results.

### Windows smoke test (version 1.1.1)

A manual smoke test was run on Windows 11 (10.0.26200) with Python 3.14.6 and
3.12.13 (via `uv`), psycopg 3.3.9 (`binary`, bundled libpq 18.0.4) and
PostgreSQL 18.6 in Docker (`client_encoding = UTF8`). Results were identical
on both Python versions; 18 of 19 checks passed. Source: GitHub issue #7.

| Check | Result |
|---|---|
| `Setup` + connect, `application_name` visible in `pg_stat_activity` | ✅ |
| `insert` / `update` / `delete` with `returning` | ✅ |
| `select_all/one/scalar/many/list/dict`, `exists`, `tabledesc` | ✅ |
| `insert_batch`, `upsert_batch`, `update_batch` | ✅ |
| Type round-trip: `Decimal`, `date`, tz-aware `datetime`, `uuid`, `jsonb`, 5 MB `bytea`, `int[]`, Unicode, `NULL` | ✅ |
| Default rollback without `commit()` | ✅ |
| Exception inside `with` → rollback, connection reusable | ✅ |
| `CaddixError.orig.sqlstate` (23505, 42703, 42P01) | ✅ |
| Leading underscore stripping (`_class=` → `class`) | ✅ |
| `func_scalar` | ✅ |
| Pool reuses connection (same backend PID) | ✅ |
| Pool `ttl` expiry → new connection | ✅ |
| Pool never waits: 30 concurrent sessions with `max_connections=5` → 30 backends | ✅ |
| One session used sequentially from 8 OS threads (`anyio.to_thread` pattern) | ✅ |
| Parallel load: 20 threads × 200 queries | ✅ ~6,700–7,000 queries/s |
| Large result: 200k rows `execute_fetchall` | ✅ 0.25–0.45 s |
| Pooled idle connection terminated by server → next session | ❌ first query failed; fixed in 1.2.0 with opt-in `pre_ping=True` |
| Wrong port, `hostname="127.0.0.1"`, `connect_timeout=3` | ✅ `ConnectionTimeout` after 3.0 s |
| Wrong port, `hostname="localhost"`, `connect_timeout=3` | ✅ `ConnectionTimeout` after 6.0 s (both `::1` and `127.0.0.1` tried) |

The automated test suite has not been run on real Windows. See the Windows notes in
the user guide for the `localhost` timeout and console encoding.

### Windows emulation with Wine (version 1.2.1)

The suite was run with the official Windows embeddable Python 3.12.10 and the Windows
wheels of psycopg 3.3.10 (`binary`) under Wine 9.0 on Linux, against the local
PostgreSQL 17: 145 passed, fork-only tests skipped; also with `PGSSLMODE=disable` and
`CADDIX_STRESS=1`. Additional checks: `spawn` worker chaos test (threads, workers killed
with `terminate()`, random `close_all()`) and Litestar under `uvicorn.run("main:app",
workers=2)` started via `python main.py` (2,000 requests, all correct, clean shutdown).
Wine is not real Windows; treat this as a smoke test. Setup: unpack the embeddable zip,
install wheels with `uv pip install --target <py>/Lib/site-packages --python-platform
x86_64-pc-windows-msvc --python-version 3.12 "psycopg[binary]" pytest`, add
`Lib\site-packages`, the repository and `Tests` (as `Z:\...` paths) plus `import site` to
`python312._pth`, then run `wine <py>/python.exe -m pytest -p no:cacheprovider Tests`.
Wine prints "unrecognized win32 error code: 127" on SSL connections, also without
caddix; it is harmless.

### Writing tests

- Assert the exact outcome, not just "no error" or "some error": compare return values, check `e.orig` against the specific `psycopg.errors` class, and verify persisted state in a new session.
- Rollback-by-default hides side effects: a successful `DROP` or `UPDATE` inside a failing session is undone anyway, so "the table still exists" proves nothing. Prove injection safety via the "does not exist" error that names the whole payload.
- Identify pooled connections by `pg_backend_pid()`, not by Python `id()`, which can be reused.
- Do not rely on row order without `ORDER BY`; use `assertCountEqual` or dicts.
- Run worker threads through `ThreadPoolExecutor` and call `future.result()` so failures surface; never catch broad exceptions.
- Mutation check: break a line of library code on purpose and confirm at least one test fails.

### Stress tests

The stress tests exercise database operations repeatedly and in parallel. They
are disabled by default locally and run separately in each CI matrix job.

**Before running them:** use a disposable database. The tests create and drop
uniquely named tables and a procedure in `public`, so the test user needs
permission to create them. If a test process is killed, these objects may need
manual removal. The connection settings are:

| Environment variable | Default |
| --- | --- |
| `PGHOST` | `localhost` |
| `PGPORT` | `5432` |
| `PGDATABASE` | `caddix` |
| `PGUSER` | `caddix` |
| `PGPASSWORD` | `caddix` |

Run the stress tests with:

```bash
CADDIX_STRESS=1 uv run pytest -q Tests/test_stress.py
```

**What is tested:**

- 12 threads each perform 100 create, read, update and delete iterations. The
  test checks committed changes and both explicit and automatic rollbacks.
- Another test checks 400 sequential connection reuses, recovery from an SQL
  error and a later commit. The pool keeps at most four idle connections; it
  does not limit active connections. The server and role must allow at least
  12 connections, in addition to any already in use.
- Two tests run a reproducible shuffled workload, once sequentially and once
  across eight threads. They mix CRUD, batch operations, SQL and fetch helpers,
  functions, procedures, metadata, transactions and SQL error recovery. They
  check return values and the final committed rows.

**Results:** On 2026-11-24, all four stress tests passed on Linux for each of
the 15 Python/PostgreSQL combinations in the standard-results table above.
Each Python 3.12 run reported two deprecation warnings from system pytest
plugins. An earlier run of the original two stress tests also passed in all
15 combinations. Both runs used isolated temporary clusters, which were removed
afterwards.

**Limits:** These tests cover many API paths, not every input, error, feature or
concurrency pattern. They do not test multiple processes, sustained load,
Windows or macOS, and cannot guarantee stability for every workload. Check
GitHub Actions separately for actual CI results.

### Building the Package:
```bash
uv build
```

---

## 7. Contribution & Coding Guidelines

1. **Row Factory Hygiene**:
   Methods that temporarily alter `self.cur.row_factory` (e.g. `fetchscalar`, `fetchlist`, `fetchdict`) **must** restore the cursor's original factory after retrieving results.
2. **Security First**:
   Never use raw string interpolation (e.g. `f"SELECT {col} FROM {table}"`) without proper `psycopg.sql.Identifier` wrapping and parameterized values.
3. **Documentation**:
   Every new public method added to `DatabaseSession` must be documented in `docs/USER_GUIDE.md` with usage examples and in `docs/API_REFERENCE.md`.
4. **Narrow Exceptions Only**:
   Never catch `Exception` or other broad types. Catch explicit types such as `psycopg.Error`, `queue.Empty` or `queue.Full`.
5. **One Registration per Profile Name**:
   `Setup` keeps the first registration of a name: identical settings again are a no-op, different settings raise. Tests register profiles through `Tests/testhelpers.py::fresh_setup`, which removes an earlier registration from the private `Configs._configs` and closes its idle connections first; never use that pattern in library code.
6. **Destructive Defaults**:
   Operations that can affect a whole table without filters (`update()`, `delete()`) must require `allow_all=True`.
7. **Code Consistency**:
   Follow PEP 8 conventions, maintain comprehensive type annotations, and ensure all existing and new unit tests pass before submitting changes.
