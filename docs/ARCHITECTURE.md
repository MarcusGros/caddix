# Caddix Architecture

How Caddix works internally. For using Caddix, read the [User Guide](USER_GUIDE.md); for exact method behavior, the [API Reference](API_REFERENCE.md).

---

## 1. Design goals

| Goal | How it is achieved |
|---|---|
| Little code for everyday tasks | `DatabaseSession` methods build SQL for SELECT, INSERT, UPDATE, DELETE, batches and routines. |
| Nothing saved by accident | No autocommit. Every session ends with a rollback; only `commit()` saves. |
| No SQL injection | Identifiers via `psycopg.sql.Identifier`, values only as bound parameters. |
| Speed | Open connections are pooled and reused; bulk inserts use `COPY`. |
| Clean reuse | Pooled connections are reset before reuse (`DISCARD ALL` without `DEALLOCATE ALL`). |
| Safe in real deployments | Thread-safe pool, one pool per process (fork-aware), clean shutdown. |

Deliberate non-goals: no ORM, no async API, no autocommit / isolation-level / read-only switches, no query builder beyond equality filters.

---

## 2. Modules

```
caddix/
├── __init__.py   exports Setup (= Configs), DatabaseSession, PGPool, errors, row factories, __version__
├── config.py     Configs: profile registry, DSN building, identical-registration check
├── pool.py       PGPool: per-profile idle queues, acquire/release, reset, fork and exit handling
├── base.py       DatabaseSession: the public API (transactions, SQL, helpers, batches, routines)
├── errors.py     CaddixError (wraps psycopg errors), CaddixSessionError (usage errors)
└── utils.py      SQL builders on psycopg.sql (select, exists, insert, update, delete, batches, routines)
```

```mermaid
graph TD
    App[Application] -->|1. Setup| Configs[config.Configs]
    App -->|2. with DatabaseSession| Session[base.DatabaseSession]
    Session -->|3. acquire| Pool[pool.PGPool]
    Pool -->|reads DSN, ttl, flags| Configs
    Pool -->|connect / reuse| Conn[psycopg.Connection]
    Session -->|4. build SQL| Utils[utils builders]
    Session -->|5. execute| Cursor[psycopg.Cursor]
    Session -->|6. close: rollback + release| Pool
```

---

## 3. Configuration (`config.py`)

- `Configs._configs` is a private class-level dict `{name: MappingProxyType(profile)}`; `Configs.configs` is a read-only view of it. Only `Setup(...)` writes, under `Configs._lock`.
- A profile holds: `dbname`, `user`, `dsn` (libpq key/value string from `psycopg.conninfo.make_conninfo`, includes the password), `ttl`, `max_connections`, `default_rowfactory`, `verbose`, `pre_ping`, `reset_on_release`, `prepare_threshold`.
- Registering an existing name compares the new profile with the stored one (`_changed_settings`): DSN fields are compared after parsing, row factories through `_callable_key` (qualified name, code object and closure contents; module names ignored). Identical → no-op; different → `CaddixSessionError` naming the parameters, never values.

---

## 4. Connection pool (`pool.py`)

`PGPool.queues` maps each profile name to a `queue.Queue(maxsize=max_connections)` of `(connection, expire)` tuples. Thread safety comes from `queue.Queue`.

**Acquire** (`PGPool.__init__`): take idle candidates with `get_nowait()` until one passes all checks:

1. not closed or broken,
2. `expire >= time.time()` (absolute age, set at connect time: `now + ttl`),
3. back to idle (rollback if needed),
4. with `pre_ping`: `SELECT 1` succeeds.

Failing candidates are closed. If the queue is empty, `_connect()` opens a new connection (`psycopg.connect(dsn, prepare_threshold=...)`); failures become `CaddixError`, never verbose because the DSN contains the password. The pool never waits and never limits active connections.

**Release** (`PGPool.release`):

1. ignore closed or broken connections,
2. connection acquired in another process (after fork) → `_detach` (see below), done,
3. queue full → close,
4. `reset_on_release` → `_reset`: rollback if needed, switch autocommit on, run `_RESET_SQL` (`CLOSE ALL; SET SESSION AUTHORIZATION DEFAULT; RESET ALL; UNLISTEN *; SELECT pg_advisory_unlock_all(); DISCARD PLANS; DISCARD TEMP; DISCARD SEQUENCES`), restore autocommit; on failure close instead of pooling. `DEALLOCATE ALL` is left out on purpose: psycopg only notices a `DISCARD ALL` the first time it sees one on a connection, and its `rollback()` does nothing (and keeps its statement cache) when no transaction is open, so dropping server-side prepared statements would leave psycopg using names that no longer exist,
5. `put_nowait`, closing the connection on `queue.Full`.

**Processes.** `os.register_at_fork(after_in_child=PGPool._after_fork_in_child)` gives a forked child empty queues and a fresh `Configs._lock`. Inherited connections are detached: the socket descriptor is redirected to `os.devnull` with `dup2`, then the connection is closed, so the termination message never reaches the parent's server session. `PGPool` and `DatabaseSession` store `os.getpid()`; a session used in another process raises `CaddixSessionError`, and its `close()` skips the rollback.

**Exit.** `atexit.register(PGPool.close_all)` closes idle connections at interpreter exit.

---

## 5. Session (`base.py`)

1. `DatabaseSession(configname)` resolves the profile, records the process id, acquires a `PGPool` and opens a cursor with the session's row factory.
2. Methods build SQL with `utils` and run it through `execute()` / `executemany()`, which set `last_query`, log at DEBUG and wrap `psycopg.Error` in `CaddixError`.
3. `_require_open()` guards every method that touches the connection or cursor: it raises `CaddixSessionError` after `close()` or in another process.
4. `close()` (also via `__exit__`): close cursor, rollback, `pool.release()`, drop references. Idempotent.

Methods that change `cur.row_factory` temporarily (`fetchscalar`, `fetchlist`, `fetchdict`, `tabledesc`) restore it in `finally`.

---

## 6. SQL generation (`utils.py`)

- Tables: `_sql_table('schema.table')` → `Identifier('schema', 'table')`.
- Filters: `build_where_clause` → `"col" = %(w0)s AND "col2" IS NULL`.
- `build_select_query(con, table, columns, limit, /, **filters)`; `limit` is positional-only so a filter column named `limit` keeps working. `select_one`/`select_scalar` use `LIMIT 1`, `select_many` uses `LIMIT size`.
- `build_exists_query` → `SELECT EXISTS (SELECT 1 FROM ... WHERE ...)`.
- Insert, update, delete, batch update/upsert and routine calls have their own builders; routine keyword arguments become `name => %(kwN)s`.
- `tabledesc` resolves the table with `%(name)s::regclass`, passing the quoted identifier, so `search_path` and case-sensitivity match normal queries and a missing table raises `UndefinedTable`.
- `insert_batch` without `returning` streams rows with `cursor.copy("COPY table (cols) FROM STDIN")`.

All builders return `query.as_string(con)` plus a parameter dict; values never become part of the SQL text.

---

## 7. Errors

| Class | Raised for | Notes |
|---|---|---|
| `CaddixError` | psycopg errors during execution or connecting | `.orig` keeps the psycopg exception; message uses the server's primary message, or statement + parameters with `verbose=True`; raised `from None`. |
| `CaddixSessionError` | usage errors | Unknown profile, conflicting Setup, missing filter without `allow_all`, invalid arguments, closed or foreign session. |

`commit()` and `rollback()` let psycopg errors through unwrapped.
