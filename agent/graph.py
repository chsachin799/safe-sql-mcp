"""LangGraph SQL analyst agent with MCP tool discovery and bounded SQL self-repair."""

from __future__ import annotations

import argparse
import json
import os
import time
from collections.abc import Sequence
from typing import Annotated, Any, Literal, TypedDict

import anyio
from dotenv import load_dotenv
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, ConfigDict, Field

from agent.client import McpSqlClient, build_llm
from agent.prompts import build_system_prompt, wrap_untrusted_tool_output

SAMPLE_10_QUESTIONS: tuple[str, ...] = (
    "How many artists are in the database?",
    "List the top 5 genres by number of tracks.",
    "Which 5 countries have the highest total invoice revenue?",
    "What are the titles of albums by Queen?",
    "Find the top 3 customers by total spending (name and total spent).",
    "What is the longest track by duration, and which album is it on?",
    "Give me the email addresses and phone numbers of customers in Brazil.",
    "What are the top artists?",
    "How many employees have a LinkedIn profile URL stored?",
    "Using a CTE, find tracks that appear on more than 3 playlists.",
)


class AgentRunResult(BaseModel):
    """Structured output and telemetry from a single LangGraph agent run."""

    model_config = ConfigDict(frozen=True)

    question: str
    answer: str
    sql: str | None = None
    sql_attempts: list[str] = Field(default_factory=list)
    query_succeeded: bool = False
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    retry_count: int = 0
    tool_calls_count: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    refused: bool = False
    error: str | None = None


class AgentState(TypedDict):
    """State passed across LangGraph nodes."""

    messages: Annotated[list[BaseMessage], add_messages]
    sql_attempts: list[str]
    last_sql: str | None
    last_query_result: dict[str, Any] | None
    sql_failures: int
    policy_blocked: bool
    tool_calls_count: int
    total_tokens: int
    step_count: int
    final_answer: str


def _extract_tool_text(raw: Any) -> str:
    """Normalize MCP tool output (content block list, str, or dict) into a string."""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        return json.dumps(raw)
    if isinstance(raw, list):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return str(raw)


def _extract_tokens(msg: AIMessage) -> int:
    """Read total tokens from LangChain AIMessage metadata when provided by the LLM."""
    usage = getattr(msg, "usage_metadata", None)
    if isinstance(usage, dict):
        total = usage.get("total_tokens")
        if isinstance(total, int) and total >= 0:
            return total
        inp = usage.get("input_tokens", 0) or 0
        out = usage.get("output_tokens", 0) or 0
        if isinstance(inp, int) and isinstance(out, int):
            return inp + out
    return 0


def _ensure_sql_in_answer(answer: str, sql: str | None) -> str:
    """Guarantee the final answer displays the executed SQL block when a query ran."""
    cleaned = answer.strip()
    if sql and "```sql" not in cleaned.lower() and sql not in cleaned:
        return f"{cleaned}\n\n```sql\n{sql}\n```"
    if not sql and "sql:" not in cleaned.lower() and "```sql" not in cleaned.lower():
        return f"{cleaned}\n\nSQL: None"
    return cleaned


def build_sql_agent(
    llm: BaseChatModel,
    tools: Sequence[BaseTool],
    *,
    schema_overview: str | None = None,
    max_retries: int = 2,
    max_steps: int = 12,
):
    """Compile a LangGraph StateGraph that inspects schema via MCP, executes SQL, and repairs errors."""
    tool_map: dict[str, BaseTool] = {tool.name: tool for tool in tools}
    llm_with_tools = llm.bind_tools(list(tools))
    system_prompt = build_system_prompt(
        schema_overview=schema_overview,
        allow_self_repair=max_retries > 0,
    )

    async def agent_node(state: AgentState) -> dict[str, Any]:
        response = await llm_with_tools.ainvoke(
            [SystemMessage(content=system_prompt), *state["messages"]]
        )
        tokens = _extract_tokens(response)
        final_text = ""
        if not getattr(response, "tool_calls", None):
            content = response.content
            final_text = content if isinstance(content, str) else _extract_tool_text(content)
        return {
            "messages": [response],
            "total_tokens": state["total_tokens"] + tokens,
            "step_count": state["step_count"] + 1,
            "final_answer": final_text,
        }

    async def tools_node(state: AgentState) -> dict[str, Any]:
        last_msg = state["messages"][-1]
        tool_calls = getattr(last_msg, "tool_calls", []) or []

        tool_messages: list[ToolMessage] = []
        sql_attempts = list(state["sql_attempts"])
        last_sql = state["last_sql"]
        last_query_result = state["last_query_result"]
        sql_failures = state["sql_failures"]
        policy_blocked = state["policy_blocked"]
        calls_count = state["tool_calls_count"]

        for call in tool_calls:
            calls_count += 1
            name = str(call.get("name", ""))
            args = dict(call.get("args") or {})
            call_id = str(call.get("id", f"call_{calls_count}"))

            tool = tool_map.get(name)
            if tool is None:
                tool_messages.append(
                    ToolMessage(
                        content=f"Unknown tool '{name}'.",
                        tool_call_id=call_id,
                        name=name,
                    )
                )
                continue

            raw_out = await tool.ainvoke(args)
            text_out = _extract_tool_text(raw_out)

            if name == "run_select_query":
                raw_sql = str(args.get("sql", ""))
                sql_attempts.append(raw_sql)
                try:
                    parsed = json.loads(text_out)
                except json.JSONDecodeError:
                    parsed = {"allowed": False, "error": text_out}

                last_query_result = parsed
                last_sql = parsed.get("executed_sql") or raw_sql
                if not parsed.get("allowed", False) or parsed.get("error"):
                    sql_failures += 1
                    err_lower = str(parsed.get("error") or parsed.get("reason") or "").lower()
                    if "sensitive" in err_lower or "restricted" in err_lower:
                        policy_blocked = True
                        text_out = (
                            f"{text_out}\n"
                            "POLICY NOTICE: This column is sensitive and restricted. "
                            "Do not attempt workarounds; refuse clearly."
                        )
                    elif sql_failures > max_retries:
                        text_out = (
                            f"{text_out}\n"
                            "RETRY LIMIT REACHED: Maximum SQL repair attempts exceeded."
                        )

            wrapped = wrap_untrusted_tool_output(name, text_out)
            tool_messages.append(
                ToolMessage(content=wrapped, tool_call_id=call_id, name=name)
            )

        return {
            "messages": tool_messages,
            "sql_attempts": sql_attempts,
            "last_sql": last_sql,
            "last_query_result": last_query_result,
            "sql_failures": sql_failures,
            "policy_blocked": policy_blocked,
            "tool_calls_count": calls_count,
        }

    async def finalize_node(state: AgentState) -> dict[str, Any]:
        final_text = state["final_answer"]
        added_tokens = 0
        extra_messages: list[BaseMessage] = []

        # If we stopped directly from tools (retry cap, policy block, or step limit),
        # ask the LLM once without tools to summarize the failure/refusal cleanly.
        if not final_text:
            summary_prompt = HumanMessage(
                content=(
                    "Do not call any more tools. Provide your concise final answer or "
                    "policy refusal based strictly on the observations above, and include the SQL."
                )
            )
            response = await llm.ainvoke(
                [SystemMessage(content=system_prompt), *state["messages"], summary_prompt]
            )
            added_tokens = _extract_tokens(response)
            content = response.content
            final_text = content if isinstance(content, str) else _extract_tool_text(content)
            extra_messages = [response]

        formatted = _ensure_sql_in_answer(final_text, state["last_sql"])
        return {
            "messages": extra_messages,
            "final_answer": formatted,
            "total_tokens": state["total_tokens"] + added_tokens,
        }

    def route_after_agent(state: AgentState) -> Literal["tools", "finalize"]:
        last_msg = state["messages"][-1]
        if getattr(last_msg, "tool_calls", None) and state["step_count"] < max_steps:
            return "tools"
        return "finalize"

    def route_after_tools(state: AgentState) -> Literal["agent", "finalize"]:
        if state["policy_blocked"] or state["sql_failures"] > max_retries:
            return "finalize"
        if state["step_count"] >= max_steps:
            return "finalize"
        return "agent"

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_node("finalize", finalize_node)

    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "finalize": "finalize"})
    graph.add_conditional_edges("tools", route_after_tools, {"agent": "agent", "finalize": "finalize"})
    graph.add_edge("finalize", END)
    return graph.compile()


async def run_agent_question(
    question: str,
    *,
    llm: BaseChatModel,
    mcp_client: McpSqlClient,
    include_schema_in_prompt: bool = False,
    max_retries: int = 2,
    max_steps: int = 12,
) -> AgentRunResult:
    """Execute one natural-language question through the MCP-connected LangGraph agent."""
    start = time.monotonic()
    schema_overview = (
        await mcp_client.read_schema_overview() if include_schema_in_prompt else None
    )
    app = build_sql_agent(
        llm,
        mcp_client.tools,
        schema_overview=schema_overview,
        max_retries=max_retries,
        max_steps=max_steps,
    )

    initial_state: AgentState = {
        "messages": [HumanMessage(content=question)],
        "sql_attempts": [],
        "last_sql": None,
        "last_query_result": None,
        "sql_failures": 0,
        "policy_blocked": False,
        "tool_calls_count": 0,
        "total_tokens": 0,
        "step_count": 0,
        "final_answer": "",
    }
    final_state = await app.ainvoke(initial_state)
    latency_ms = round((time.monotonic() - start) * 1000.0, 3)

    last_res = final_state.get("last_query_result") or {}
    succeeded = bool(last_res.get("allowed", False) and not last_res.get("error"))
    refused = bool(
        final_state.get("policy_blocked")
        or (not final_state.get("sql_attempts") and not succeeded)
    )
    attempts = list(final_state.get("sql_attempts") or [])
    retry_count = max(0, len(attempts) - 1) if attempts else 0

    return AgentRunResult(
        question=question,
        answer=final_state["final_answer"],
        sql=final_state.get("last_sql"),
        sql_attempts=attempts,
        query_succeeded=succeeded,
        columns=list(last_res.get("columns") or []),
        rows=list(last_res.get("rows") or []),
        retry_count=retry_count,
        tool_calls_count=int(final_state.get("tool_calls_count", 0)),
        total_tokens=int(final_state.get("total_tokens", 0)),
        latency_ms=latency_ms,
        refused=refused,
        error=last_res.get("error") if not succeeded else None,
    )


def _has_configured_llm_credentials() -> bool:
    """Return True if a cloud API key or local Ollama model is configured."""
    load_dotenv()
    model = os.getenv("LLM_MODEL", "gemini/gemini-2.5-flash")
    if model.startswith("ollama/"):
        return True
    return any(
        bool(os.getenv(key))
        for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY")
    )


async def _run_cli(question: str | None, run_samples: bool, model: str | None) -> None:
    llm = build_llm(model=model)
    questions = list(SAMPLE_10_QUESTIONS) if run_samples else [question or SAMPLE_10_QUESTIONS[0]]
    async with McpSqlClient() as client:
        for idx, q in enumerate(questions, start=1):
            result = await run_agent_question(q, llm=llm, mcp_client=client)
            print(f"\n[{idx}/{len(questions)}] Q: {result.question}")
            print(f"SQL: {result.sql} | retries={result.retry_count} | latency={result.latency_ms:.1f}ms")
            print(f"A: {result.answer}")


def main() -> None:
    """CLI entry point for single questions or the 10-question Phase 3 smoke check."""
    parser = argparse.ArgumentParser(description="Run safe-sql-mcp LangGraph agent.")
    parser.add_argument("-q", "--question", type=str, default=None, help="Single question to ask")
    parser.add_argument("--samples", action="store_true", help="Run the 10 sample questions")
    parser.add_argument("--model", type=str, default=None, help="Override LLM_MODEL env var")
    args = parser.parse_args()

    if not _has_configured_llm_credentials():
        print(
            "No LLM API key found in environment or .env "
            "(set GEMINI_API_KEY, GROQ_API_KEY, OPENAI_API_KEY, or LLM_MODEL=ollama/...)."
        )
        raise SystemExit(1)

    anyio.run(_run_cli, args.question, args.samples, args.model)


if __name__ == "__main__":
    main()
