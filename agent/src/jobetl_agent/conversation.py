"""Shared single-turn conversation helpers for the CLI and TUI front ends."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage

RECURSION_LIMIT = 10


def message_text(message: AIMessage) -> str:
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
