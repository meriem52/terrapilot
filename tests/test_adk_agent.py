"""The Google ADK agent, driven by a scripted model: no network, no API key."""

from collections.abc import AsyncGenerator

import pytest

pytest.importorskip("google.adk")

from google.adk.models.base_llm import BaseLlm  # noqa: E402
from google.adk.models.llm_request import LlmRequest  # noqa: E402
from google.adk.models.llm_response import LlmResponse  # noqa: E402
from google.genai import types  # noqa: E402

from terrapilot import adk_agent  # noqa: E402

MAIN_TF = 'module "invoices" {}\n'


class ScriptedModel(BaseLlm):
    """Plays a fixed list of turns. A turn is either text or a list of (tool name, args); "{ws}" is replaced
    by the workspace path the agent received from create_workspace."""

    turns: list = []
    requests: list = []

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        self.requests.append(llm_request)
        turn = self.turns.pop(0)
        if isinstance(turn, str):
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=turn)]))
            return
        ws = _workspace_from(llm_request)
        parts = [types.Part(function_call=types.FunctionCall(name=name, args=_fill(args, ws))) for name, args in turn]
        yield LlmResponse(content=types.Content(role="model", parts=parts))


def _workspace_from(req: LlmRequest) -> str:
    for content in req.contents:
        for part in content.parts or []:
            resp = part.function_response
            if resp and resp.name == "create_workspace" and "workspace" in (resp.response or {}):
                return resp.response["workspace"]
    return ""


def _fill(value, ws):
    if isinstance(value, str):
        return value.replace("{ws}", ws)
    if isinstance(value, dict):
        return {k: _fill(v, ws) for k, v in value.items()}
    return value


def fake_report(passed: bool) -> dict:
    return {"checks": [], "findings": [], "blocking": [] if passed else ["validate"], "needs_approval": [],
            "passed": passed, "plan_counts": {"create": 1}}


def test_tools_exclude_apply(tools):
    names = [f.__name__ for f in adk_agent.build_tools(tools)]
    assert "apply" not in names
    assert names == ["search_modules", "read_module", "platform_rules", "create_workspace",
                     "write_terraform_files", "run_checks", "explain_plan"]


def test_tool_errors_go_back_to_the_model(tools):
    by_name = {f.__name__: f for f in adk_agent.build_tools(tools)}
    ws = by_name["create_workspace"]("adk-errors")["workspace"]
    assert "error" in by_name["write_terraform_files"](ws, {"../escape.tf": "x"})
    assert "error" in by_name["read_module"]("../rules")
    assert by_name["write_terraform_files"](ws, {"main.tf": MAIN_TF}) == {"result": ["main.tf"]}


def test_adk_agent_writes_checks_fixes_and_answers(tools, monkeypatch):
    reports = iter([fake_report(False), fake_report(True)])
    monkeypatch.setattr(tools, "run_checks", lambda ws: next(reports))
    monkeypatch.setattr(tools, "explain_plan", lambda ws: "+ module.invoices.aws_s3_bucket.this (aws_s3_bucket)")
    model = ScriptedModel(model="scripted", turns=[
        [("search_modules", {"query": "private bucket"}), ("platform_rules", {})],
        [("create_workspace", {"name": "invoices-dev"})],
        [("write_terraform_files", {"workspace": "{ws}", "files": {"main.tf": "broken"}})],
        [("run_checks", {"workspace": "{ws}"})],
        [("write_terraform_files", {"workspace": "{ws}", "files": {"main.tf": MAIN_TF}})],
        [("run_checks", {"workspace": "{ws}"})],
        [("explain_plan", {"workspace": "{ws}"})],
        "Creates a private bucket. Nothing was applied.",
    ])
    result = adk_agent.run("a private bucket for invoices", tools, model=model)

    assert result["answer"] == "Creates a private bucket. Nothing was applied."
    assert result["tool_calls"] == ["search_modules", "platform_rules", "create_workspace", "write_terraform_files",
                                    "run_checks", "write_terraform_files", "run_checks", "explain_plan"]
    ws = tools.settings.workspace_root / "invoices-dev"
    assert (ws / "main.tf").read_text(encoding="utf-8") == MAIN_TF
    assert "apply" not in model.requests[0].tools_dict
    audited = [e["tool"] for e in tools.audit.entries() if e["event"] == "tool_call"]
    assert audited[:3] == ["search_modules", "platform_rules", "create_workspace"]
