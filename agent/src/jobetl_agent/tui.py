"""Textual TUI for the JobETL Python agent."""

from __future__ import annotations

import argparse
import asyncio
import threading
from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Footer, Header, Input, LoadingIndicator, Markdown, Static

from jobetl_agent.cli import resolve_thread_id
from jobetl_agent.config import AgentSettings, get_settings, require_deepseek_api_key
from jobetl_agent.conversation import stream_turn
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
    .thinking-row { height: 1; margin-bottom: 1; }
    .spinner { width: 3; height: 1; }
    .thinking-text { color: $text-muted; text-style: italic; height: 1; }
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
        self._active_turn_stop: threading.Event | None = None
        self._active_turn_done: threading.Event | None = None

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

    def request_turn_stop(self) -> None:
        if self._active_turn_stop is not None:
            self._active_turn_stop.set()

    def wait_for_active_turn(self, timeout: float | None) -> bool:
        done = self._active_turn_done
        if done is None:
            return True
        return done.wait(timeout)

    def active_turn_done_event(self) -> threading.Event | None:
        return self._active_turn_done

    def action_quit(self) -> None:
        self.request_turn_stop()
        self.exit()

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
            self.action_quit()
            return
        if lowered == "/new":
            self.action_new_thread()
            return

        self._busy = True
        input_widget.disabled = True
        # Capture the thread at submit time: Ctrl+N can change self.thread_id before
        # the worker coroutine gets its first slice.
        thread_id = self.thread_id
        # Run in a worker: message handlers block the app's message queue while they await,
        # which would prevent quit/new-thread bindings from being handled mid-turn.
        self.run_worker(self._process_turn(text, thread_id, input_widget), exclusive=True)

    async def _process_turn(self, text: str, thread_id: str, input_widget: Input) -> None:
        chat = self.query_one("#chat", VerticalScroll)
        await self._mount_message(user_text=text)
        thinking_row = Horizontal(
            LoadingIndicator(classes="spinner"),
            Static("thinking…", classes="thinking-text", markup=False),
            classes="thinking-row",
        )
        await chat.mount(thinking_row)
        chat.scroll_end(animate=False)
        thinking_text = thinking_row.query_one(".thinking-text", Static)

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        stop_event = threading.Event()
        done_event = threading.Event()
        self._active_turn_stop = stop_event
        self._active_turn_done = done_event

        def on_event(kind: str, data: str = "") -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, (kind, data or ""))
            except RuntimeError:
                # Event loop already closed (e.g. app exiting mid-turn).
                pass

        def run() -> tuple[str | None, Exception | None]:
            try:
                return (
                    stream_turn(
                        self.graph,
                        thread_id,
                        text,
                        self.handler,
                        on_event,
                        stop_event,
                    ),
                    None,
                )
            except Exception as error:
                return None, error
            finally:
                done_event.set()
                try:
                    loop.call_soon_threadsafe(queue.put_nowait, ("__done__", ""))
                except RuntimeError:
                    pass

        thread_task = asyncio.create_task(asyncio.to_thread(run))
        answer_widget: Markdown | None = None
        buffer = ""
        last_render = 0.0
        result: str | None = None
        error: Exception | None = None

        try:
            while True:
                kind, data = await queue.get()
                if kind == "__done__":
                    break
                if kind == "tool_call":
                    thinking_row.display = True
                    thinking_text.update(f"calling {data}…" if data else "thinking…")
                elif kind == "status":
                    thinking_row.display = True
                    thinking_text.update(data or "thinking…")
                elif kind == "tool_done":
                    thinking_row.display = True
                    thinking_text.update("thinking…")
                elif kind == "reset":
                    buffer = ""
                    if answer_widget is not None:
                        await answer_widget.update("")
                    # Bring the spinner back while the tool call runs.
                    thinking_row.display = True
                elif kind == "token":
                    buffer = data
                    if thinking_row.display:
                        thinking_row.display = False
                    if answer_widget is None:
                        answer_widget = Markdown(buffer, classes="assistant-msg")
                        await chat.mount(answer_widget)
                        chat.scroll_end(animate=False)
                    elif loop.time() - last_render >= 0.05:
                        await answer_widget.update(buffer)
                        last_render = loop.time()
                        chat.scroll_end(animate=False)
            result, error = await thread_task
        except Exception as caught:
            error = error or caught
        finally:
            await thinking_row.remove()

        if error is not None:
            await self._mount_message(
                markdown=f"**Error:** {safe_error_message(error, self.secrets)}"
            )
        else:
            final_text = result or "(no response)"
            if answer_widget is None:
                await self._mount_message(markdown=final_text)
            else:
                await answer_widget.update(final_text)
                chat.scroll_end(animate=False)
        input_widget.disabled = False
        input_widget.focus()
        self._busy = False


def _close_checkpointer_when_done(
    checkpointer_cm: Any,
    done_event: threading.Event | None,
) -> None:
    if done_event is not None:
        done_event.wait()
    try:
        checkpointer_cm.__exit__(None, None, None)
    except Exception:
        pass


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
        checkpointer_cm = open_checkpointer(settings)
        checkpointer = checkpointer_cm.__enter__()
        deferred_close = False
        app: JobETLAgentApp | None = None
        try:
            graph = build_graph(settings, checkpointer)
            app = JobETLAgentApp(settings, graph, tracer=tracer, thread_id=thread_id)
            app.run()
        finally:
            if app is not None:
                app.request_turn_stop()
                if not app.wait_for_active_turn(timeout=5.0):
                    # Keep the manager alive until the worker exits so the shared
                    # checkpointer connection is never closed under it.
                    deferred_close = True
                    threading.Thread(
                        target=_close_checkpointer_when_done,
                        args=(checkpointer_cm, app.active_turn_done_event()),
                        name="jobetl-agent-checkpointer-close",
                        daemon=True,
                    ).start()
            if not deferred_close:
                checkpointer_cm.__exit__(None, None, None)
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
