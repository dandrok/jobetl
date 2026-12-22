"""CLI parsing, chat loop, tracing callback wiring, and safe error handling."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage

from jobetl_agent import cli, conversation
from jobetl_agent.config import AgentSettings


def _settings(monkeypatch: pytest.MonkeyPatch) -> AgentSettings:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h/db")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_parse_args_and_thread_resolution() -> None:
    args = cli.parse_args(["chat"])
    assert args.thread == "cli"
    assert args.new_thread is False
    assert cli.resolve_thread_id(args) == "cli"

    args = cli.parse_args(["chat", "--thread", "work"])
    assert cli.resolve_thread_id(args) == "work"

    args = cli.parse_args(["chat", "--thread", "work", "--new-thread"])
    new_id = cli.resolve_thread_id(args)
    assert new_id.startswith("work-")
    assert new_id != "work"


def test_run_chat_loop_and_config(monkeypatch: pytest.MonkeyPatch) -> None:
    configs: list[dict] = []

    class FakeGraph:
        def invoke(self, payload, config=None):
            configs.append(config)
            assert payload["messages"][0].content == "hello"
            return {"messages": [AIMessage(content="**answer**")]}

    inputs = iter(["hello", "", "quit"])
    outputs: list[str] = []
    cli.run_chat(
        _settings(monkeypatch),
        thread_id="t1",
        graph=FakeGraph(),
        tracer=None,
        input_fn=lambda prompt: next(inputs),
        output_fn=outputs.append,
    )

    assert outputs == ["[thread] t1", "**answer**"]
    assert len(configs) == 1
    assert configs[0]["configurable"] == {"thread_id": "t1"}
    assert configs[0]["recursion_limit"] == conversation.RECURSION_LIMIT
    assert "callbacks" not in configs[0]


def test_run_chat_wires_langfuse_callback_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    configs: list[dict] = []
    created_handlers: list[object] = []

    class FakeHandler:
        def __init__(self) -> None:
            created_handlers.append(self)

    import langfuse.langchain

    monkeypatch.setattr(langfuse.langchain, "CallbackHandler", FakeHandler)

    class FakeGraph:
        def invoke(self, payload, config=None):
            configs.append(config)
            return {"messages": [AIMessage(content="ok")]}

    inputs = iter(["hi", "exit"])
    cli.run_chat(
        _settings(monkeypatch),
        thread_id="t1",
        graph=FakeGraph(),
        tracer=object(),
        input_fn=lambda prompt: next(inputs),
        output_fn=lambda text: None,
    )

    assert len(created_handlers) == 1
    assert configs[0]["callbacks"] == [created_handlers[0]]
    assert configs[0]["metadata"]["langfuse_session_id"] == "t1"
    assert configs[0]["metadata"]["langfuse_tags"] == ["python-agent", "v1"]


def test_run_chat_errors_are_redacted_and_loop_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    class FlakyGraph:
        def invoke(self, payload, config=None):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ValueError("boom with sk-deepseek-test")
            return {"messages": [AIMessage(content="recovered")]}

    inputs = iter(["first", "second", "exit"])
    outputs: list[str] = []
    cli.run_chat(
        _settings(monkeypatch),
        thread_id="t1",
        graph=FlakyGraph(),
        tracer=None,
        input_fn=lambda prompt: next(inputs),
        output_fn=outputs.append,
    )

    assert outputs[1].startswith("Error: ValueError: boom with [REDACTED_SECRET]")
    assert "sk-deepseek-test" not in "\n".join(outputs)
    assert outputs[2] == "recovered"


def test_final_ai_text_does_not_fall_back_to_older_answer() -> None:
    result = {
        "messages": [
            AIMessage(content="older answer"),
            HumanMessage(content="question"),
            AIMessage(content=""),
        ]
    }
    assert conversation.final_ai_text(result) == "(no response)"
    assert conversation.final_ai_text({"messages": [AIMessage(content="latest")]}) == "latest"


def test_run_chat_repairs_interrupted_tool_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    stale_call = AIMessage(
        content="",
        id="stale-ai",
        tool_calls=[{"name": "search_jobs", "args": {}, "id": "call-1", "type": "tool_call"}],
    )
    stale_human = HumanMessage(content="old", id="stale-human")
    state = type(
        "Snapshot",
        (),
        {"values": {"messages": [stale_human, stale_call]}},
    )()
    updates: list[list] = []

    class FakeGraph:
        def get_state(self, config):
            return state

        def update_state(self, config, values):
            updates.append(values["messages"])

        def invoke(self, payload, config=None):
            return {"messages": [AIMessage(content="repaired")]}

    inputs = iter(["next", "exit"])
    outputs: list[str] = []
    cli.run_chat(
        _settings(monkeypatch),
        thread_id="t1",
        graph=FakeGraph(),
        tracer=None,
        input_fn=lambda prompt: next(inputs),
        output_fn=outputs.append,
    )

    assert outputs[1] == "repaired"
    assert len(updates) == 1
    assert all(isinstance(item, RemoveMessage) for item in updates[0])
    assert [item.id for item in updates[0]] == ["stale-ai"]


def test_run_chat_leaves_completed_history_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    state = type(
        "Snapshot",
        (),
        {
            "values": {
                "messages": [
                    AIMessage(
                        content="",
                        id="ai-1",
                        tool_calls=[
                            {"name": "search_jobs", "args": {}, "id": "call-1", "type": "tool_call"}
                        ],
                    ),
                    ToolMessage(content="[]", tool_call_id="call-1", id="tool-1"),
                    HumanMessage(content="new", id="human-2"),
                ]
            }
        },
    )()
    updates: list = []

    class FakeGraph:
        def get_state(self, config):
            return state

        def update_state(self, config, values):
            updates.append(values)

        def invoke(self, payload, config=None):
            return {"messages": [AIMessage(content="ok")]}

    inputs = iter(["next", "exit"])
    cli.run_chat(
        _settings(monkeypatch),
        thread_id="t1",
        graph=FakeGraph(),
        tracer=None,
        input_fn=lambda prompt: next(inputs),
        output_fn=lambda text: None,
    )
    assert updates == []


def test_main_flushes_and_shuts_down_tracing_on_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _settings(monkeypatch)
    events: list[str] = []

    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "start_tracing", lambda s: object())
    monkeypatch.setattr(cli, "flush_tracing", lambda c: events.append("flush"))
    monkeypatch.setattr(cli, "shutdown_tracing", lambda c: events.append("shutdown"))

    def boom(settings):
        raise RuntimeError("cannot reach sk-deepseek-test")

    monkeypatch.setattr(cli, "open_checkpointer", boom)
    exit_code = cli.main(["chat"])

    assert exit_code == 1
    assert events == ["flush", "shutdown"]
    captured = capsys.readouterr()
    assert "sk-deepseek-test" not in captured.out
    assert "sk-deepseek-test" not in captured.err
    assert "[REDACTED_SECRET]" in captured.out
