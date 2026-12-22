"""Textual TUI for the JobETL Python agent."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Footer, Header, Input, Markdown, Static

from jobetl_agent.cli import resolve_thread_id
from jobetl_agent.config import AgentSettings, get_settings, require_deepseek_api_key
from jobetl_agent.conversation import run_turn
from jobetl_agent.graph import build_graph, open_checkpointer
from jobetl_agent.security import collect_secret_values, safe_error_message
from jobetl_agent.tracing import flush_tracing, shutdown_tracing, start_tracing


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jobetl-agent-tui")
    parser.add_argument("--thread", default="cli", help="Conversation thread id (default: cli)")
    parser.add_argument(
        "--new-thread",
        action="store_true",
        help="Start a fresh conversation thread instead of resuming --thread",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


class JobETLAgentApp(App[None]):
    """Full-screen chat TUI with rendered Markdown answers."""

    TITLE = "JobETL Agent"
    SUB_TITLE = "read-only job search assistant"
    BINDINGS = [
        Binding("ctrl+q", "quit", "Quit"),
        Binding("ctrl+n", "new_thread", "New thread"),
    ]
    CSS = """
    Screen { layout: vertical; }
    #chat { height: 1fr; padding: 0 1; }
    .user-msg { margin-top: 1; color: $accent; text-style: bold; }
    .assistant-msg { margin-bottom: 1; }
    .thinking { color: $text-muted; text-style: italic; margin-bottom: 1; }
    #status { height: 1; background: $panel; color: $text-muted; padding: 0 1; }
    #prompt { height: 3; }
    """

    def __init__(
        self,
        settings: AgentSettings,
        graph: Any,
        *,
        tracer: Any | None = None,
        thread_id: str = "cli",
    ) -> None:
        super().__init__()
        self.settings = settings
        self.graph = graph
        self.tracer = tracer
        self.thread_id = thread_id
        self.secrets = collect_secret_values(settings)
        self.handler: Any | None = None
        if tracer is not None:
            from langfuse.langchain import CallbackHandler

            self.handler = CallbackHandler()
        self._busy = False

    def _status_text(self) -> str:
        tracing = "on" if self.tracer is not None else "off"
        return (
            f"thread: {self.thread_id}  ·  model: {self.settings.agent_model}  ·  "
            f"Langfuse: {tracing}  ·  /new  ·  Ctrl+Q quit"
        )

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(id="chat")
        yield Static(self._status_text(), id="status")
        yield Input(
            placeholder="Ask about your stored jobs…",
            id="prompt",
        )
        yield Footer()

    async def on_mount(self) -> None:
        chat = self.query_one("#chat", VerticalScroll)
        await chat.mount(
            Markdown(
                "**JobETL Agent** — ask about your stored jobs. "
                "Use `/new` for a fresh thread or `Ctrl+Q` to quit.",
                classes="assistant-msg",
            )
        )
        self.query_one("#prompt", Input).focus()

    def _refresh_status(self) -> None:
        self.query_one("#status", Static).update(self._status_text())

    def action_new_thread(self) -> None:
        self.thread_id = f"cli-{uuid4().hex[:8]}"
        self._refresh_status()
        self.notify(f"New thread: {self.thread_id}")

    async def _mount_message(
        self,
        markdown: str | None = None,
        *,
        user_text: str | None = None,
    ) -> None:
        chat = self.query_one("#chat", VerticalScroll)
        if user_text is not None:
            await chat.mount(Static(f"you> {user_text}", classes="user-msg", markup=False))
        if markdown is not None:
            await chat.mount(Markdown(markdown, classes="assistant-msg"))
        chat.scroll_end(animate=False)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        input_widget = event.input
        text = event.value.strip()
        input_widget.value = ""
        if not text or self._busy:
            return
        lowered = text.lower()
        if lowered in {"exit", "quit", "/quit", "/exit"}:
            self.exit()
            return
        if lowered == "/new":
            self.action_new_thread()
            return

        self._busy = True
        input_widget.disabled = True
        # Run in a worker: message handlers block the app's message queue while they await,
        # which would prevent quit/new-thread bindings from being handled mid-turn.
        self.run_worker(self._process_turn(text, input_widget), exclusive=True)

    async def _process_turn(self, text: str, input_widget: Input) -> None:
        chat = self.query_one("#chat", VerticalScroll)
        await self._mount_message(user_text=text)
        thinking = Static("thinking…", classes="thinking")
        await chat.mount(thinking)
        chat.scroll_end(animate=False)

        try:
            answer = await asyncio.to_thread(
                run_turn,
                self.graph,
                self.thread_id,
                text,
                self.handler,
            )
        except Exception as error:
            answer = f"**Error:** {safe_error_message(error, self.secrets)}"
        finally:
            await thinking.remove()

        await self._mount_message(markdown=answer)
        input_widget.disabled = False
        input_widget.focus()
        self._busy = False


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    secrets: list[str] = []
    tracer: Any | None = None
    exit_code = 0
    try:
        settings = get_settings()
        secrets = collect_secret_values(settings)
        require_deepseek_api_key(settings)
        tracer = start_tracing(settings)
        thread_id = resolve_thread_id(args)
        with open_checkpointer(settings) as checkpointer:
            graph = build_graph(settings, checkpointer)
            app = JobETLAgentApp(settings, graph, tracer=tracer, thread_id=thread_id)
            app.run()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f"Error: {safe_error_message(error, secrets)}")
        exit_code = 1
    finally:
        flush_tracing(tracer)
        shutdown_tracing(tracer)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
