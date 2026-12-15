# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.1] - 2026-12-15

### Added
- `PGPool.close_all()` closes idle pooled connections; also runs at interpreter exit.
- `Setup(reset_on_release=True)`: pooled connections are reset before reuse (settings, role, temporary tables, advisory locks, `LISTEN`, cursors). Pass `False` to skip it.
- `Setup(prepare_threshold=...)` is passed to psycopg; `None` disables prepared statements (e.g. for PgBouncer).

### Fixed
- Each process now uses its own connection pool, also after `fork()`. A session opened before a fork cannot be used in the child.

### Changed
- `Setup` with an already registered name and identical settings is a no-op; different settings still raise.
- Connection errors are raised as `CaddixError` (original psycopg error in `orig`). Code catching `psycopg.OperationalError` on connect must catch `CaddixError` instead.
- `fetch*` methods raise `CaddixSessionError` after `close()` instead of returning empty results.
- `exists()` and `tabledesc()` raise `CaddixError` for a missing table instead of returning `False` / `[]`.
- `tabledesc()` resolves unqualified names through the `search_path` and also describes views.
- `select_one()`, `select_scalar()` and `select_many()` add `LIMIT`; `exists()` uses `SELECT EXISTS`.

### Documentation
- Documentation rewritten to be beginner-friendly; new `docs/AI_CONTEXT.md` for AI assistants.

## [1.2.0] - 2026-12-02

### Breaking
- `update()` without filters raises `CaddixSessionError`, like `delete()`. Pass `allow_all=True` to update all rows.
- A profile name can be registered with `Setup` only once; a second call raises `CaddixSessionError`. Use a separate `name` per profile, and guard code that may run twice: `if 'x' not in caddix.Setup.configs: ...`
- `Setup.configs` and its profiles are read-only; `Setup()[name] = ...` raises. Register profiles only via `Setup(...)`.
- Dict keys are no longer stripped of a leading underscore (`update(values=...)`, batch rows). Only keyword arguments are (`_from=` → `from`). ([#6])
- Batch methods raise `CaddixSessionError` if a later row has a key the first row lacks; before, that value was silently dropped. Put every column into the first row (`None` is fine).
- Column lists given as a `set` raise `CaddixSessionError` (undefined order); use a list, tuple or string.
- `Setup(...)` with settings but without `databasename` raises instead of silently registering nothing. `Setup()` without arguments still works for read access.
- `PGPool` raises `CaddixSessionError` instead of `KeyError` for an unknown profile, like `DatabaseSession`.
- Removed the unused `caddix.stores` module and `caddix.utils.simple_where_builder` / `simple_query_builder`.

### Added
- `where={...}` for `select_*`, `exists`, `update`, `delete` and `values={...}` for `insert`, used verbatim, e.g. for columns like `_intern`. ([#6])
- `Setup(pre_ping=True)`: checks pooled connections with `SELECT 1` and replaces ones closed by the server. Off by default. ([#7])
- `Setup(options=...)`: server settings per profile, e.g. `'-c statement_timeout=5000'`. ([#4])
- `executemany(..., returning=True)` and `fetchall_results()` to collect `RETURNING` rows of every execution.
- SQL statements are logged at DEBUG level on the `caddix` logger; parameters only with `verbose=True`.

### Fixed
- `insert_batch()`, `update_batch()` and `upsert_batch()` with `returning` now return the rows; they always returned `[]` before.
- `insert_batch(..., returning=...)` fills missing keys with NULL like the COPY path instead of failing.
- A closed session can no longer commit or roll back a connection the pool has given to another session; calls after `close()` raise `CaddixSessionError`.
- `tabledesc()` returned duplicate rows for columns with several constraints (always on PostgreSQL 18, where NOT NULL is a constraint), and in `asdict` mode could report a primary key as `primarykey: False`. It now returns one row per column and also describes partitioned tables.
- `update_batch(update_columns='*')` with `where_columns` as a string no longer skips columns whose names are part of it (e.g. `i` for `'id'`).
- `exists()` on a missing table no longer discards uncommitted changes of the current transaction.

### Deprecated
- `DatabaseSession.__kwargs__`; it is now internal as `_strip_underscore`. See [#8] for further API cleanup planned for 2.0.

### Changed
- Exceptions live in `caddix.errors`; `caddix.CaddixError` and `caddix.base.CaddixError` still work.

### Documentation
- Clarified `max_connections` ([#1]), `ttl` ([#2]) and the pool's checks on reuse ([#3]).
- New sections on transactions, isolation level and concurrency errors ([#4]), threading ([#5]) and Windows ([#7]).
- Fixed outdated architecture docs, API signatures and a user guide example that leaked a pooled connection.

[#1]: https://github.com/MarcusGros/caddix/issues/1
[#2]: https://github.com/MarcusGros/caddix/issues/2
[#3]: https://github.com/MarcusGros/caddix/issues/3
[#4]: https://github.com/MarcusGros/caddix/issues/4
[#5]: https://github.com/MarcusGros/caddix/issues/5
[#6]: https://github.com/MarcusGros/caddix/issues/6
[#7]: https://github.com/MarcusGros/caddix/issues/7
[#8]: https://github.com/MarcusGros/caddix/issues/8

## [1.1.1] - 2026-11-24

### Added
- Optional `client_encoding` in `Setup`, e.g. to decode connection errors correctly.
- Opt-in stress tests; CI now covers Python 3.10–3.14 × PostgreSQL 16–18.

### Changed
- Clarified that `max_connections` limits idle, not active connections.
- Improved docstrings and documentation; package marked Production/Stable.

## [1.1.0] - 2026-11-21

### Breaking
- `delete()` without filters raises `CaddixSessionError`. Pass `allow_all=True` to delete all rows.
- `verbose` defaults to `False`: error messages no longer contain SQL and parameters. Set `verbose=True` or use `CaddixError.orig` and `DatabaseSession.last_query`.

### Added
- `caddix.CaddixError` and `caddix.CaddixSessionError` at top level (`caddix.base.*` still works).
- CI on GitHub Actions and PyPI Trusted Publishing.

### Changed
- More consistent error messages; user manual moved to `docs/USER_GUIDE.md`.

## [1.0.0] - 2026-11-21

- Initial release of **Caddix**, a PostgreSQL helper built on psycopg 3 (`psycopg[binary]` is installed automatically; `caddix[c]` adds `psycopg[c]`).
