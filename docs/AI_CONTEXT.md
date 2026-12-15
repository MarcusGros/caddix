# Caddix: Context for AI assistants

Machine-oriented summary of the Caddix project for AI assistants and coding agents. Dense on purpose: read this file first, then open source files only for the exact spot you work on. Human-oriented docs: [USER_GUIDE.md](USER_GUIDE.md), [API_REFERENCE.md](API_REFERENCE.md), [ARCHITECTURE.md](ARCHITECTURE.md), [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md).

If this file and the code disagree, the code is right; report the difference.

---

## 1. Facts

| Key | Value |
|---|---|
| Package | `caddix` (PyPI), import `caddix` |
| Version | 1.2.1 (version string in `pyproject.toml`, `caddix/__init__.py`, `uv.lock`, `.caddix_agent_context.json`) |
| Purpose | Synchronous helper library over psycopg 3 for PostgreSQL: connection profiles, own connection pool, sessions with rollback-by-default, SQL-free CRUD helpers, batch operations, stored routine calls. Not an ORM. |
| Python | 3.10–3.14 |
| PostgreSQL | 16–18 tested in CI |
| Dependency | `psycopg[binary]>=3.1.0` (extra `c`: `psycopg[c]`) |
| License | MIT |
| Repo | github.com/MarcusGros/caddix; work branch `develop`, default branch `main` |
| Size | about 1.6k lines of library code, 160+ integration tests against a real database |

---

## 2. File map

| File | Contains |
|---|---|
| `caddix/__init__.py` | Exports: `Setup` (= `config.Configs`), `DatabaseSession`, `PGPool`, `CaddixError`, `CaddixSessionError`, `dict_row`, `tuple_row`, `namedtuple_row`, `scalar_row`, `class_row`, `__version__`. |
| `caddix/config.py` | `Configs`: profile registry (`_configs`, read-only view `configs`, `_lock`), DSN via `make_conninfo`, `_changed_settings`, `_callable_key`. |
| `caddix/pool.py` | `PGPool`: `queues` (name → `queue.Queue` of `(con, expire)`), acquire in `__init__`, `release`, `close_all`, `single_connect`, `_after_fork_in_child`; module functions `_connect`, `_close`, `_reset`, `_detach`; `atexit` and `os.register_at_fork` registration. |
| `caddix/base.py` | `DatabaseSession`: all public API methods. |
| `caddix/errors.py` | `CaddixError(orig, stm, params, verbose)`, `CaddixSessionError`. |
| `caddix/utils.py` | SQL builders on `psycopg.sql`: `build_select_query`, `build_exists_query`, `build_where_clause`, `build_insert_query`, `build_update_query`, `build_delete_query`, `build_update_batch_query`, `build_upsert_batch_query`, `build_call_func_query`, `build_call_proc_query`, `split_names`, `_sql_table`, `_sql_returning`; `get_column_names` (tests only). |
| `Tests/` | unittest-style classes run with pytest; `testhelpers.fresh_setup` re-registers profiles (tests only). |
| `.caddix_agent_context.json` | Older JSON context file for JetBrains Junie; keep in sync on API changes. |

---

## 3. Public API (one line each)

Notation: `-> return`; `!` = raises. `F` = equality filters as keyword arguments (`None` → `IS NULL`), plus `where: dict` (verbatim keys). All `DatabaseSession` methods: `! CaddixSessionError` after `close()` or in another process; database errors `! CaddixError`.

### Setup

```
Setup(databasename=None, username=None, password=None, hostname=None, port=5432, name='default',
      connect_timeout=10, verbose=False, application_name='python', ttl=10, max_connections=10,
      default_rowfactory=dict_row, cursor_factory=None, client_encoding=None, options=None,
      pre_ping=False, reset_on_release=True, prepare_threshold=5)
```

- Registers profile `name`; opens no connection. Same name + identical settings → no-op. Same name + different settings `! CaddixSessionError` (lists parameter names, never values).
- `Setup()` without args → read accessor (`[]`, `in`, `len`, `get`). Settings without `databasename` `! CaddixSessionError`. `Setup()[k] = v` `! CaddixSessionError`. `Setup.configs` read-only.

### DatabaseSession(configname='default', cursor_factory=None)

```
commit()                                   -> None     (psycopg errors unwrapped)
rollback()                                 -> None     (psycopg errors unwrapped)
close()                                    -> None     rollback + return connection; idempotent
execute(query, *args, **kwargs)            -> None     single tuple/list/dict arg passed as is; kwargs only without args
executemany(query, values, returning=False)-> None
fetchone() / fetchall() / fetchmany(n)     -> row|None / list / list
fetchscalar() / fetchlist() / fetchdict()  -> value|None / list / dict
fetchall_results()                         -> list     rows of all result sets (after executemany returning=True)
execute_fetchone|fetchall|fetchscalar|fetchlist|fetchdict(query, *args, **kwargs)
execute_fetchmany(query, size, *args, **kwargs)
select_all(table, columns=('*',), where=None, **F)        -> list
select_one(table, columns=('*',), where=None, **F)        -> row|None      LIMIT 1
select_many(table, size, columns=('*',), where=None, **F) -> list          LIMIT size; size<=0/None ! CaddixSessionError
select_scalar(table, column, where=None, **F)             -> value|None    LIMIT 1
select_list(table, column, where=None, **F)               -> list
select_dict(table, key_col, value_col, where=None, **F)   -> dict
insert(table, returning=None, values=None, **cols)        -> row if returning else None
update(table, values=None, returning=None, check_changes=False, allow_all=False, where=None, **F)
                                                          -> list if returning else None; empty values -> [] / 0, no query
delete(table, returning=None, allow_all=False, where=None, **F) -> list if returning else None
insert_batch(table, values, returning=None)               -> int (COPY) | list (INSERT..RETURNING per row); [] input -> 0
update_batch(table, values, update_columns, where_columns, returning=None, check_changes=False) -> int | list
upsert_batch(table, values, conflict_columns=None, update_columns='*', returning=None,
             conflict_target=None, check_changes=False)   -> int | list; update_columns None/''/[] -> DO NOTHING
func_scalar(fn, *a, **kw)  SELECT fn(...)         -> value
func_one / func_all / func_many(fn, size, ...) / func_list / func_dict   SELECT * FROM fn(...)
call_proc(proc, *a, **kw)  CALL proc(...)         -> row of OUT values | None
aliases: call_func = call_function = func_all; call_procedure = call_proc
exists(table, where=None, **F)            -> bool   SELECT EXISTS(...); missing table ! CaddixError(UndefinedTable)
tabledesc(table, asdict=False)            -> list[dict] | dict   fields name,type,length,notnull,primarykey,uniquekey,foreignkey,default;
                                                    tables/views/matviews/foreign tables; missing ! CaddixError(UndefinedTable)
attributes: con, cur, configname, cnf, last_query
```

### PGPool(configname='default')

```
PGPool(name)                 acquire idle or new connection (never waits); unknown name ! CaddixSessionError; connect fail ! CaddixError
.con, .expire                connection and absolute expiry timestamp
.release(con, expire)        reset (DISCARD ALL minus DEALLOCATE ALL) and pool, or close if pool full / reset fails; foreign pid -> detach only
.single_connect()            unpooled psycopg connection, caller closes; ! CaddixError
PGPool.close_all(name=None)  -> int   close idle connections (one profile or all); runs at exit
PGPool.queues                {name: queue.Queue[(con, expire)]}, per process
```

### Exceptions

- `CaddixError`: `.orig` = psycopg exception (`.orig.sqlstate`). Message `"<Class>: <server primary message>"`; with profile `verbose=True` also statement and params. Never contains the DSN.
- `CaddixSessionError`: usage errors.

---

## 4. Behavior rules (invariants)

1. No autocommit, ever. A transaction starts with the first statement; nothing is saved without `commit()`. `close()` / end of `with` rolls back.
2. After a failed statement the transaction is aborted; every further statement raises `CaddixError(InFailedSqlTransaction)` until `rollback()`. `exists()` and `tabledesc()` are no exception.
3. Underscore stripping: exactly one leading `_` is removed from keyword argument names (`_from` → `from`; `__x` unchanged). Never from dicts (`values=`, `where=`, batch rows). Same column in dict and keyword `! CaddixSessionError`.
4. Identifiers are quoted (`psycopg.sql.Identifier`): case-sensitive, `'schema.table'` split at the dot, unqualified names follow `search_path`.
5. Column lists accept list, tuple or comma-separated string; `set` `! CaddixSessionError`.
6. Batch methods take columns from the first row; later rows may omit keys (→ NULL); unknown keys `! CaddixSessionError`.
7. `update()` / `delete()` without any filter `! CaddixSessionError` unless `allow_all=True`.
8. `update_batch` matches `where_columns` with `=`; NULL keys never match (intentional: keeps index use).
9. SELECT helpers never add `ORDER BY`.
10. Pool: one per profile per process; `max_connections` caps idle connections only (no limit on active); `ttl` is absolute age checked on acquire; on release reset with `DISCARD ALL` minus `DEALLOCATE ALL` if `reset_on_release` (never add `DEALLOCATE ALL`/`DISCARD ALL`: psycopg's statement cache would point to dropped statements).
11. After `fork()` the child has empty pools; a session from the parent raises in the child; inherited connections are detached without terminating the parent's server sessions.
12. Connection failures raise `CaddixError` (not raw psycopg errors).
13. Python `dict` values are not adapted by psycopg; use `psycopg.types.json.Jsonb(d)` for json/jsonb columns.

---

## 5. Correct usage patterns

```python
import caddix
caddix.Setup(databasename='shop', username='app', password=PASSWORD, hostname='db')

with caddix.DatabaseSession() as db:                 # always use with
    row = db.insert('users', returning='id', name='Alice')
    db.commit()                                      # required to persist

with caddix.DatabaseSession() as db:                 # own SQL: placeholders only
    rows = db.execute_fetchall("SELECT * FROM users WHERE score > %(min)s ORDER BY score DESC", min=10)

try:                                                 # handle database errors via .orig
    ...
except caddix.CaddixError as e:
    db.rollback()                                    # before reusing the session
    if e.orig.sqlstate == '23505': ...               # unique violation
```

Anti-patterns to flag in user code: f-string SQL; missing `commit()`; reusing a session after a failed statement without `rollback()`; one session used by several threads concurrently; relying on `select_one`/`select_many` order; `exists()`-then-`insert()` instead of a unique constraint; a plain `dict` for jsonb; `verbose=True` in production; changing `db.con.autocommit` / `isolation_level` / `read_only`.

---

## 6. Design decisions (do not propose to change without the maintainer)

| Decision | Reason |
|---|---|
| No autocommit / isolation-level / read-only modes in the API | Part of Caddix's design; isolation only via `Setup(options='-c default_transaction_isolation=...')`. |
| Own queue-based pool, not `psycopg_pool`; pool never waits, no active limit | Speed through reused open connections; maintainer's design. |
| One registration per profile name | One pool per name. |
| `verbose=False` default | Keeps SQL and values out of logs. |
| Missing tables raise in `exists()` / `tabledesc()` | No silent wrong answers. |
| `update_batch` uses `=` for keys | `IS NOT DISTINCT FROM` would prevent index use. |
| Not planned now | async API, README roadmap, comparison with plain psycopg. |
| Planned for 2.0 (issue #8) | Deprecate aliases (`call_func`, `call_function`, `call_procedure`, `conflict_target`, `Setup`/`Configs` naming), consistent write return values, explicit registration API. |

---

## 7. Rules for code changes

- Never `except Exception` or bare `except`; catch narrow types (`psycopg.Error`, `queue.Empty`, `queue.Full`, `OSError`).
- Build SQL only with `psycopg.sql` (`Identifier`, `Placeholder`, `SQL`) and named placeholders; never f-strings for identifiers or values.
- Restore `cur.row_factory` in `finally` when a method changes it.
- New public method → document in `docs/USER_GUIDE.md`, `docs/API_REFERENCE.md`, this file; add a one-line CHANGELOG entry (what changed only, no backstory, no date unless the release is dated).
- Keep `.caddix_agent_context.json` in sync on API changes.
- Version bump touches four places (see Facts).
- Do not merge into `main`; the maintainer does that.

---

## 8. Tests

| Command | Purpose |
|---|---|
| `uv run pytest` | standard suite; needs PostgreSQL on `localhost:5432`, db/user/password `caddix` |
| `CADDIX_TEST_PORT=<port> uv run pytest` | other local server |
| `CADDIX_STRESS=1 uv run pytest -q Tests/test_stress.py` | stress tests |
| `CADDIX_PGBOUNCER_PORT=<port> uv run pytest Tests/test_pool_hygiene.py` | PgBouncer (transaction mode) |

The tests drop and create objects: disposable database only. Conventions: assert exact values and the exact `e.orig` class; identify connections by `pg_backend_pid()`; no reliance on row order; threads via `ThreadPoolExecutor` + `future.result()`; fork tests skip without `os.fork`. Verify new tests by breaking the code on purpose (mutation check).

---

## 9. Glossary

| Term | Meaning in Caddix |
|---|---|
| profile | Named settings registered with `Setup`; selected by `DatabaseSession(name)`. |
| session | `DatabaseSession`: one pooled connection + cursor + current transaction. |
| pool | Per-profile, per-process queue of idle connections (`PGPool.queues`). |
| release | Returning a connection to the pool (reset, then queue). |
| detach | Dropping an inherited connection in a forked child without touching the server session. |
| row factory | psycopg callable that shapes rows (`dict_row` default). |
