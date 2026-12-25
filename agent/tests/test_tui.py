"""Textual TUI tests using Textual's headless Pilot harness."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import contextmanager

import pytest
from langchain_core.messages import AIMessageChunk, ToolMessage
from textual.widgets import Input, LoadingIndicator, Markdown, Static

from jobetl_agent import conversation, tui
from jobetl_agent.config import AgentSettings
from jobetl_agent.security import REDACTED_SECRET
from jobetl_agent.tui import JobETLAgentApp, parse_args


def _settings(monkeypatch: pytest.MonkeyPatch) -> AgentSettings:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h/db")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_parse_args() -> None:
    args = parse_args(["--thread", "work", "--new-thread"])
    assert args.thread == "work"
    assert args.new_thread is True


def _markdown_sources(app: JobETLAgentApp) -> list[str]:
    return [str(markdown.source or "") for markdown in app.query(Markdown)]


async def _wait_for(pilot, predicate, attempts: int = 100) -> None:
    for _ in range(attempts):
        await pilot.pause(0.02)
        if predicate():
            return
    raise AssertionError("Timed out waiting for TUI update")


def test_tui_submits_turn_renders_markdown_and_tracks_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configs: list[dict] = []

    class FakeGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            configs.append(config)
            text = payload["messages"][0].content
            yield AIMessageChunk(content=f"## Answer\n\n**{text}**"), {"langgraph_node": "agent"}

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, FakeGraph(), tracer=None, thread_id="test-thread")

    async def scenario() -> None:
        async with app.run_test() as pilot:
            status = app.query_one("#status", Static)
            assert "test-thread" in str(status.render())
            assert "Langfuse: off" in str(status.render())

            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "hello jobs"
            await pilot.press("enter")
            await _wait_for(
                pilot,
                lambda: any("## Answer" in source for source in _markdown_sources(app)),
            )

            assert any("**hello jobs**" in source for source in _markdown_sources(app))
            assert any("you> hello jobs" in str(w.render()) for w in app.query(".user-msg"))
            assert configs[0]["configurable"] == {"thread_id": "test-thread"}
            assert "callbacks" not in configs[0]
            assert not prompt.disabled

            # /new starts a fresh thread and subsequent turns use it.
            prompt.value = "/new"
            await pilot.press("enter")
            new_thread = app.thread_id
            assert new_thread != "test-thread"
            assert new_thread.startswith("cli-")
            assert new_thread in str(status.render())

            prompt.value = "second turn"
            await pilot.press("enter")
            await _wait_for(
                pilot,
                lambda: any("**second turn**" in source for source in _markdown_sources(app)),
            )
            assert configs[-1]["configurable"] == {"thread_id": new_thread}

    asyncio.run(scenario())


def test_tui_redacts_turn_errors_and_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    class FlakyGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("boom with sk-deepseek-test")
            yield AIMessageChunk(content="recovered **ok**"), {"langgraph_node": "agent"}

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, FlakyGraph(), tracer=None, thread_id="t1")

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "first"
            await pilot.press("enter")
            await _wait_for(
                pilot,
                lambda: any("Error:" in source for source in _markdown_sources(app)),
            )
            joined = "\n".join(_markdown_sources(app))
            assert "sk-deepseek-test" not in joined
            assert REDACTED_SECRET in joined
            assert not prompt.disabled

            prompt.value = "second"
            await pilot.press("enter")
            await _wait_for(
                pilot,
                lambda: any("recovered **ok**" in source for source in _markdown_sources(app)),
            )

    asyncio.run(scenario())


def test_tui_worker_keeps_app_responsive_during_slow_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()

    class SlowGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            started.set()
            release.wait(5)
            yield AIMessageChunk(content="slow done"), {"langgraph_node": "agent"}

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, SlowGraph(), tracer=None, thread_id="slow-thread")

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "slow question"
            await pilot.press("enter")
            await _wait_for(pilot, started.is_set, attempts=100)

            # The worker is still blocked, yet app-level bindings are handled.
            original_thread = app.thread_id
            await pilot.press("ctrl+n")
            assert app.thread_id != original_thread
            assert app.thread_id.startswith("cli-")

            release.set()
            await _wait_for(
                pilot,
                lambda: any("slow done" in source for source in _markdown_sources(app)),
            )
            assert not prompt.disabled

    try:
        asyncio.run(scenario())
    finally:
        release.set()


def test_tui_captures_thread_at_submit_before_worker_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configs: list[dict] = []

    class FakeGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            configs.append(config)
            yield AIMessageChunk(content="ok"), {"langgraph_node": "agent"}

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, FakeGraph(), tracer=None, thread_id="original")
    captured: dict = {}

    def fake_run_worker(work, **kwargs):
        captured["work"] = work

    monkeypatch.setattr(app, "run_worker", fake_run_worker)

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "question"
            await pilot.press("enter")
            assert "work" in captured

            # Switch threads before the deferred worker coroutine runs.
            await pilot.press("ctrl+n")
            assert app.thread_id != "original"

            await captured["work"]
            await _wait_for(pilot, lambda: any("ok" in s for s in _markdown_sources(app)))
            assert configs[0]["configurable"]["thread_id"] == "original"

    asyncio.run(scenario())


def test_tui_restores_spinner_after_interim_text_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool_release = threading.Event()

    class ResetGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            yield AIMessageChunk(content="interim text"), {"langgraph_node": "agent"}
            yield (
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "get_job",
                            "args": "{}",
                            "id": "call-1",
                            "index": 0,
                            "type": "tool_call_chunk",
                        }
                    ],
                ),
                {"langgraph_node": "agent"},
            )
            tool_release.wait(5)
            yield (
                ToolMessage(content="{}", tool_call_id="call-1", name="get_job"),
                {"langgraph_node": "tools"},
            )
            yield AIMessageChunk(content="final"), {"langgraph_node": "agent"}

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, ResetGraph(), tracer=None, thread_id="reset-thread")

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "explain"
            await pilot.press("enter")

            await _wait_for(
                pilot,
                lambda: "calling get_job" in str(app.query_one(".thinking-text", Static).render()),
            )
            thinking_row = app.query_one(".thinking-row")
            assert thinking_row.display is True
            assert len(app.query(LoadingIndicator)) == 1
            assert any(source == "" for source in _markdown_sources(app))
            assert not any("interim text" in source for source in _markdown_sources(app))

            tool_release.set()
            await _wait_for(
                pilot,
                lambda: any("final" in s for s in _markdown_sources(app)),
            )
            assert len(app.query(LoadingIndicator)) == 0

    try:
        asyncio.run(scenario())
    finally:
        tool_release.set()


def test_stream_turn_emits_tool_and_token_events_and_resets_intermediate_text() -> None:
    events: list[tuple[str, str]] = []

    class StreamGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            yield AIMessageChunk(content="thinking out loud"), {"langgraph_node": "agent"}
            yield (
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "count_jobs",
                            "args": "{}",
                            "id": "call-1",
                            "index": 0,
                            "type": "tool_call_chunk",
                        }
                    ],
                ),
                {"langgraph_node": "agent"},
            )
            yield (
                ToolMessage(content="{}", tool_call_id="call-1", name="count_jobs"),
                {"langgraph_node": "tools"},
            )
            yield AIMessageChunk(content="final "), {"langgraph_node": "agent"}
            yield AIMessageChunk(content="answer"), {"langgraph_node": "agent"}

    result = conversation.stream_turn(
        StreamGraph(), "t1", "how many?", None, lambda kind, data="": events.append((kind, data))
    )
    assert result == "final answer"
    assert ("reset", "") in events
    assert ("tool_call", "count_jobs") in events
    assert ("tool_done", "count_jobs") in events
    assert events[-1] == ("token", "final answer")


def test_tui_streams_tokens_and_shows_thinking_spinner(monkeypatch: pytest.MonkeyPatch) -> None:
    tool_release = threading.Event()
    partial_release = threading.Event()

    class StreamingGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            yield (
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "search_jobs",
                            "args": "{}",
                            "id": "call-1",
                            "index": 0,
                            "type": "tool_call_chunk",
                        }
                    ],
                ),
                {"langgraph_node": "agent"},
            )
            tool_release.wait(5)
            yield (
                ToolMessage(content="[]", tool_call_id="call-1", name="search_jobs"),
                {"langgraph_node": "tools"},
            )
            yield AIMessageChunk(content="Partial "), {"langgraph_node": "agent"}
            partial_release.wait(5)
            yield AIMessageChunk(content="answer **done**"), {"langgraph_node": "agent"}

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, StreamingGraph(), tracer=None, thread_id="stream-thread")

    def thinking_text() -> str:
        widgets = app.query(".thinking-text")
        return " ".join(str(widget.render()) for widget in widgets)

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "stream please"
            await pilot.press("enter")

            await _wait_for(pilot, lambda: "calling search_jobs" in thinking_text())
            assert len(app.query(LoadingIndicator)) == 1
            tool_release.set()

            await _wait_for(
                pilot,
                lambda: any(source == "Partial " for source in _markdown_sources(app)),
            )
            assert not any("done" in source for source in _markdown_sources(app))
            partial_release.set()

            await _wait_for(
                pilot,
                lambda: any("Partial answer **done**" in s for s in _markdown_sources(app)),
            )
            assert len(app.query(LoadingIndicator)) == 0
            assert not prompt.disabled

    try:
        asyncio.run(scenario())
    finally:
        tool_release.set()
        partial_release.set()


def test_tui_ctrl_q_stops_active_stream_and_marks_turn_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class LongGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            for index in range(500):
                yield AIMessageChunk(content=f"x{index}"), {"langgraph_node": "agent"}
                time.sleep(0.005)

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, LongGraph(), tracer=None, thread_id="long-thread")

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "long answer"
            await pilot.press("enter")
            await _wait_for(
                pilot,
                lambda: any("x0" in source for source in _markdown_sources(app)),
            )
            await pilot.press("ctrl+q")
            # Check before the asyncio runner's shutdown joins executor threads.
            assert app.wait_for_active_turn(timeout=2.0) is True

    asyncio.run(scenario())
    assert app._active_turn_stop is not None
    assert app._active_turn_stop.is_set()


def test_tui_main_wait_policy_for_checkpointer_close(monkeypatch: pytest.MonkeyPatch) -> None:
    def run_main(turn_finishes: bool) -> tuple[list[str], list[str], threading.Event]:
        events: list[str] = []
        tracing_events: list[str] = []
        done_event = threading.Event()

        @contextmanager
        def fake_checkpointer(_settings):
            try:
                yield "checkpointer"
            finally:
                events.append("checkpointer_closed")

        class FakeApp:
            def __init__(self, settings, graph, *, tracer=None, thread_id="cli"):
                self.thread_id = thread_id

            def run(self) -> None:
                events.append("run")

            def request_turn_stop(self) -> None:
                events.append("request_stop")

            def wait_for_active_turn(self, timeout: float | None) -> bool:
                events.append(f"wait:{timeout}")
                if turn_finishes:
                    done_event.set()
                return turn_finishes

            def active_turn_done_event(self) -> threading.Event:
                return done_event

        settings = _settings(monkeypatch)
        monkeypatch.setattr(tui, "get_settings", lambda: settings)
        monkeypatch.setattr(tui, "require_deepseek_api_key", lambda s: "sk-test")
        monkeypatch.setattr(tui, "start_tracing", lambda s: object())
        monkeypatch.setattr(tui, "open_checkpointer", fake_checkpointer)
        monkeypatch.setattr(tui, "build_graph", lambda s, cp: "graph")
        monkeypatch.setattr(tui, "JobETLAgentApp", FakeApp)
        monkeypatch.setattr(tui, "flush_tracing", lambda c: tracing_events.append("flush"))
        monkeypatch.setattr(tui, "shutdown_tracing", lambda c: tracing_events.append("shutdown"))

        assert tui.main(["--thread", "t1"]) == 0
        return events, tracing_events, done_event

    finished_events, finished_tracing, _ = run_main(True)
    assert finished_events == [
        "run",
        "request_stop",
        "wait:5.0",
        "checkpointer_closed",
    ]
    assert finished_tracing == ["flush", "shutdown"]

    hanging_events, _, done_event = run_main(False)
    assert "checkpointer_closed" not in hanging_events
    assert "request_stop" in hanging_events
    done_event.set()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and "checkpointer_closed" not in hanging_events:
        time.sleep(0.01)
    assert "checkpointer_closed" in hanging_events


def test_tui_wires_langfuse_handler_and_session(monkeypatch: pytest.MonkeyPatch) -> None:
    configs: list[dict] = []

    class FakeGraph:
        def stream(self, payload, config=None, stream_mode="messages"):
            configs.append(config)
            yield AIMessageChunk(content="ok"), {"langgraph_node": "agent"}

    import langfuse.langchain

    class FakeHandler:
        pass

    monkeypatch.setattr(langfuse.langchain, "CallbackHandler", FakeHandler)
    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, FakeGraph(), tracer=object(), thread_id="session-1")

    async def scenario() -> None:
        async with app.run_test() as pilot:
            assert "Langfuse: on" in str(app.query_one("#status", Static).render())
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "hi"
            await pilot.press("enter")
            await _wait_for(pilot, lambda: bool(configs))
            assert isinstance(app.handler, FakeHandler)
            assert configs[0]["callbacks"] == [app.handler]
            assert configs[0]["metadata"]["langfuse_session_id"] == "session-1"

    asyncio.run(scenario())


def test_stream_turn_handles_multimode_custom_status_and_recursion_limit() -> None:
    events: list[tuple[str, str]] = []
    seen_modes: list = []

    class MultiModeGraph:
        def stream(self, payload, config=None, stream_mode=None):
            seen_modes.append((stream_mode, config["recursion_limit"]))
            yield ("custom", {"status": "drafting CV (attempt 1/2)…"})
            yield ("messages", (AIMessageChunk(content="done"), {"langgraph_node": "agent"}))

    result = conversation.stream_turn(
        MultiModeGraph(),
        "t1",
        "make cv",
        None,
        lambda kind, data="": events.append((kind, data)),
    )
    assert result == "done"
    assert seen_modes == [(["messages", "custom"], 25)]
    assert events == [
        ("status", "drafting CV (attempt 1/2)…"),
        ("token", "done"),
    ]


def test_tui_displays_custom_status_updates(monkeypatch: pytest.MonkeyPatch) -> None:
    tool_release = threading.Event()

    class StatusGraph:
        def stream(self, payload, config=None, stream_mode=None):
            yield (
                "messages",
                (
                    AIMessageChunk(
                        content="",
                        tool_call_chunks=[
                            {
                                "name": "create_tailored_cv",
                                "args": "{}",
                                "id": "call-1",
                                "index": 0,
                                "type": "tool_call_chunk",
                            }
                        ],
                    ),
                    {"langgraph_node": "agent"},
                ),
            )
            yield ("custom", {"status": "rendering CV PDF/DOCX (attempt 1/2)…"})
            tool_release.wait(5)
            yield (
                "messages",
                (
                    ToolMessage(content="{}", tool_call_id="call-1", name="create_tailored_cv"),
                    {"langgraph_node": "tools"},
                ),
            )
            yield ("messages", (AIMessageChunk(content="CV ready"), {"langgraph_node": "agent"}))

    settings = _settings(monkeypatch)
    app = JobETLAgentApp(settings, StatusGraph(), tracer=None, thread_id="status-thread")

    def thinking_text() -> str:
        return " ".join(str(widget.render()) for widget in app.query(".thinking-text"))

    async def scenario() -> None:
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            prompt.value = "make cv"
            await pilot.press("enter")

            await _wait_for(
                pilot,
                lambda: "rendering CV PDF/DOCX (attempt 1/2)…" in thinking_text(),
            )
            tool_release.set()
            await _wait_for(
                pilot,
                lambda: any("CV ready" in s for s in _markdown_sources(app)),
            )

    try:
        asyncio.run(scenario())
    finally:
        tool_release.set()
