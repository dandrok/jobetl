"""Textual TUI tests using Textual's headless Pilot harness."""

from __future__ import annotations

import asyncio
import threading

import pytest
from langchain_core.messages import AIMessage
from textual.widgets import Input, Markdown, Static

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
        def invoke(self, payload, config=None):
            configs.append(config)
            text = payload["messages"][0].content
            return {"messages": [AIMessage(content=f"## Answer\n\n**{text}**")]}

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
        def invoke(self, payload, config=None):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("boom with sk-deepseek-test")
            return {"messages": [AIMessage(content="recovered **ok**")]}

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
        def invoke(self, payload, config=None):
            started.set()
            release.wait(5)
            return {"messages": [AIMessage(content="slow done")]}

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


def test_tui_wires_langfuse_handler_and_session(monkeypatch: pytest.MonkeyPatch) -> None:
    configs: list[dict] = []

    class FakeGraph:
        def invoke(self, payload, config=None):
            configs.append(config)
            return {"messages": [AIMessage(content="ok")]}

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
