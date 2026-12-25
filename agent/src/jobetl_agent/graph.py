"""LangGraph wiring for the JobETL agent (agent ↔ tools with Postgres memory)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Annotated, Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AnyMessage, SystemMessage
from langchain_core.tools import BaseTool
from langchain_deepseek import ChatDeepSeek
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from jobetl_agent.config import AgentSettings, get_database_url, require_deepseek_api_key
from jobetl_agent.db import ensure_langgraph_schema, open_connection
from jobetl_agent.prompts import SYSTEM_PROMPT
from jobetl_agent.tools import build_tools


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


def build_graph(
    settings: AgentSettings,
    checkpointer: Any,
    *,
    model: BaseChatModel | None = None,
    tools: Sequence[BaseTool] | None = None,
):
    """Compile the agent graph with the given checkpointer (Postgres in production)."""
    active_tools = list(tools) if tools is not None else build_tools(settings)
    if model is None:
        model = ChatDeepSeek(
            model=settings.agent_model,
            api_key=require_deepseek_api_key(settings),
            timeout=60.0,
            max_retries=2,
        )
    llm_with_tools = model.bind_tools(active_tools)

    def agent_node(state: AgentState) -> dict[str, list[AnyMessage]]:
        response = llm_with_tools.invoke([SystemMessage(content=SYSTEM_PROMPT), *state["messages"]])
        return {"messages": [response]}

    builder = StateGraph(AgentState)
    builder.add_node("agent", agent_node)
    builder.add_node("tools", ToolNode(active_tools))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", tools_condition)
    builder.add_edge("tools", "agent")
    return builder.compile(checkpointer=checkpointer)


@contextmanager
def open_checkpointer(settings: AgentSettings) -> Iterator[PostgresSaver]:
    """Open a Postgres-backed checkpointer isolated in the configured schema."""
    database_url = get_database_url(settings)
    schema = settings.langgraph_schema
    ensure_langgraph_schema(database_url, schema=schema)
    with open_connection(database_url, schema=schema, autocommit=True) as conn:
        saver = PostgresSaver(conn)
        saver.setup()
        yield saver
