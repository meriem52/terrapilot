"""TerraPilot as a Google ADK agent (Agent Development Kit, https://google.github.io/adk-docs/).

The LangGraph agent (``agent.py``) follows a fixed path: retrieve, generate, check, fix. This one hands the
same tools to an ADK ``LlmAgent`` and lets the model decide the order. It is useful to compare the two
designs, to run TerraPilot in ``adk web`` / ``adk run``, or to plug it into a larger multi-agent ADK system.

The safety rules do not change:
* the tools are the ``Toolbox`` methods, so every call is audited and confined to a workspace;
* ``apply`` is not a tool: changing real infrastructure stays a human decision, made with ``terrapilot apply``.

Install:  pip install -e ".[adk]"          (google-adk needs Python 3.11+)
Run:      terrapilot adk "A private encrypted bucket for invoices, dev, owner team-billing, cost center cc-4410"
          adk web adk_agents               (ADK dev UI, see adk_agents/terrapilot_agent/agent.py)
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import InMemoryRunner
from google.genai import types

from . import prompts
from .tools import Toolbox, ToolError

APP_NAME = "terrapilot"

DEFAULT_ADK_MODELS = {"gemini": "gemini-3.8-flash", "anthropic": "claude-sonnet-5-5", "groq": "groq/openai/gpt-oss-120b"}

INSTRUCTION = prompts.SYSTEM.split("Answer format")[0] + """
How to work, with the tools:
1. Call search_modules with the request, then read_module for each module you will use, and platform_rules.
2. Call create_workspace once. Use the `module_source_prefix` it returns: a module `storage_bucket` has
   source = "<module_source_prefix>/storage_bucket".
3. Write main.tf, variables.tf and outputs.tf with write_terraform_files.
4. Call run_checks. If `passed` is false, read `blocking` and the failed checks, fix the files and run the
   checks again. Stop after {max_fix} fix attempts.
5. When the checks pass, call explain_plan, then answer the developer with: the workspace path, what the plan
   creates, what needs explicit approval, and your notes (assumptions, deviations from the request).
   Remind them that nothing was applied: a person applies the plan with `terrapilot apply <workspace>`.
If the checks still fail after the last attempt, say so and list what is still blocking.
"""


def build_tools(tb: Toolbox) -> list:
    """The Toolbox methods as plain functions, the form ADK turns into function tools.

    A ToolError comes back as {"error": ...} so the model can read it and correct itself.
    """

    def _safe(fn, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return {"result": fn(*args, **kwargs)}
        except ToolError as exc:
            return {"error": str(exc)}

    def search_modules(query: str) -> dict[str, Any]:
        """Find the platform modules that match a need described in plain words (e.g. 'private bucket')."""
        return _safe(tb.search_modules, query, k=3)

    def read_module(name: str) -> dict[str, Any]:
        """Documentation, inputs and example of one platform module, by its name (e.g. 'storage_bucket')."""
        return _safe(tb.read_module, name)

    def platform_rules() -> dict[str, Any]:
        """Rules every configuration must follow: tags, regions, encryption, network exposure."""
        return _safe(tb.platform_rules)

    def create_workspace(name: str) -> dict[str, Any]:
        """Create a working directory (lowercase letters, digits and dashes). Returns its path and the module source prefix."""
        try:
            path = tb.create_workspace(name)
        except ToolError as exc:
            return {"error": str(exc)}
        return {"workspace": path, "module_source_prefix": tb.module_source(Path(path), "").rstrip("/")}

    def write_terraform_files(workspace: str, files: dict[str, str]) -> dict[str, Any]:
        """Write .tf files into a workspace. `files` maps a file name (e.g. 'main.tf') to its full content."""
        return _safe(tb.write_files, workspace, files)

    def run_checks(workspace: str) -> dict[str, Any]:
        """terraform fmt/init/validate/plan in a credential-less sandbox, tflint, checkov and the platform policies."""
        return _safe(tb.run_checks, workspace)

    def explain_plan(workspace: str) -> dict[str, Any]:
        """What the last plan would create, change, replace or destroy."""
        return _safe(tb.explain_plan, workspace)

    return [search_modules, read_module, platform_rules, create_workspace, write_terraform_files, run_checks, explain_plan]


def build_model(provider: str, model: str | None = None) -> str | BaseLlm:
    """Gemini by name (GOOGLE_API_KEY or GEMINI_API_KEY), Claude through the Anthropic API, anything else through LiteLLM."""
    model = model or DEFAULT_ADK_MODELS.get(provider)
    if not model:
        raise ValueError(f"set TERRAPILOT_MODEL for provider {provider!r} (a LiteLLM model id such as 'openai/gpt-5')")
    if provider == "gemini":
        if not os.getenv("GOOGLE_API_KEY") and os.getenv("GEMINI_API_KEY"):
            os.environ["GOOGLE_API_KEY"] = os.environ["GEMINI_API_KEY"]
        return model
    if provider == "anthropic":
        from google.adk.models.anthropic_llm import AnthropicLlm

        return AnthropicLlm(model=model)
    try:
        from google.adk.models.lite_llm import LiteLlm
    except ImportError as exc:  # pragma: no cover - depends on the installed extras
        raise RuntimeError("other providers go through LiteLLM: pip install 'google-adk[extensions]'") from exc
    return LiteLlm(model=model)


def build_agent(tools: Toolbox | None = None, model: str | BaseLlm | None = None) -> LlmAgent:
    tb = tools or Toolbox()
    if model is None:
        model = build_model(tb.settings.provider, tb.settings.model)
    return LlmAgent(
        name="terrapilot",
        model=model,
        description="Writes validated, policy-checked Terraform for the internal cloud platform. Never applies it.",
        instruction=INSTRUCTION.replace("{max_fix}", str(tb.settings.max_fix_attempts)),
        tools=build_tools(tb),
    )


async def run_async(request: str, tools: Toolbox | None = None, model: str | BaseLlm | None = None,
                    workspace_name: str | None = None) -> dict[str, Any]:
    """Run one request to the end. Returns the agent's final answer and the tools it called, in order."""
    tb = tools or Toolbox()
    agent = build_agent(tb, model)
    runner = InMemoryRunner(agent=agent, app_name=APP_NAME)
    user_id, session_id = tb.settings.actor, uuid.uuid4().hex
    await runner.session_service.create_session(app_name=APP_NAME, user_id=user_id, session_id=session_id)
    text = request if not workspace_name else f"{request}\n\nWorkspace name: {workspace_name}"
    tb.audit.record("request", agent="adk", request=request)

    calls: list[str] = []
    answer = ""
    async for event in runner.run_async(user_id=user_id, session_id=session_id,
                                        new_message=types.Content(role="user", parts=[types.Part(text=text)])):
        calls.extend(fc.name for fc in event.get_function_calls())
        if event.is_final_response() and event.content and event.content.parts:
            answer = "".join(p.text or "" for p in event.content.parts)
    tb.audit.record("result", agent="adk", tool_calls=len(calls))
    return {"answer": answer, "tool_calls": calls}


def run(request: str, tools: Toolbox | None = None, model: str | BaseLlm | None = None,
        workspace_name: str | None = None) -> dict[str, Any]:
    return asyncio.run(run_async(request, tools, model, workspace_name))
