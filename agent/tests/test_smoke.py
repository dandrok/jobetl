"""Smoke tests for Chunk 0 agent configuration and Postgres connectivity."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

import psycopg
import pytest
from pydantic import ValidationError

from jobetl_agent.config import AgentSettings, get_database_url, require_deepseek_api_key
from jobetl_agent.db import ensure_langgraph_schema, fetch_jobs_status_counts, open_connection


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
        raise RuntimeError(f"Refusing to run DB smoke test against non-test path: {parts.path!r}")
    return candidate


def test_settings_rejects_unsafe_schema_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@127.0.0.1:5432/jobetl_test")
    monkeypatch.setenv("LANGGRAPH_SCHEMA", "langgraph; DROP TABLE jobs")

    with pytest.raises(ValidationError):
        AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_settings_rejects_empty_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "   ")

    with pytest.raises(ValidationError):
        AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_settings_loads_explicit_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@127.0.0.1:5432/jobetl_test")
    monkeypatch.setenv("LANGGRAPH_SCHEMA", "agent_ckpt")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    settings = AgentSettings(_env_file=None)  # type: ignore[call-arg]
    assert get_database_url(settings).endswith("/jobetl_test")
    assert settings.langgraph_schema == "agent_ckpt"

    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        require_deepseek_api_key(settings)


def test_settings_reads_dotenv_file_with_isolated_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for var in ("DATABASE_URL", "LANGGRAPH_SCHEMA", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "DATABASE_URL=postgres://user:pass@127.0.0.1:5432/jobetl_test\n"
        "LANGGRAPH_SCHEMA=custom_ckpt\n",
        encoding="utf-8",
    )

    settings = AgentSettings(_env_file=env_file)  # type: ignore[call-arg]
    assert get_database_url(settings) == "postgres://user:pass@127.0.0.1:5432/jobetl_test"
    assert settings.langgraph_schema == "custom_ckpt"


def test_test_database_url_preserves_query_and_rejects_non_test_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgres://user:pass@127.0.0.1:5432/jobetl?sslmode=require",
    )
    assert _test_database_url() == (
        "postgres://user:pass@127.0.0.1:5432/jobetl_test?sslmode=require"
    )

    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@127.0.0.1:5432/production_other")
    with pytest.raises(RuntimeError, match="non-test path"):
        _test_database_url()

    monkeypatch.setenv(
        "DATABASE_URL", "postgres://user:pass@127.0.0.1:5432/jobetl?dbname=production_other"
    )
    with pytest.raises(RuntimeError, match="dbname"):
        _test_database_url()


def test_ensure_langgraph_schema_and_query_jobs_table() -> None:
    db_url = _test_database_url()
    assert urlsplit(db_url).path == "/jobetl_test"
    try:
        ensure_langgraph_schema(db_url, schema="langgraph")
        counts = fetch_jobs_status_counts(db_url)
        with open_connection(db_url, schema="langgraph") as conn:
            row = conn.execute("SHOW search_path").fetchone()
    except psycopg.OperationalError as exc:
        pytest.skip(f"Local test Postgres unavailable: {exc}")

    assert isinstance(counts, dict)
    assert row is not None
    assert "langgraph" in str(row["search_path"])
