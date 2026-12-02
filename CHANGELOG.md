# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.0] - Unreleased

### Breaking
- **`update()` without filters now raises.** Calling `DatabaseSession.update(table, values=...)` without any WHERE keyword arguments raises `CaddixSessionError`, as `delete()` already does. Pass `allow_all=True` to update every row on purpose. Calls with an empty `values` mapping still run no query and return `[]` or `0`.
- **Profile names can be registered only once.** Calling `Setup` again with a name that is already registered raises `CaddixSessionError`, even with identical settings. Each profile owns exactly one connection pool, so silently replacing its settings could hand out pooled connections to the old database. Use a different `name` for every profile.
- **Direct assignment to the profile registry is blocked.** `Setup()[name] = {...}` (item assignment on a `Configs` instance) now raises `CaddixSessionError` for new and existing names. Register profiles only through `Setup(...)`, which validates and builds the complete profile. Reading via `[]`, `in`, `len()` and `.get()` is unchanged.
- **`Setup.configs` is read-only.** The class-level registry is now a read-only view (`types.MappingProxyType`), and each registered profile is read-only as well. Writing to it (`Setup.configs[name] = ...`, `.pop()`, `Setup.configs[name]['dsn'] = ...`) raises `TypeError` or `AttributeError`. Reading works as before.

### Migration from 1.1.x
- Give every `Setup` call its own `name`, and make sure code paths that may run twice (module reloads, notebook cells, app factories) register each profile only once, e.g. `if 'reporting' not in caddix.Setup.configs: caddix.Setup(..., name='reporting')`.
- Replace `Setup()[name] = {...}` and any writes to `Setup.configs` with a `Setup(..., name=name)` call. To use different settings, register a new profile under a new name.
- Add `allow_all=True` to `update()` calls that intentionally have no filters.
- Replace imports of the removed helpers `caddix.utils.simple_where_builder` / `simple_query_builder` with `DatabaseSession.select_*` methods or parameterized raw SQL.

### Added
- `allow_all` parameter for `DatabaseSession.update()`.
- DEBUG logging on the `caddix` logger: every statement sent through `execute()`, `executemany()` and `insert_batch()` (COPY) is logged at DEBUG level. Parameters are included only when the profile uses `verbose=True`, so enabling DEBUG logging alone does not expose values.
- Tests for the `update()` guard, `exists()` inside transactions, DEBUG logging and duplicate profile names (90 standard tests in total). Tests register their profiles through a test-only helper that discards an earlier registration first.

### Fixed
- `exists()` on a missing table no longer rolls back the whole transaction. Inside an open transaction it now runs under a savepoint, so earlier uncommitted changes are kept.

### Changed
- `CaddixError` and `CaddixSessionError` moved to the new module `caddix.errors`. `caddix.CaddixError` and `caddix.base.CaddixError` (likewise for `CaddixSessionError`) still refer to the same classes.

### Removed
- `caddix/stores.py`, an unused module with empty global dictionaries. The real registries are `Setup.configs` and `PGPool.queues`.
- `caddix.utils.simple_where_builder()` and `caddix.utils.simple_query_builder()`. Both were internal, unused and built SQL with string formatting instead of `psycopg.sql`.

### Documentation
- Fixed the architecture and developer guides: registry locations, DSN format (libpq key/value string, not a URL), the test list, the new logging and the one-registration-per-name rule.
- API reference signatures now match the code (`execute(query, *args, **kwargs)`, `update(..., check_changes, allow_all)`, batch method parameters).
- Documented that `update_batch()` compares WHERE columns with `=`, so rows whose key is NULL are never matched.
- Updated `.caddix_agent_context.json` to the current module layout and API.

## [1.1.1] - 2026-11-24

### Added
- Optional `client_encoding` in `Setup` to help Psycopg decode connection errors when the message encoding is known. It also affects successful sessions and is unset by default.
- Opt-in stress tests for concurrent sessions, pool reuse and mixed sequential and parallel workloads. All four passed on Linux across the 15 Python 3.10–3.14 and PostgreSQL 16–18 combinations; see the developer guide for details and limitations. The CI matrix also includes these tests.

### Changed
- Clarified that `max_connections` limits retained idle connections, not simultaneous connections, and that connection errors are raised directly by Psycopg.
- Improved public API docstrings for IDE documentation, completion, and code analysis.
- Documented Linux test results for all combinations of Python 3.10–3.14 and PostgreSQL 16–18; expanded the CI matrix accordingly.
- Simplified the testing and connection-error documentation.
- Fixed two broken documentation anchors in the API reference and user guide.
- Marked the package as Production/Stable in its PyPI classifier.

## [1.1.0] - 2026-11-21

### Added
- **Top-Level Exception Exports**: All Caddix exception classes (`CaddixError`, `CaddixSessionError`) are explicitly exported and directly accessible at module level as `caddix.CaddixError` and `caddix.CaddixSessionError`.
- **Accidental Deletion Protection in `delete()`**: Calling `DatabaseSession.delete('table_name')` without WHERE filter arguments now requires `allow_all=True`. Calling without conditions and without `allow_all=True` raises a `CaddixSessionError` to prevent accidental full-table data loss.
- **CI / CD Automation**: Added GitHub Actions workflows for matrix testing against PostgreSQL 16 (Python 3.10, 3.11, 3.12, 3.13) and automated PyPI Trusted Publishing (OIDC).
- **Changelog**: Added `CHANGELOG.md` tracking project history and releases.

### Breaking
- **`delete()` without filters raises `CaddixSessionError`.** Pass `allow_all=True` to delete every row on purpose.
- **`verbose` defaults to `False`.** Error messages no longer contain SQL and parameters unless you pass `verbose=True` to `Setup`.

### Migration from 1.0.0
- Search for `.delete(` calls without keyword filters and add `allow_all=True` where a full-table delete is intended.
- If you relied on SQL and parameters in error messages, register the profile with `verbose=True`, or read `CaddixError.orig` and `DatabaseSession.last_query`.
- `caddix.base.CaddixError` and `caddix.base.CaddixSessionError` still work; the top-level names are aliases of the same classes.

### Changed
- **Streamlined Documentation & Query Guidance**: Refactored `README.md` to provide a concise overview and relocated the full User Manual to `docs/USER_GUIDE.md`. Added explicit guidance on the scope of the SQL-free SELECT API (exact equality and `IS NULL`), best practices for complex queries with parameterized Raw SQL, and a future outlook on potential query builder enhancements.
- **Default `verbose` Setting**: Changed the default value of `verbose` in `caddix.Setup` and `CaddixError` from `True` to `False`. Verbose mode is intended for developer debugging; disabling it by default prevents sensitive queries and parameters from leaking into production logs.
- **Robust Exception Handling**: Streamlined error wrapping across all session operations (including `insert_batch` via `COPY FROM STDIN`), improved informative message formatting for non-diagnostic exceptions in non-verbose mode, and added friendly `CaddixSessionError` messages for missing connection profiles.

---

## [1.0.0] - 2026-11-21

- Initial release of **Caddix** (PostgreSQL Connection Assistant built on psycopg 3).
- `psycopg[binary]>=3.1.0` is installed automatically as the core dependency; the optional `caddix[c]` extra additionally installs `psycopg[c]`.