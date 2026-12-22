"""Graph wiring and checkpointer isolation tests (no network LLM calls)."""

from __future__ import annotations

import json
import os
from urllib.parse import parse_qs, urlsplit, urlunsplit

import psycopg
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from jobetl_agent.config import AgentSettings
from jobetl_agent.graph import build_graph, open_checkpointer


def _settings(
    monkeypatch: pytest.MonkeyPatch, db_url: str = "postgres://u:pw@h/db"
) -> AgentSettings:
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_graph_runs_tool_call_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    @tool
    def search_jobs(profile: str | None = None) -> str:
        """Fake search tool."""
        calls.append({"profile": profile})
        return json.dumps([{"external_id": "x1"}])

    class FakeModel:
        def __init__(self) -> None:
            self.bound_tools = None
            self.invocations: list[list] = []

        def bind_tools(self, tools):
            self.bound_tools = tools
            return self

        def invoke(self, messages):
            self.invocations.append(messages)
            if isinstance(messages[-1], ToolMessage):
                return AIMessage(content="Found one job.")
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"profile": "ai"},
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            )

    model = FakeModel()
    graph = build_graph(_settings(monkeypatch), MemorySaver(), model=model, tools=[search_jobs])
    config = {"configurable": {"thread_id": "test-thread"}}
    result = graph.invoke({"messages": [HumanMessage(content="any ai jobs?")]}, config=config)

    assert calls == [{"profile": "ai"}]
    assert model.bound_tools == [search_jobs]
    assert any(isinstance(m, ToolMessage) for m in result["messages"])
    assert result["messages"][-1].content == "Found one job."
    # Checkpointer persisted conversation for the thread.
    state = graph.get_state(config)
    assert len(state.values["messages"]) >= 3


def test_graph_memory_is_thread_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    class FinalModel:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            return AIMessage(content=f"history={len(messages)}")

    graph = build_graph(_settings(monkeypatch), MemorySaver(), model=FinalModel(), tools=[])

    def run(thread: str, text: str) -> str:
        result = graph.invoke(
            {"messages": [HumanMessage(content=text)]},
            config={"configurable": {"thread_id": thread}},
        )
        return result["messages"][-1].content

    assert run("t1", "hello") == "history=2"
    assert run("t1", "again") == "history=4"
    assert run("t2", "hello") == "history=2"


def test_open_checkpointer_isolated_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    base = os.environ.get(
        "DATABASE_URL",
        "postgres://jobetl_user:secure_password_here@127.0.0.1:5432/jobetl",
    )
    parts = urlsplit(base)
    if parse_qs(parts.query).get("dbname"):
        raise RuntimeError("Refusing test DB URL with a dbname query parameter")
    path = "/jobetl_test" if parts.path in ("", "/jobetl", "/jobetl_test") else parts.path
    url = urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
    if urlsplit(url).path != "/jobetl_test":
        raise RuntimeError(f"Refusing to run DB test against non-test path: {parts.path!r}")
    schema = "langgraph_agent_test"
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    except psycopg.OperationalError as exc:
        pytest.skip(f"Local test Postgres unavailable: {exc}")

    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("LANGGRAPH_SCHEMA", schema)
    settings = AgentSettings(_env_file=None)  # type: ignore[call-arg]
    try:
        with open_checkpointer(settings) as saver:
            assert saver is not None
        with psycopg.connect(url, autocommit=True) as conn:
            tables = conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = %s", [schema]
            ).fetchall()
        assert tables, "checkpointer should create tables in the isolated schema"
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
