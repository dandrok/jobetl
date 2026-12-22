"""Repository filter validation and read-only query behavior against jobetl_test."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit, urlunsplit

import psycopg
import pytest

from jobetl_agent.jobs_repository import JobFilters, count_jobs, get_job, search_jobs

PREFIX = "__agenttest__"
SOURCE = "agenttest-source"


def _test_database_url() -> str:
    base = os.environ.get(
        "DATABASE_URL",
        "postgres://jobetl_user:secure_password_here@127.0.0.1:5432/jobetl",
    )
    parts = urlsplit(base)
    if parse_qs(parts.query).get("dbname"):
        raise RuntimeError("Refusing test DB URL with a dbname query parameter")
    path = "/jobetl_test" if parts.path in ("", "/jobetl", "/jobetl_test") else parts.path
    candidate = urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
    if urlsplit(candidate).path != "/jobetl_test":
        raise RuntimeError(f"Refusing to run DB test against non-test path: {parts.path!r}")
    return candidate


@pytest.fixture(scope="module")
def db_url() -> str:
    url = _test_database_url()
    try:
        with psycopg.connect(url) as conn:
            exists = conn.execute("SELECT to_regclass('public.jobs') IS NOT NULL").fetchone()
    except psycopg.OperationalError as exc:
        pytest.skip(f"Local test Postgres unavailable: {exc}")
    if not exists or not exists[0]:
        pytest.skip("public.jobs not present in jobetl_test")

    now = datetime.now(UTC)
    rows = [
        (
            PREFIX + "a",
            SOURCE,
            "https://x/a",
            "AI Engineer",
            "Acme_100%",
            "ai",
            0.9,
            "scored",
            False,
            False,
            "LLM eval role LLMTOKEN",
            now,
        ),
        (
            PREFIX + "b",
            SOURCE,
            "https://x/b",
            "Frontend Dev",
            "Beta",
            "software",
            0.5,
            "scored",
            True,
            False,
            "react role",
            now,
        ),
        (
            PREFIX + "c",
            SOURCE,
            "https://x/c",
            "ML Ops",
            "Acme",
            "ai",
            0.8,
            "scored",
            False,
            True,
            "ml role",
            now,
        ),
        (
            PREFIX + "d",
            SOURCE,
            "https://x/d",
            "Other",
            "AcmeX100Y",
            "software",
            0.4,
            "scored",
            False,
            False,
            "other role",
            now,
        ),
    ]
    ids = [row[0] for row in rows]
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DELETE FROM public.jobs WHERE external_id = ANY(%s)", [ids])
        for row in rows:
            conn.execute(
                "INSERT INTO public.jobs (external_id, source, url, title, company, profile, "
                "match_score, status, is_applied, is_not_interested, offer_markdown, "
                "created_at, updated_at, posted_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [
                    row[0],
                    row[1],
                    row[2],
                    row[3],
                    row[4],
                    row[5],
                    row[6],
                    row[7],
                    row[8],
                    row[9],
                    row[10],
                    row[11],
                    row[11],
                    row[11],
                ],
            )
    try:
        yield url
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("DELETE FROM public.jobs WHERE external_id = ANY(%s)", [ids])


def test_filters_validate_and_clamp() -> None:
    with pytest.raises(ValueError, match="Unknown profile"):
        JobFilters(profile="cooking")
    with pytest.raises(ValueError, match="min_score"):
        JobFilters(min_score=1.5)
    with pytest.raises(ValueError, match="max_score"):
        JobFilters(max_score=-0.1)
    with pytest.raises(ValueError, match="greater"):
        JobFilters(min_score=0.9, max_score=0.2)
    assert JobFilters(limit=999).limit == 25
    assert JobFilters(limit=-3).limit == 1


def test_search_jobs_filters_and_slim_rows(db_url: str) -> None:
    rows = search_jobs(db_url, JobFilters(source=SOURCE, profile="ai", min_score=0.85))
    assert [row["external_id"] for row in rows] == [PREFIX + "a"]
    row = rows[0]
    assert "offer_markdown" not in row
    assert row["is_applied"] is False
    assert isinstance(row["posted_at"], str)

    not_interested = search_jobs(db_url, JobFilters(source=SOURCE, not_interested=True))
    assert [r["external_id"] for r in not_interested] == [PREFIX + "c"]

    applied = search_jobs(db_url, JobFilters(source=SOURCE, applied=True))
    assert [r["external_id"] for r in applied] == [PREFIX + "b"]


def test_search_jobs_limit_and_text_search(db_url: str) -> None:
    limited = search_jobs(db_url, JobFilters(source=SOURCE, limit=2))
    assert len(limited) == 2
    matches = search_jobs(db_url, JobFilters(source=SOURCE, text="llmtoken"))
    assert [r["external_id"] for r in matches] == [PREFIX + "a"]


def test_search_jobs_escapes_like_wildcards(db_url: str) -> None:
    rows = search_jobs(db_url, JobFilters(source=SOURCE, company="Acme_100%"))
    assert [row["external_id"] for row in rows] == [PREFIX + "a"]


def test_count_jobs_applies_same_filters_without_limit(db_url: str) -> None:
    assert count_jobs(db_url, JobFilters(source=SOURCE, limit=1)) == 4
    assert count_jobs(db_url, JobFilters(source=SOURCE, profile="ai", min_score=0.85)) == 1
    assert count_jobs(db_url, JobFilters(source=SOURCE, applied=True, limit=1)) == 1
    assert count_jobs(db_url, JobFilters(source=SOURCE, text="no-such-token")) == 0


def test_get_job_returns_full_row_or_none(db_url: str) -> None:
    job = get_job(db_url, PREFIX + "a")
    assert job is not None
    assert job["offer_markdown"] == "LLM eval role LLMTOKEN"
    assert job["title"] == "AI Engineer"
    assert get_job(db_url, PREFIX + "missing") is None
    assert get_job(db_url, "   ") is None
