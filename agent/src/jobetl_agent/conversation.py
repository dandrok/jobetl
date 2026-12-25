"""Shared single-turn conversation helpers for the CLI and TUI front ends."""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from threading import Event
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    RemoveMessage,
    ToolMessage,
)

RECURSION_LIMIT = 25

_active_stop_event: ContextVar[Event | None] = ContextVar("jobetl_active_stop_event", default=None)


def get_active_stop_event() -> Event | None:
    """Return the stop event bound to the current stream_turn call, if any."""
    return _active_stop_event.get()


def _content_text(content: Any) -> str:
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


def message_text(message: AIMessage) -> str:
    return _content_text(message.content)


def final_ai_text(result: dict[str, Any]) -> str:
    for message in reversed(result.get("messages", [])):
        if isinstance(message, AIMessage):
            text = message_text(message).strip()
            return text or "(no response)"
    return "(no response)"


def unanswered_tool_call_start(messages: list[Any]) -> int | None:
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


def repair_unanswered_tool_calls(graph: Any, config: dict[str, Any]) -> None:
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
    start = unanswered_tool_call_start(messages)
    if start is None:
        return
    stale_ids = [getattr(message, "id", None) for message in messages[start:]]
    removals = [RemoveMessage(id=message_id) for message_id in stale_ids if message_id]
    if removals:
        update_state(config, {"messages": removals})


def build_run_config(thread_id: str, handler: Any | None = None) -> dict[str, Any]:
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": RECURSION_LIMIT,
    }
    if handler is not None:
        config["callbacks"] = [handler]
        config["metadata"] = {
            "langfuse_session_id": thread_id,
            "langfuse_tags": ["python-agent", "v1"],
        }
    return config


def run_turn(
    graph: Any,
    thread_id: str,
    text: str,
    handler: Any | None = None,
) -> str:
    """Run one user turn on the graph and return the final assistant text."""
    config = build_run_config(thread_id, handler)
    repair_unanswered_tool_calls(graph, config)
    result = graph.invoke({"messages": [HumanMessage(content=text)]}, config=config)
    return final_ai_text(result)


def _tool_call_name(chunk: AIMessageChunk) -> str | None:
    for call in getattr(chunk, "tool_calls", None) or []:
        if isinstance(call, dict) and call.get("name"):
            return str(call["name"])
    for item in getattr(chunk, "tool_call_chunks", None) or []:
        if isinstance(item, dict) and item.get("name"):
            return str(item["name"])
    return None


def _unpack_stream_item(item: Any) -> tuple[str, Any]:
    if isinstance(item, tuple) and len(item) == 2 and item[0] in ("messages", "custom"):
        return str(item[0]), item[1]
    return "messages", item


def stream_turn(
    graph: Any,
    thread_id: str,
    text: str,
    handler: Any | None = None,
    on_event: Callable[[str, str], None] | None = None,
    stop_event: Event | None = None,
) -> str:
    """Run one turn on the graph, streaming text/tool progress via on_event.

    Events: ("tool_call", name), ("tool_done", name), ("status", text), ("reset", ""),
    ("token", text).
    The synchronous graph stream is used because the Postgres checkpointer is sync.
    Setting stop_event asks the loop to stop consuming the stream at the next chunk.
    """
    config = build_run_config(thread_id, handler)
    repair_unanswered_tool_calls(graph, config)
    parts: list[str] = []

    def emit(kind: str, data: str = "") -> None:
        if on_event is not None:
            on_event(kind, data)

    if stop_event is not None and stop_event.is_set():
        return "(no response)"

    stop_token = _active_stop_event.set(stop_event) if stop_event is not None else None
    stream_iter = graph.stream(
        {"messages": [HumanMessage(content=text)]},
        config=config,
        stream_mode=["messages", "custom"],
    )
    try:
        for item in stream_iter:
            if stop_event is not None and stop_event.is_set():
                break
            mode, payload = _unpack_stream_item(item)
            if mode == "custom":
                status = payload.get("status") if isinstance(payload, dict) else payload
                if status:
                    emit("status", str(status))
                continue
            chunk, _meta = payload
            if isinstance(chunk, ToolMessage):
                emit("tool_done", str(getattr(chunk, "name", None) or "tool"))
                continue
            if not isinstance(chunk, AIMessageChunk):
                continue
            if getattr(chunk, "tool_call_chunks", None) or getattr(chunk, "tool_calls", None):
                if parts:
                    parts.clear()
                    emit("reset")
                emit("tool_call", _tool_call_name(chunk) or "")
                continue
            piece = _content_text(getattr(chunk, "content", ""))
            if piece:
                parts.append(piece)
                emit("token", "".join(parts))
    finally:
        if stop_token is not None:
            _active_stop_event.reset(stop_token)
        close = getattr(stream_iter, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    if parts:
        return "".join(parts)
    if stop_event is not None and stop_event.is_set():
        return "(no response)"
    get_state = getattr(graph, "get_state", None)
    if callable(get_state):
        snapshot = get_state(config)
        values = getattr(snapshot, "values", None)
        if isinstance(values, dict):
            fallback = final_ai_text(values)
            if fallback != "(no response)":
                return fallback
    return "(no response)"
