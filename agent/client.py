"""MCP client lifecycle wrapper and switchable LLM provider factory."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

# Avoid blocking startup on remote LiteLLM pricing fetches in offline/sandbox environments.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm
from dotenv import load_dotenv
from fastmcp.client.transports import StdioTransport
from langchain.mcp import MCPAdapter
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langchain_litellm import ChatLiteLLM

# Drop provider-unsupported optional params (e.g. temperature on newer Gemini models).
litellm.drop_params = True


def build_llm(
    model: str | None = None,
    temperature: float = 0.0,
    max_retries: int = 2,
) -> BaseChatModel:
    """Instantiate a switchable chat model via LiteLLM using .env settings.

    Supported env vars:
      - LLM_MODEL (e.g., gemini/gemini-3.5-flash-lite, groq/llama-3.3-70b-versatile,
        openai/gpt-4o-mini, ollama/llama3.1)
      - Provider keys: GEMINI_API_KEY, GROQ_API_KEY, OPENAI_API_KEY, OLLAMA_BASE_URL
    """
    load_dotenv()
    resolved_model = model or os.getenv("LLM_MODEL") or "gemini/gemini-3.5-flash-lite"

    kwargs: dict[str, Any] = {
        "model": resolved_model,
        "temperature": temperature,
        "max_retries": max_retries,
    }
    if resolved_model.startswith("ollama/") and os.getenv("OLLAMA_BASE_URL"):
        kwargs["api_base"] = os.getenv("OLLAMA_BASE_URL")

    return ChatLiteLLM(**kwargs)


class McpSqlClient:
    """Async context manager connecting LangChain/LangGraph to safe-sql-mcp."""

    def __init__(
        self,
        *,
        config_path: Path | str = "configs/policy.yaml",
        db_path: Path | str = "db/chinook.sqlite",
        audit_log_path: Path | str = "logs/audit.jsonl",
        server_url: str | None = None,
        cwd: Path | str | None = None,
    ) -> None:
        self._config_path = str(config_path)
        self._db_path = str(db_path)
        self._audit_log_path = str(audit_log_path)
        self._server_url = server_url
        self._cwd = str(cwd or Path.cwd())
        self._adapter: MCPAdapter | None = None
        self._tools: list[BaseTool] = []

    async def __aenter__(self) -> McpSqlClient:
        if self._server_url:
            target: Any = self._server_url
        else:
            target = StdioTransport(
                command=sys.executable,
                args=[
                    "-m",
                    "server.main",
                    "--transport",
                    "stdio",
                    "--config",
                    self._config_path,
                    "--db",
                    self._db_path,
                    "--audit-log",
                    self._audit_log_path,
                ],
                cwd=self._cwd,
            )

        self._adapter = MCPAdapter(target)
        await self._adapter.__aenter__()
        self._tools = await self._adapter.list_tools()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._adapter is not None:
            await self._adapter.__aexit__(exc_type, exc_val, exc_tb)
            self._adapter = None
            self._tools = []

    @property
    def tools(self) -> list[BaseTool]:
        """LangChain-compatible async tools discovered from the MCP server."""
        return list(self._tools)

    async def read_schema_overview(self) -> str:
        """Read the `schema://chinook/overview` MCP resource as Markdown text."""
        if self._adapter is None:
            raise RuntimeError("McpSqlClient must be entered as an async context manager.")
        contents = await self._adapter.client.read_resource("schema://chinook/overview")
        if not contents:
            return ""
        return getattr(contents[0], "text", str(contents[0]))
