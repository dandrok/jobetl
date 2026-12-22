"""Read-only queries over the pipeline's `public.jobs` table."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from jobetl_agent.db import open_connection

ALLOWED_PROFILES = frozenset({"software", "ai"})
DEFAULT_LIMIT = 10
MAX_LIMIT = 25

SLIM_COLUMNS = (
    "external_id",
    "source",
    "url",
    "title",
    "company",
    "salary_text",
    "location",
    "match_score",
    "match_reason",
    "summary",
    "profile",
    "status",
    "is_applied",
    "is_not_interested",
    "posted_at",
)

DETAIL_COLUMNS = (
    *SLIM_COLUMNS,
    "offer_markdown",
    "created_at",
    "updated_at",
    "applied_at",
)


@dataclass(frozen=True)
class JobFilters:
    profile: str | None = None
    min_score: float | None = None
    max_score: float | None = None
    status: str | None = None
    applied: bool | None = None
    not_interested: bool | None = None
    source: str | None = None
    company: str | None = None
    text: str | None = None
    limit: int = DEFAULT_LIMIT

    def __post_init__(self) -> None:
        if self.profile is not None and self.profile not in ALLOWED_PROFILES:
            raise ValueError(f"Unknown profile: {self.profile!r}")
        for name, value in (("min_score", self.min_score), ("max_score", self.max_score)):
            if value is not None and not (0 <= value <= 1):
                raise ValueError(f"{name} must be between 0 and 1")
        if (
            self.min_score is not None
            and self.max_score is not None
            and self.min_score > self.max_score
        ):
            raise ValueError("min_score cannot be greater than max_score")
        clamped = max(1, min(MAX_LIMIT, int(self.limit)))
        object.__setattr__(self, "limit", clamped)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    serialized: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, (datetime, date)):
            serialized[key] = value.isoformat()
        else:
            serialized[key] = value
    return serialized


def _build_where(active: JobFilters) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if active.profile is not None:
        clauses.append("profile = %s")
        params.append(active.profile)
    if active.min_score is not None:
        clauses.append("match_score >= %s")
        params.append(active.min_score)
    if active.max_score is not None:
        clauses.append("match_score <= %s")
        params.append(active.max_score)
    if active.status is not None:
        clauses.append("status = %s")
        params.append(active.status)
    if active.applied is not None:
        clauses.append("is_applied = %s")
        params.append(active.applied)
    if active.not_interested is not None:
        clauses.append("is_not_interested = %s")
        params.append(active.not_interested)
    if active.source is not None:
        clauses.append("lower(source) = lower(%s)")
        params.append(active.source)
    if active.company is not None:
        clauses.append("company ILIKE %s ESCAPE '\\'")
        params.append(f"%{_escape_like(active.company)}%")
    if active.text is not None:
        pattern = f"%{_escape_like(active.text)}%"
        clauses.append(
            "(title ILIKE %s ESCAPE '\\' OR company ILIKE %s ESCAPE '\\' "
            "OR COALESCE(summary, '') ILIKE %s ESCAPE '\\' "
            "OR COALESCE(offer_markdown, '') ILIKE %s ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern, pattern])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params


def search_jobs(database_url: str, filters: JobFilters | None = None) -> list[dict[str, Any]]:
    """Return slim job rows matching filters, best matches first."""
    active = filters or JobFilters()
    where, params = _build_where(active)
    query = (
        f"SELECT {', '.join(SLIM_COLUMNS)} FROM public.jobs{where} "
        "ORDER BY match_score DESC NULLS LAST, posted_at DESC NULLS LAST, created_at DESC "
        "LIMIT %s"
    )
    params.append(active.limit)

    with open_connection(database_url, autocommit=True) as conn:
        rows = conn.execute(query, params).fetchall()
    return [_serialize_row(dict(row)) for row in rows]


def count_jobs(database_url: str, filters: JobFilters | None = None) -> int:
    """Return the exact number of jobs matching filters (limit is ignored)."""
    active = filters or JobFilters()
    where, params = _build_where(active)
    query = f"SELECT count(*) AS total FROM public.jobs{where}"
    with open_connection(database_url, autocommit=True) as conn:
        row = conn.execute(query, params).fetchone()
    return int(row["total"]) if row is not None else 0


def get_job(database_url: str, external_id: str) -> dict[str, Any] | None:
    """Return one full job row (including offer_markdown), or None when not found."""
    if not external_id.strip():
        return None
    query = f"SELECT {', '.join(DETAIL_COLUMNS)} FROM public.jobs WHERE external_id = %s"
    with open_connection(database_url, autocommit=True) as conn:
        row = conn.execute(query, [external_id]).fetchone()
    return _serialize_row(dict(row)) if row is not None else None
