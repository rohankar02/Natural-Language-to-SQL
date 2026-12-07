from __future__ import annotations

from dataclasses import dataclass
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


class SQLSafetyError(ValueError):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


_ALLOWED_ROOT_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)

_FORBIDDEN_NODE_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Commit,
    exp.Rollback,
    exp.Transaction,
    exp.Grant,
    exp.Merge,
    exp.Copy,
    exp.LoadData,
    exp.Set,
    exp.Use,
    exp.Lock,
    exp.Into,
)

_FORBIDDEN_FUNCTIONS = {
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "dblink",
    "dblink_exec",
    "dblink_connect",
    "lo_import",
    "lo_export",
    "lo_unlink",
    "inet_server_addr",
    "inet_client_addr",
    "current_setting",
    "set_config",
    "query_to_xml",
}

_FORBIDDEN_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}


@dataclass(frozen=True)
class SafetyCheckResult:
    validated_sql: str
    referenced_tables: tuple[str, ...]
    limit_applied: int


def validate_and_sanitize_sql(
    raw_sql: str,
    *,
    dialect: str = "postgres",
    allowed_tables: set[str] | None = None,
    max_rows: int = 500,
) -> SafetyCheckResult:
    if not raw_sql or not raw_sql.strip():
        raise SQLSafetyError("Empty SQL query is not allowed.")

    try:
        parsed_statements = sqlglot.parse(raw_sql, read=dialect)
    except ParseError as exc:
        raise SQLSafetyError(f"Failed to parse SQL: {exc}", retryable=True) from exc

    statements = [stmt for stmt in parsed_statements if stmt is not None]
    if len(statements) != 1:
        raise SQLSafetyError(
            f"Expected exactly 1 SQL statement, found {len(statements)}."
        )

    tree = statements[0]

    if not isinstance(tree, _ALLOWED_ROOT_TYPES):
        raise SQLSafetyError(
            f"Only SELECT queries are allowed; got {type(tree).__name__}."
        )

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            raise SQLSafetyError(
                f"Forbidden SQL construct detected: {type(node).__name__}."
            )

        if isinstance(node, exp.Anonymous):
            fn_name = (node.name or "").lower()
            if fn_name in _FORBIDDEN_FUNCTIONS:
                raise SQLSafetyError(f"Forbidden function call: {fn_name}.")

        if isinstance(node, exp.Func):
            fn_name = node.sql_name().lower()
            if fn_name in _FORBIDDEN_FUNCTIONS:
                raise SQLSafetyError(f"Forbidden function call: {fn_name}.")

    cte_names = {
        cte.alias_or_name.lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }

    referenced_tables: list[str] = []
    normalized_allowed = (
        {t.lower() for t in allowed_tables} if allowed_tables is not None else None
    )

    for table in tree.find_all(exp.Table):
        schema_name = (table.db or "").lower()
        table_name = (table.name or "").lower()

        if schema_name in _FORBIDDEN_SCHEMAS:
            raise SQLSafetyError(
                f"Access to system schema '{schema_name}' is forbidden."
            )

        if table_name in cte_names or not table_name:
            continue

        if table_name not in referenced_tables:
            referenced_tables.append(table_name)

        if normalized_allowed is not None and table_name not in normalized_allowed:
            raise SQLSafetyError(
                f"Table '{table_name}' is not in the allowed analytics schema.",
                retryable=True,
            )

    limit_applied = _enforce_limit(tree, max_rows=max_rows)
    sanitized_sql = tree.sql(dialect=dialect)

    return SafetyCheckResult(
        validated_sql=sanitized_sql,
        referenced_tables=tuple(referenced_tables),
        limit_applied=limit_applied,
    )


def _enforce_limit(tree: exp.Expression, *, max_rows: int) -> int:
    existing_limit = tree.args.get("limit")
    if isinstance(existing_limit, exp.Limit) and existing_limit.expression:
        literal = existing_limit.expression
        if isinstance(literal, exp.Literal) and literal.is_int:
            requested = int(literal.this)
            if 0 < requested <= max_rows:
                return requested
            clamped = max(1, min(requested, max_rows))
            tree.set("limit", exp.Limit(expression=exp.Literal.number(clamped)))
            return clamped

    tree.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
    return max_rows
