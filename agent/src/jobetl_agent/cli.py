"""CLI chat entrypoint for the JobETL Python agent."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from typing import Any
from uuid import uuid4

from jobetl_agent.config import AgentSettings, get_settings, require_deepseek_api_key
from jobetl_agent.conversation import run_turn
from jobetl_agent.graph import build_graph, open_checkpointer
from jobetl_agent.security import collect_secret_values, safe_error_message
from jobetl_agent.tracing import (
    flush_tracing,
    shutdown_tracing,
    start_tracing,
)


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jobetl-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)
    chat = subparsers.add_parser("chat", help="Chat with your stored job offers")
    chat.add_argument("--thread", default="cli", help="Conversation thread id (default: cli)")
    chat.add_argument(
        "--new-thread",
        action="store_true",
        help="Start a fresh conversation thread instead of resuming --thread",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_thread_id(args: argparse.Namespace) -> str:
    if args.new_thread:
        return f"{args.thread}-{uuid4().hex[:8]}"
    return args.thread


def run_chat(
    settings: AgentSettings,
    *,
    thread_id: str,
    graph: Any,
    tracer: Any | None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> None:
    """Interactive chat loop; per-turn failures are printed (redacted) and the loop continues."""
    secrets = collect_secret_values(settings)
    handler = None
    if tracer is not None:
        from langfuse.langchain import CallbackHandler

        handler = CallbackHandler()

    output_fn(f"[thread] {thread_id}")
    while True:
        try:
            user_input = input_fn("you> ")
        except EOFError:
            break
        if user_input is None:
            break
        text = user_input.strip()
        if not text:
            continue
        if text.lower() in {"exit", "quit"}:
            break
        try:
            output_fn(run_turn(graph, thread_id, text, handler))
        except Exception as error:
            output_fn(f"Error: {safe_error_message(error, secrets)}")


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
            run_chat(settings, thread_id=thread_id, graph=graph, tracer=tracer)
    except KeyboardInterrupt:
        print("\nbye")
    except Exception as error:
        print(f"Error: {safe_error_message(error, secrets)}")
        exit_code = 1
    finally:
        flush_tracing(tracer)
        shutdown_tracing(tracer)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
