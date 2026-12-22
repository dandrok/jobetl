"""CLI chat entrypoint for the JobETL Python agent."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage

from jobetl_agent.config import AgentSettings, get_settings, require_deepseek_api_key
from jobetl_agent.graph import build_graph, open_checkpointer
from jobetl_agent.security import collect_secret_values, safe_error_message
from jobetl_agent.tracing import (
    flush_tracing,
    shutdown_tracing,
    start_tracing,
)

RECURSION_LIMIT = 10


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


def _message_text(message: AIMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(part for part in parts if part)
    return str(content)


def _final_ai_text(result: dict[str, Any]) -> str:
    for message in reversed(result.get("messages", [])):
        if isinstance(message, AIMessage):
            text = _message_text(message).strip()
            return text or "(no response)"
    return "(no response)"


def _unanswered_tool_call_start(messages: list[Any]) -> int | None:
    for index, message in enumerate(messages):
        if not isinstance(message, AIMessage) or not message.tool_calls:
            continue
        expected = {call.get("id") for call in message.tool_calls if call.get("id")}
        answered: set[str] = set()
        cursor = index + 1
        while cursor < len(messages) and isinstance(messages[cursor], ToolMessage):
            answered.add(messages[cursor].tool_call_id)
            cursor += 1
        if expected - answered:
            return index
    return None


def _repair_unanswered_tool_calls(graph: Any, config: dict[str, Any]) -> None:
    """Drop a half-finished tool exchange left by an interrupt so the next turn is valid."""
    get_state = getattr(graph, "get_state", None)
    update_state = getattr(graph, "update_state", None)
    if not callable(get_state) or not callable(update_state):
        return
    snapshot = get_state(config)
    values = getattr(snapshot, "values", None)
    if not isinstance(values, dict):
        return
    messages = values.get("messages") or []
    start = _unanswered_tool_call_start(messages)
    if start is None:
        return
    stale_ids = [getattr(message, "id", None) for message in messages[start:]]
    removals = [RemoveMessage(id=message_id) for message_id in stale_ids if message_id]
    if removals:
        update_state(config, {"messages": removals})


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

        run_config: dict[str, Any] = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": RECURSION_LIMIT,
        }
        if handler is not None:
            run_config["callbacks"] = [handler]
            run_config["metadata"] = {
                "langfuse_session_id": thread_id,
                "langfuse_tags": ["python-agent", "v1"],
            }
        try:
            _repair_unanswered_tool_calls(graph, run_config)
            result = graph.invoke({"messages": [HumanMessage(content=text)]}, config=run_config)
            output_fn(_final_ai_text(result))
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
