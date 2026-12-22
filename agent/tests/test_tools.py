"""LangChain tool wiring: names, serialization, and secret-safe errors."""

from __future__ import annotations

import json

import pytest

from jobetl_agent import tools as tools_module
from jobetl_agent.config import AgentSettings
from jobetl_agent.security import REDACTED_SECRET
from jobetl_agent.tools import build_tools


def _settings(monkeypatch: pytest.MonkeyPatch) -> AgentSettings:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h:5432/db")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def _by_name(settings: AgentSettings) -> dict:
    return {tool.name: tool for tool in build_tools(settings)}


def test_build_tools_exposes_expected_names(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _by_name(_settings(monkeypatch))
    assert set(tools) == {"search_jobs", "count_jobs", "get_job", "get_profile_brief"}


def test_search_jobs_serializes_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tools_module,
        "search_jobs",
        lambda url, filters: [{"external_id": "x1", "title": "AI", "limit": filters.limit}],
    )
    tool = _by_name(_settings(monkeypatch))["search_jobs"]
    result = json.loads(tool.invoke({"profile": "ai", "limit": 3}))
    assert result == [{"external_id": "x1", "title": "AI", "limit": 3}]


def test_count_jobs_returns_exact_count_and_passes_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list = []

    def fake_count(url, filters):
        seen.append(filters)
        return 16128

    monkeypatch.setattr(tools_module, "count_jobs", fake_count)
    tool = _by_name(_settings(monkeypatch))["count_jobs"]
    result = json.loads(tool.invoke({"profile": "ai", "min_score": 0.8, "applied": False}))
    assert result == {"count": 16128}
    assert seen[0].profile == "ai"
    assert seen[0].min_score == 0.8
    assert seen[0].applied is False


def test_tool_errors_are_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(url, filters):
        raise ValueError("db failed with sk-deepseek-test")

    monkeypatch.setattr(tools_module, "search_jobs", boom)
    tool = _by_name(_settings(monkeypatch))["search_jobs"]
    result = json.loads(tool.invoke({}))
    assert REDACTED_SECRET in result["error"]
    assert "sk-deepseek-test" not in result["error"]


def test_get_job_not_found_and_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools_module, "get_job", lambda url, external_id: None)
    tool = _by_name(_settings(monkeypatch))["get_job"]
    missing = json.loads(tool.invoke({"external_id": "nope"}))
    assert "not found" in missing["error"].lower()

    monkeypatch.setattr(
        tools_module,
        "get_job",
        lambda url, external_id: {"external_id": external_id, "offer_markdown": "full"},
    )
    found = json.loads(tool.invoke({"external_id": "x1"}))
    assert found == {"external_id": "x1", "offer_markdown": "full"}


def test_get_profile_brief_returns_brief_and_redacts_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tools_module, "load_profile_brief", lambda profile: f"# {profile}")
    tool = _by_name(_settings(monkeypatch))["get_profile_brief"]
    result = json.loads(tool.invoke({"profile": "ai"}))
    assert result == {"profile": "ai", "brief": "# ai"}

    def boom(profile):
        raise FileNotFoundError("missing sk-deepseek-test")

    monkeypatch.setattr(tools_module, "load_profile_brief", boom)
    error = json.loads(tool.invoke({"profile": "software"}))
    assert "sk-deepseek-test" not in error["error"]
    assert REDACTED_SECRET in error["error"]
