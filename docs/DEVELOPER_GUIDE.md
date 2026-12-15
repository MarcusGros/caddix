# Caddix Developer Guide

For people who change Caddix itself: setup, rules, tests and releases. How the code works is described in [Architecture](ARCHITECTURE.md).

---

## 1. Rules for code changes

These rules are binding. Changes that break them are not accepted.

> [!IMPORTANT]
> 1. **Narrow exceptions only.** Never `except Exception` or bare `except`. Catch explicit types such as `psycopg.Error`, `queue.Empty`, `queue.Full`, `OSError`.
> 2. **Safe SQL only.** Identifiers via `psycopg.sql.Identifier`, values via placeholders. Never build SQL with f-strings or string concatenation.
> 3. **Rollback by default.** No autocommit, isolation-level or read-only modes; nothing is committed implicitly.
> 4. **Destructive calls need consent.** `update()` and `delete()` without filters require `allow_all=True`.
> 5. **One pool per profile name.** A name keeps its first registration; identical re-registration is a no-op, different settings raise. Do not change the pool design without the maintainer's agreement.
> 6. **Row factory hygiene.** A method that changes `cur.row_factory` restores it in `finally`.
> 7. **`verbose` stays `False` by default** and connection errors never contain the DSN.

- New public `DatabaseSession` method: document it in [USER_GUIDE.md](USER_GUIDE.md), [API_REFERENCE.md](API_REFERENCE.md) and [AI_CONTEXT.md](AI_CONTEXT.md), and add a CHANGELOG entry.
- CHANGELOG entries are short, one line per change, and state only what changed.
- Follow PEP 8 and keep type hints in signatures.

---

## 2. Project layout

```
caddix/                 library code (see Architecture)
Tests/
├── testhelpers.py      fresh_setup(): re-register a test profile (tests only)
├── test_session_basics.py, test_crud_operations.py, test_batch_bulk.py,
│   test_functions_procedures.py, test_row_factories.py, test_config_pool.py
├── test_security_penetration.py, test_provocation_edge_cases.py, test_stress_concurrency.py
├── test_processes.py   per-process pools, fork, spawn, close_all, clean exit
├── test_pool_hygiene.py  DISCARD ALL reset, LIMIT/EXISTS transfer, prepare_threshold, opt-in PgBouncer
└── test_stress.py      opt-in stress tests (CADDIX_STRESS=1)
docs/                   USER_GUIDE, API_REFERENCE, ARCHITECTURE, DEVELOPER_GUIDE, AI_CONTEXT
CHANGELOG.md            Keep a Changelog format
pyproject.toml          metadata and dependencies (uv / PEP 621)
```

---

## 3. Setup

The project uses [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev   # create the environment with pytest
uv run pytest      # run the tests
uv build           # build sdist and wheel
```

> [!NOTE]
> The extra `c` (and `uv sync --all-extras`) installs `psycopg[c]`, which needs a C compiler and PostgreSQL headers. It is not needed for development.

---

## 4. Running tests

> [!CAUTION]
> The tests drop and create tables, schemas and procedures. Use a **disposable** database, never one with valuable data.

Default target: database `caddix` on `localhost:5432`, user and password `caddix`.

| Command | Runs |
|---|---|
| `uv run pytest` | standard suite |
| `CADDIX_TEST_PORT=5518 uv run pytest` | standard suite against another local server (e.g. a PostgreSQL 18 test cluster) |
| `CADDIX_STRESS=1 uv run pytest -q Tests/test_stress.py` | stress tests |
| `CADDIX_PGBOUNCER_PORT=6433 uv run pytest Tests/test_pool_hygiene.py` | PgBouncer test (transaction mode, ideally `max_prepared_statements = 0`) |

Fork-based tests are skipped automatically on platforms without `os.fork()` (Windows).

**Several PostgreSQL versions locally.** Create a throwaway cluster with the binaries of the wanted version:

```bash
initdb -D /tmp/pg18 -U caddix --auth=trust
pg_ctl -D /tmp/pg18 -o "-p 5518 -c unix_socket_directories='' -c listen_addresses=127.0.0.1" start
createdb -h 127.0.0.1 -p 5518 -U caddix caddix
CADDIX_TEST_PORT=5518 uv run pytest
```

**CI** (`.github/workflows/ci.yml`) runs the standard suite and the stress tests for Python 3.10–3.14 × PostgreSQL 16–18 on Linux.

### Recorded results

The standard suite currently contains 163 tests (plus 4 opt-in stress tests and 1 opt-in
PgBouncer test). The matrix below was recorded for version 1.1.1, which had 85 tests.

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

#### Windows smoke test (version 1.1.1)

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

#### Windows emulation with Wine (version 1.2.1)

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

### Stress tests (opt-in)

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

## 5. Writing tests

- Assert the exact outcome, not just "no error" or "some error": compare return values, check `e.orig` against the specific `psycopg.errors` class, and verify persisted state in a new session.
- Rollback-by-default hides side effects: a successful `DROP` or `UPDATE` inside a failing session is undone anyway, so "the table still exists" proves nothing. Prove injection safety via the "does not exist" error that names the whole payload.
- Identify pooled connections by `pg_backend_pid()`, not by Python `id()`, which can be reused.
- Do not rely on row order without `ORDER BY`; use `assertCountEqual` or dicts.
- Run worker threads through `ThreadPoolExecutor` and call `future.result()` so failures surface; never catch broad exceptions.
- Mutation check: break a line of library code on purpose and confirm at least one test fails.

---

## 6. Releases

1. Set the version in **four** places: `pyproject.toml`, `caddix/__init__.py` (`__version__`), the `caddix` entry in `uv.lock`, and `.caddix_agent_context.json`.
2. Move the CHANGELOG entries from `Unreleased` to the new version with its date.
3. Work happens on `develop`; the maintainer merges into `main`.
4. Tagging `v<version>` (or publishing a GitHub release) triggers `.github/workflows/publish.yml`, which publishes to PyPI via trusted publishing.

---

## 7. Documentation

| File | Audience | Keep in sync when |
|---|---|---|
| `README.md` | first-time visitors | features or installation change |
| `docs/USER_GUIDE.md` | users, beginner-friendly | any user-visible behavior changes |
| `docs/API_REFERENCE.md` | users needing exact details | any signature, return value or error changes |
| `docs/ARCHITECTURE.md` | contributors | internals change |
| `docs/AI_CONTEXT.md` | AI assistants and coding agents | anything above changes |
| `CHANGELOG.md` | everyone | every user-visible change |

Use GitHub alert blocks (`> [!NOTE]`, `> [!TIP]`, `> [!IMPORTANT]`, `> [!WARNING]`, `> [!CAUTION]`) for information readers must not miss, and keep headings plain (no emoji) so anchors and AI tools work reliably.
