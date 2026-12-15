import logging
import os
from typing import Any, Sequence

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row, scalar_row, tuple_row
from .config import Configs
from .errors import CaddixError, CaddixSessionError
from .pool import PGPool
from .utils import (
    build_select_query,
    build_insert_query,
    build_update_query,
    build_delete_query,
    build_update_batch_query,
    build_upsert_batch_query,
    build_call_func_query,
    build_call_proc_query,
    _sql_table,
    _sql_returning,
    split_names,
)

log = logging.getLogger('caddix')


class DatabaseSession:
    """Manage a pooled PostgreSQL connection and its cursor.

    The context manager closes the session on exit, even on an exception; it
    does not commit automatically. Commit explicitly to preserve changes.
    Query helpers use the configured row factory unless otherwise documented.
    Keyword column and parameter names with exactly one leading underscore
    have that underscore removed (``_from`` -> ``from``); double-leading
    underscores are unchanged. Dictionaries (``values=``, ``where=`` and batch
    rows) are always used verbatim, so ``{'_intern': 1}`` addresses the column
    ``_intern``.

    :param configname: Registered configuration name; defaults to ``default``.
    :param cursor_factory: Optional truthy psycopg row factory override.
    :raises CaddixSessionError: If the configuration is not registered.
    :ivar con: Pooled psycopg connection.
    :ivar cur: Cursor used by this session.
    :ivar cursor_factory: Selected row factory.
    :ivar last_query: Last query recorded by execute/executemany or a failed
        COPY, initially None; successful COPY does not update it.
    """

    def __init__(self, configname='default', cursor_factory=None):
        self.configname = configname
        if configname not in Configs.configs:
            raise CaddixSessionError(
                f"Database configuration '{configname}' not found. Please register it via caddix.Setup(...) first."
            )
        self.cnf = Configs.configs[configname]

        self.cursor_factory = self.cnf['default_rowfactory']
        if cursor_factory:
            self.cursor_factory = cursor_factory

        self._pid = os.getpid()
        self.pool = PGPool(configname)
        self.con = self.pool.con
        self.cur = self.con.cursor()
        self.cur.row_factory = self.cursor_factory
        self.last_query: str | None = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def close(self):
        """Close the cursor, roll back the open connection and release it.

        Psycopg errors during cursor close or rollback are suppressed. Repeated
        calls do nothing. Afterwards the session no longer references the
        connection, because the pool may hand it to another session; further
        use raises ``CaddixSessionError``. In a process forked from the one that
        opened the session nothing is rolled back; only the inherited handle is dropped.
        """
        # Opened in another process (before a fork): never talk to the server from here
        foreign = getattr(self, '_pid', None) != os.getpid()
        if hasattr(self, 'cur') and self.cur is not None and not self.cur.closed and not foreign:
            try:
                self.cur.close()
            except psycopg.Error:
                pass
        if hasattr(self, 'con') and self.con is not None:
            try:
                if not self.con.closed and not foreign:
                    self.con.rollback()
            except psycopg.Error:
                pass
            if hasattr(self, 'pool') and self.pool is not None:
                self.pool.release(self.con, self.pool.expire)
                self.pool = None
            self.con = None

    def _require_open(self):
        if getattr(self, 'con', None) is None:
            raise CaddixSessionError('The session is closed; open a new DatabaseSession.')
        if self._pid != os.getpid():
            raise CaddixSessionError(
                'The session was opened in another process (before a fork) and cannot be used here; '
                'open a new DatabaseSession in this process.'
            )

    @staticmethod
    def _strip_underscore(kwargs):
        """Remove exactly one leading underscore from keyword names (``_from`` -> ``from``).

        Names starting with ``__`` are unchanged. Used only for keyword arguments.
        """
        if not kwargs:
            return {}
        return {
            (k[1:] if k.startswith('_') and len(k) > 1 and not k.startswith('__') else k): v
            for k, v in kwargs.items()
        }

    # Former name, kept for compatibility (planned removal: issue #8)
    __kwargs__ = _strip_underscore

    @staticmethod
    def _batch_rows(values):
        """Copy batch rows and take the columns from the first row.

        :raises CaddixSessionError: If a later row has a key the first row lacks,
            which would otherwise be dropped silently.
        """
        rows = [dict(v) for v in values]
        columns = list(rows[0])
        known = set(columns)
        for index, row in enumerate(rows[1:], start=1):
            extra = [key for key in row if key not in known]
            if extra:
                raise CaddixSessionError(
                    f"Row {index} has keys missing from the first row: {extra}. "
                    f"Columns are taken from the first row; add these keys there (None is allowed)."
                )
        return rows, columns

    def commit(self):
        """Commit the connection's current transaction; psycopg errors propagate.

        :raises CaddixSessionError: If the session is closed.
        """
        self._require_open()
        self.con.commit()

    def rollback(self):
        """Roll back the connection's current transaction; psycopg errors propagate.

        :raises CaddixSessionError: If the session is closed.
        """
        self._require_open()
        self.con.rollback()

    def execute(self, query, *args, **kwargs):
        """Execute a psycopg query without fetching or committing.

        :param query: SQL string or psycopg composable.
        :param args: Positional parameters; a single tuple, list or dict is
            passed directly, otherwise the positional arguments form a tuple.
        :param kwargs: Named parameters, used only when no args are supplied.
        :raises CaddixError: If psycopg execution fails; ``orig`` is retained.
        :raises CaddixSessionError: If the session is closed.
        :returns: None. ``last_query`` is updated before execution.
        """
        self._require_open()
        self.last_query = str(query)
        if args:
            params = args[0] if len(args) == 1 and isinstance(args[0], (tuple, list, dict)) else args
        else:
            params = self._strip_underscore(kwargs) or None
        self._log_query(params)
        try:
            if params is None:
                self.cur.execute(query)
            else:
                self.cur.execute(query, params)
        except psycopg.Error as e:
            raise CaddixError(e, self.last_query, params, verbose=self.cnf.get('verbose', False)) from None

    def executemany(self, query, values, returning: bool = False):
        """Execute a query for each parameter set, without fetching or committing.

        :param query: SQL string or psycopg composable.
        :param values: Parameter sets passed unchanged to psycopg.
        :param returning: Keep the result of every execution (for statements
            with RETURNING); read them with ``fetchall_results()``.
        :raises CaddixError: If psycopg execution fails.
        :raises CaddixSessionError: If the session is closed.
        :returns: None. ``last_query`` is updated before execution.
        """
        self._require_open()
        self.last_query = str(query)
        verbose = self.cnf.get('verbose', False)
        self._log_query(values)
        try:
            self.cur.executemany(query, values, returning=returning)
        except psycopg.Error as e:
            raise CaddixError(e, self.last_query, values, verbose=verbose) from None

    def _log_query(self, params):
        """Log ``last_query`` at DEBUG level; parameters only when ``verbose`` is set."""
        if not log.isEnabledFor(logging.DEBUG):
            return
        if self.cnf.get('verbose', False):
            log.debug('SQL: %s | params: %r', self.last_query, params)
        else:
            log.debug('SQL: %s', self.last_query)

    # ===== fetch from cursor after executing =====

    def fetchone(self):
        """Fetch the next row, or None if exhausted or no result is available."""
        self._require_open()
        if not self.cur.description:
            return None
        return self.cur.fetchone()

    def fetchall(self):
        """Fetch all remaining rows, or an empty list if there is no result."""
        self._require_open()
        if not self.cur.description:
            return []
        return self.cur.fetchall()

    def fetchall_results(self):
        """Fetch the rows of all result sets, e.g. after ``executemany(..., returning=True)``.

        Result sets without rows contribute nothing; returns [] if there is no result.
        """
        self._require_open()
        rows = []
        while True:
            if self.cur.description:
                rows.extend(self.cur.fetchall())
            if not self.cur.nextset():
                return rows

    def fetchmany(self, size):
        """Fetch up to ``size`` remaining rows, or [] if there is no result."""
        self._require_open()
        if not self.cur.description:
            return []
        return self.cur.fetchmany(size)

    def fetchscalar(self):
        """Fetch the first column of the next row, or None if unavailable.

        Temporarily uses psycopg's scalar row factory and restores the previous
        factory even if fetching fails. SQL NULL also yields None.
        """
        self._require_open()
        if not self.cur.description:
            return None
        factory = self.cur.row_factory
        try:
            self.cur.row_factory = scalar_row
            return self.fetchone()
        finally:
            self.cur.row_factory = factory

    def fetchlist(self):
        """Fetch the first column of remaining rows as a list, or [].

        Temporarily uses tuple rows and restores the previous row factory.
        """
        self._require_open()
        if not self.cur.description:
            return []
        factory = self.cur.row_factory
        try:
            self.cur.row_factory = tuple_row
            res = self.fetchall()
            return [v[0] for v in res] if res else []
        finally:
            self.cur.row_factory = factory

    def fetchdict(self):
        """Fetch remaining two-column rows into a dict, or {}.

        Later duplicate keys overwrite earlier ones. Rows must unpack into two
        values and keys must be hashable. The previous row factory is restored.
        """
        self._require_open()
        if not self.cur.description:
            return {}
        factory = self.cur.row_factory
        try:
            self.cur.row_factory = tuple_row
            res = self.fetchall()
            return {k: v for k, v in res} if res else {}
        finally:
            self.cur.row_factory = factory

    # ===== execute and return fetched row/s =====

    def execute_fetchone(self, query, *args, **kwargs):
        """Execute with ``execute`` arguments, then return ``fetchone()``."""
        self.execute(query, *args, **kwargs)
        return self.fetchone()

    def execute_fetchall(self, query, *args, **kwargs):
        """Execute with ``execute`` arguments, then return ``fetchall()``."""
        self.execute(query, *args, **kwargs)
        return self.fetchall()

    def execute_fetchmany(self, query, size, *args, **kwargs):
        """Execute with ``execute`` arguments, then return ``fetchmany(size)``."""
        self.execute(query, *args, **kwargs)
        return self.fetchmany(size)

    def execute_fetchscalar(self, query, *args, **kwargs):
        """Execute with ``execute`` arguments, then return ``fetchscalar()``."""
        self.execute(query, *args, **kwargs)
        return self.fetchscalar()

    def execute_fetchdict(self, query, *args, **kwargs):
        """Execute with ``execute`` arguments, then return ``fetchdict()``."""
        self.execute(query, *args, **kwargs)
        return self.fetchdict()

    def execute_fetchlist(self, query, *args, **kwargs):
        """Execute with ``execute`` arguments, then return ``fetchlist()``."""
        self.execute(query, *args, **kwargs)
        return self.fetchlist()

    def _merge_columns(self, mapping, kwargs, argname):
        """Combine a verbatim ``mapping`` with underscore-stripped keyword arguments.

        :raises CaddixSessionError: If a column is given in both forms.
        """
        merged = self._strip_underscore(kwargs)
        if mapping:
            for col, val in mapping.items():
                if col in merged:
                    raise CaddixSessionError(
                        f'Column "{col}" is given both in {argname}= and as a keyword argument'
                    )
                merged[col] = val
        return merged

    def _execute_select(self, tablename: str, columns: Sequence[str] | str = ('*',), where=None, **kwargs):
        filters = self._merge_columns(where, kwargs, 'where')
        query, params = build_select_query(self.con, tablename, columns, **filters)
        self.execute(query, params)

    def select_all(self, tablename: str, columns: Sequence[str] | str = ('*',), where: dict[str, Any] | None = None,
                   **kwargs):
        """Select and fetch all matching rows from ``tablename``.

        :param columns: Column names, a comma-separated string, or ``*``.
        :param where: Equality filters used verbatim (no underscore stripping);
            combined with ``kwargs``. A column in both raises CaddixSessionError.
        :param kwargs: ANDed equality filters; None means IS NULL. No filters
            selects all rows. See the class docstring for underscore handling.
        :returns: Remaining rows as a list, using the configured row factory.
        :raises CaddixError: If query execution fails.
        """
        self._execute_select(tablename, columns, where, **kwargs)
        return self.fetchall()

    def select_one(self, tablename: str, columns: Sequence[str] | str = ('*',), where: dict[str, Any] | None = None,
                   **kwargs):
        """Select as in ``select_all`` and fetch one row, or None.

        No ordering or SQL LIMIT is added.
        """
        self._execute_select(tablename, columns, where, **kwargs)
        return self.fetchone()

    def select_scalar(self, tablename: str, column: str, where: dict[str, Any] | None = None, **kwargs):
        """Select ``column`` with ``select_all`` filters; return its first value or None."""
        self._execute_select(tablename, [column], where, **kwargs)
        return self.fetchscalar()

    def select_many(self, tablename: str, size: int, columns: Sequence[str] | str = ('*',),
                    where: dict[str, Any] | None = None, **kwargs):
        """Select as in ``select_all`` and fetch up to ``size`` rows.

        :raises CaddixSessionError: If size is None or not positive.
        No SQL LIMIT or ordering is added.
        """
        if size is None or size <= 0:
            raise CaddixSessionError('select_many() requires size > 0')
        self._execute_select(tablename, columns, where, **kwargs)
        return self.fetchmany(size)

    def select_list(self, tablename: str, column: str, where: dict[str, Any] | None = None, **kwargs):
        """Select ``column`` with ``select_all`` filters and return its values as a list."""
        self._execute_select(tablename, [column], where, **kwargs)
        return self.fetchlist()

    def select_dict(self, tablename: str, column_key: str, column_value: str, where: dict[str, Any] | None = None,
                    **kwargs):
        """Select two columns with ``select_all`` filters and return a dict.

        Duplicate keys overwrite earlier values; keys must be hashable.
        """
        self._execute_select(tablename, [column_key, column_value], where, **kwargs)
        return self.fetchdict()

    # ===== for easy data-manipulation =====

    def insert(self, tablename: str, returning=None, values: dict[str, Any] | None = None, **kwargs):
        """Insert one row from column values.

        :param tablename: Table name, optionally schema-qualified.
        :param returning: Column names or ``*`` for RETURNING; falsy disables it.
        :param values: Column values used verbatim (no underscore stripping);
            combined with ``kwargs``.
        :param kwargs: Column values; see class docstring for underscore handling.
        :returns: One returned row if requested, otherwise None.
        :raises CaddixSessionError: If a column is given in ``values`` and as keyword.
        :raises CaddixError: If execution fails. No commit is performed.
        """
        columns = self._merge_columns(values, kwargs, 'values')
        query, safe_params = build_insert_query(self.con, tablename, columns, returning=returning)
        self.execute(query, safe_params)
        if returning:
            return self.fetchone()
        return None

    def update(self, tablename: str, values: dict[str, Any] | None = None, returning=None, check_changes: bool = False,
               allow_all: bool = False, where: dict[str, Any] | None = None, **kwargs):
        """Update rows using ``values`` and equality filters.

        None filter values mean IS NULL. Updating without filters requires
        ``allow_all=True``. With ``check_changes``, only rows distinct from at
        least one supplied value are updated. ``returning`` selects returned
        columns.

        :param values: Columns to set, used verbatim (no underscore stripping).
        :param where: Equality filters used verbatim; combined with ``kwargs``.
        :param allow_all: Permit updating every row when no filters are given.
        :returns: Returned rows when requested, otherwise None; if ``values``
            is empty, no query runs and [] or 0 is returned respectively.
        :raises CaddixSessionError: If no filters are given and allow_all is false.
        :raises CaddixError: If execution fails. No commit is performed.
        """
        filters = self._merge_columns(where, kwargs, 'where')
        values = {} if values is None else dict(values)
        query, safe_params, has_set = build_update_query(
            self.con, tablename, values, returning=returning, check_changes=check_changes, **filters
        )
        if not has_set:
            return [] if returning else 0
        if not filters and not allow_all:
            raise CaddixSessionError(
                f"Updating all rows in '{tablename}' without WHERE conditions is disabled by default. "
                f"Pass allow_all=True to confirm a full table update."
            )

        self.execute(query, safe_params)
        if returning:
            return self.fetchall()
        return None

    def delete(self, tablename: str, returning=None, allow_all: bool = False, where: dict[str, Any] | None = None,
               **kwargs):
        """Delete rows matching equality filters (None means IS NULL).

        :param returning: Column names or ``*`` to fetch deleted rows.
        :param where: Equality filters used verbatim; combined with ``kwargs``.
        :param allow_all: Permit deletion without filters when true.
        :returns: Returned rows if requested, otherwise None; does not commit.
        :raises CaddixSessionError: If no filters are given and allow_all is false.
        :raises CaddixError: If execution fails.
        """
        filters = self._merge_columns(where, kwargs, 'where')
        if not filters and not allow_all:
            raise CaddixSessionError(
                f"Deleting all rows from '{tablename}' without WHERE conditions is disabled by default. "
                f"Pass allow_all=True to confirm full table deletion."
            )
        query, safe_params = build_delete_query(self.con, tablename, returning=returning, **filters)
        self.execute(query, safe_params)
        if returning:
            return self.fetchall()
        return None

    # ===== for easy bulk data-manipulation =====

    def insert_batch(self, tablename, values, returning=None):
        """Insert mappings from ``values`` using first-row keys as columns.

        Mapping keys are used verbatim as column names (no underscore stripping).

        Without ``returning``, COPY is used; missing keys become None. A key
        that the first row lacks raises CaddixSessionError instead of being dropped. With ``returning``, one INSERT per row is executed and
        the returned rows of all of them are collected (same key handling).
        :returns: 0 for empty input, COPY rowcount without returning, otherwise
            the returned rows in input order. No commit is performed.
        :raises CaddixError: If COPY or execution raises a psycopg error.
        """
        if not values:
            return 0
        self._require_open()

        clean_values, columns = self._batch_rows(values)

        ret_sql = _sql_returning(returning)
        if not ret_sql:
            sql_copy = sql.SQL("COPY {table} ({cols}) FROM STDIN").format(
                table=_sql_table(tablename),
                cols=sql.SQL(", ").join(map(sql.Identifier, columns))
            )

            if log.isEnabledFor(logging.DEBUG):
                log.debug('COPY: %s (%d rows)', sql_copy.as_string(self.con), len(clean_values))
            try:
                with self.cur.copy(sql_copy) as copy:
                    for row in clean_values:
                        copy.write_row([row.get(col) for col in columns])
            except psycopg.Error as e:
                self.last_query = str(sql_copy)
                verbose = self.cnf.get('verbose', False)
                raise CaddixError(e, self.last_query, values, verbose=verbose) from None

            return self.cur.rowcount

        columns_sql = sql.SQL(', ').join(map(sql.Identifier, columns))
        placeholders_sql = sql.SQL(', ').join(map(lambda c: sql.SQL("%({})s").format(sql.SQL(c)), columns))

        query = sql.SQL("INSERT INTO {table} ({cols}) VALUES ({vals})").format(
            table=_sql_table(tablename),
            cols=columns_sql,
            vals=placeholders_sql
        )

        query += sql.SQL(" RETURNING ") + ret_sql

        # Same row shape as the COPY path: missing keys become NULL
        rows = [{col: row.get(col) for col in columns} for row in clean_values]
        self.executemany(query, rows, returning=True)
        return self.fetchall_results()

    def update_batch(self, tablename, values, update_columns, where_columns, returning=None, check_changes: bool = False):
        """Execute an update for each mapping in ``values`` (keys used verbatim).

        Column arguments accept sequences or comma-separated strings;
        ``update_columns='*'`` derives columns from the first row excluding
        ``where_columns``. WHERE comparisons use SQL equality, including for
        None. ``check_changes`` adds IS DISTINCT FROM checks.

        :returns: 0 for empty input, otherwise the number of updated rows or,
            with ``returning``, the returned rows of all updates. No commit is performed.
        :raises CaddixSessionError: If a specified column is absent from the first row.
        :raises CaddixError: If execution fails.
        """
        if not values:
            return 0

        clean_values, columns = self._batch_rows(values)

        target_where_columns = split_names(where_columns, 'where_columns')
        target_update_columns = split_names(update_columns, 'update_columns')
        if target_update_columns == ['*']:
            target_update_columns = [col for col in columns if col not in target_where_columns]

        for col in target_update_columns + target_where_columns:
            if col not in columns:
                raise CaddixSessionError(f'Column "{col}" not found in values')

        query = build_update_batch_query(
            self.con, tablename, target_update_columns, target_where_columns, returning=returning, check_changes=check_changes
        )

        if returning:
            self.executemany(query, clean_values, returning=True)
            return self.fetchall_results()
        self.executemany(query, clean_values)
        return self.cur.rowcount

    def upsert_batch(self, tablename, values, conflict_columns=None, update_columns='*', returning=None, conflict_target=None, check_changes: bool = False):
        """Execute INSERT ON CONFLICT for each mapping in ``values`` (keys used verbatim).

        Columns come from the first row. ``conflict_target`` is a fallback for
        ``conflict_columns`` when the latter is None. Column lists may be
        sequences or comma-separated strings. ``update_columns='*'`` updates
        non-conflict columns; None, '' or [] selects DO NOTHING. With
        ``check_changes``, updates require a distinct value.

        :returns: 0 for empty input, otherwise the number of inserted or updated
            rows or, with ``returning``, the returned rows of all statements
            (rows skipped by DO NOTHING or ``check_changes`` return nothing).
            No commit is performed.
        :raises CaddixSessionError: If conflict columns are missing for nonempty input.
        :raises CaddixError: If execution fails.
        """
        if not values:
            return 0

        if conflict_columns is None and conflict_target is not None:
            conflict_columns = conflict_target

        if conflict_columns is None:
            raise CaddixSessionError('conflict_columns is required for upsert_batch')

        clean_values, columns = self._batch_rows(values)
        target_conflict_columns = split_names(conflict_columns, 'conflict_columns')

        query = build_upsert_batch_query(
            self.con, tablename, columns, target_conflict_columns, update_columns=update_columns, returning=returning, check_changes=check_changes
        )

        if returning:
            self.executemany(query, clean_values, returning=True)
            return self.fetchall_results()
        self.executemany(query, clean_values)
        return self.cur.rowcount

    # ===== function & procedure execution =====

    def call_func(self, funcname: str, *args, **kwargs):
        """Call ``funcname`` via SELECT * FROM and fetch all rows.

        Positional and keyword arguments become positional and named PostgreSQL
        arguments, respectively; keyword names follow class underscore rules.
        :raises CaddixError: If execution fails. No commit is performed.
        """
        return self.func_all(funcname, *args, **kwargs)

    def call_function(self, funcname: str, *args, **kwargs):
        """Alias for ``call_func`` with the same arguments and result."""
        return self.call_func(funcname, *args, **kwargs)

    def _execute_func(self, funcname: str, as_table: bool, *args, **kwargs):
        kwargs = self._strip_underscore(kwargs)
        query, params = build_call_func_query(self.con, funcname, as_table, *args, **kwargs)
        self.execute(query, **params)

    def func_all(self, funcname: str, *args, **kwargs):
        """Call as in ``call_func`` and return all rows via ``fetchall``."""
        self._execute_func(funcname, True, *args, **kwargs)
        return self.fetchall()

    def func_one(self, funcname: str, *args, **kwargs):
        """Call as in ``call_func`` and return the first row, or None."""
        self._execute_func(funcname, True, *args, **kwargs)
        return self.fetchone()

    def func_scalar(self, funcname: str, *args, **kwargs):
        """Call via SELECT funcname(...) and return its first scalar value or None.

        Arguments are handled as in ``call_func``.
        """
        self._execute_func(funcname, False, *args, **kwargs)
        return self.fetchscalar()

    def func_many(self, funcname: str, size: int, *args, **kwargs):
        """Call as in ``call_func`` and fetch up to ``size`` rows.

        :raises CaddixSessionError: If size is None or not positive.
        """
        if size is None or size <= 0:
            raise CaddixSessionError('func_many() requires size > 0')
        self._execute_func(funcname, True, *args, **kwargs)
        return self.fetchmany(size)

    def func_list(self, funcname: str, *args, **kwargs):
        """Call as in ``call_func`` and return the first column as a list."""
        self._execute_func(funcname, True, *args, **kwargs)
        return self.fetchlist()

    def func_dict(self, funcname: str, *args, **kwargs):
        """Call as in ``call_func`` and convert two-column rows using ``fetchdict``."""
        self._execute_func(funcname, True, *args, **kwargs)
        return self.fetchdict()

    def call_proc(self, procname: str, *args, **kwargs):
        """Execute CALL for ``procname`` with arguments as in ``call_func``.

        :returns: The first result row if the cursor has a description,
            otherwise None. No commit is performed.
        :raises CaddixError: If execution fails.
        """
        kwargs = self._strip_underscore(kwargs)
        query, params = build_call_proc_query(self.con, procname, *args, **kwargs)
        self.execute(query, **params)
        if self.cur.description:
            return self.fetchone()
        return None

    def call_procedure(self, procname: str, *args, **kwargs):
        """Alias for ``call_proc`` with the same arguments and result."""
        return self.call_proc(procname, *args, **kwargs)

    # ===== introspection =====

    def exists(self, tablename: str, where: dict[str, Any] | None = None, **kwargs) -> bool:
        """Return whether a row matches the ``select_all`` equality filters.

        An undefined table returns False. Inside an open transaction the check
        runs under a savepoint, so a missing table does not discard earlier
        uncommitted changes. Other execution errors propagate as ``CaddixError``;
        after a failed statement the transaction is aborted and ``exists()``
        raises like every other query until ``rollback()`` is called.
        """
        self._require_open()
        in_txn = self.con.info.transaction_status == TransactionStatus.INTRANS
        if in_txn:
            self._savepoint_command("SAVEPOINT caddix_exists")
        try:
            self._execute_select(tablename, ('*',), where, **kwargs)
            found = self.fetchone() is not None
        except CaddixError as e:
            if isinstance(getattr(e, 'orig', None), psycopg.errors.UndefinedTable):
                try:
                    if in_txn:
                        self.con.execute("ROLLBACK TO SAVEPOINT caddix_exists")
                        self.con.execute("RELEASE SAVEPOINT caddix_exists")
                    elif not self.con.closed and self.con.info.transaction_status != TransactionStatus.IDLE:
                        self.con.rollback()
                except psycopg.Error:
                    pass
                return False
            raise
        if in_txn:
            self._savepoint_command("RELEASE SAVEPOINT caddix_exists")
        return found

    def _savepoint_command(self, command: str):
        try:
            self.con.execute(command)
        except psycopg.Error as e:
            raise CaddixError(e, command, None, verbose=self.cnf.get('verbose', False)) from None

    def tabledesc(self, tablename, asdict=False):
        """Read PostgreSQL catalog metadata for an ordinary table's columns.

        :param tablename: A schema-qualified name, or an unqualified public name.
        :param asdict: Return metadata keyed by column name instead of rows.
        :returns: Dict rows with name, type, length, notnull, primarykey,
            uniquekey, foreignkey and default; or a dict keyed by name with
            those fields except name. Exactly one row per column, in column
            order; dropped columns are excluded. A missing table yields [] or {}.
        :raises CaddixError: If the catalog query fails.
        """
        factory = self.cur.row_factory
        try:
            self.cur.row_factory = dict_row
            self.execute("""
                SELECT f.attname                                          AS name,
                       pg_catalog.format_type(f.atttypid, f.atttypmod)    AS type,
                       CASE WHEN f.attlen > -1 THEN f.attlen END          AS length,
                       f.attnotnull                                       AS notnull,
                       EXISTS (SELECT 1 FROM pg_catalog.pg_constraint p
                               WHERE p.conrelid = c.oid AND p.contype = 'p'
                                 AND f.attnum = ANY (p.conkey))           AS primarykey,
                       EXISTS (SELECT 1 FROM pg_catalog.pg_constraint p
                               WHERE p.conrelid = c.oid AND p.contype = 'u'
                                 AND f.attnum = ANY (p.conkey))           AS uniquekey,
                       EXISTS (SELECT 1 FROM pg_catalog.pg_constraint p
                               WHERE p.conrelid = c.oid AND p.contype = 'f'
                                 AND f.attnum = ANY (p.conkey))           AS foreignkey,
                       pg_catalog.pg_get_expr(d.adbin, d.adrelid)         AS default
                FROM pg_catalog.pg_attribute f
                     JOIN pg_catalog.pg_class c ON c.oid = f.attrelid
                     JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                     LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = c.oid AND d.adnum = f.attnum
                WHERE c.relkind IN ('r', 'p')
                  AND n.nspname || '.' || c.relname IN ('public.' || %(tablename)s, %(tablename)s)
                  AND f.attnum > 0
                  AND NOT f.attisdropped
                ORDER BY f.attnum
                """, tablename=tablename)
            rows = self.fetchall()
        finally:
            self.cur.row_factory = factory

        if asdict:
            return {
                row['name']: {
                    k: row[k] for k in ('type', 'length', 'notnull', 'primarykey', 'uniquekey', 'foreignkey', 'default')
                }
                for row in rows or []
            }
        return rows
