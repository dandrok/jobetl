"""PostgreSQL connection helpers and schema isolation for the JobETL agent."""

from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from jobetl_agent.config import validate_pg_identifier


def open_connection(
    database_url: str,
    *,
    schema: str = "langgraph",
    autocommit: bool = False,
) -> psycopg.Connection[dict[str, Any]]:
    """Open a psycopg connection scoped to `<schema>,public` search_path.

    Python `langgraph-checkpoint-postgres` 3.3.0 executes unqualified DDL/DML for its
    checkpoint tables, so setting `search_path` isolates checkpoints in `<schema>` while
    keeping `public.jobs` reachable.
    """
    safe_schema = validate_pg_identifier(schema)
    return psycopg.connect(
        database_url,
        autocommit=autocommit,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={safe_schema},public",
    )


def ensure_langgraph_schema(database_url: str, schema: str = "langgraph") -> None:
    """Create the dedicated LangGraph checkpoint schema if it does not exist yet."""
    safe_schema = validate_pg_identifier(schema)
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(safe_schema)))


def fetch_jobs_status_counts(database_url: str) -> dict[str, int]:
    """Return job counts grouped by status from `public.jobs`."""
    with open_connection(database_url) as conn:
        rows = conn.execute(
            "SELECT status, count(*)::int AS total "
            "FROM public.jobs GROUP BY status ORDER BY total DESC"
        ).fetchall()
    return {str(row["status"]): int(row["total"]) for row in rows}
