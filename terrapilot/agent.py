"""The agent: a LangGraph state machine around the model and the tools.

    retrieve -> generate -> check --passed--> summarize -> END
                              |  ^
                       failed |  | (at most N attempts)
                              v  |
                              fix

The model never touches the infrastructure. It only writes files; the tools validate them,
and a person approves the plan before anything is applied.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import prompts
from .llm import LLM
from .tools import Toolbox

_FILE_BLOCK = re.compile(r"FILE:\s*([\w.\-/]+)\s*\n```[a-zA-Z]*\n(.*?)```", re.S)
_NOTES = re.compile(r"NOTES:\s*\n(.*?)(?=\nFILE:|\Z)", re.S)


class AgentState(TypedDict, total=False):
    request: str
    workspace: str
    workspace_name: str
    modules: list[str]
    context: str
    files: dict[str, str]
    notes: str
    report: dict[str, Any]
    attempts: int
    history: list[dict[str, Any]]
    status: str
    summary: str


def parse_files(text: str) -> tuple[dict[str, str], str]:
    files = {name.strip(): body for name, body in _FILE_BLOCK.findall(text)}
    notes_match = _NOTES.search(text)
    notes = notes_match.group(1).strip() if notes_match else ""
    return files, notes


class TerraPilotAgent:
    def __init__(self, llm: LLM, tools: Toolbox, max_fix_attempts: int | None = None) -> None:
        self.llm = llm
        self.tools = tools
        self.max_fix_attempts = tools.settings.max_fix_attempts if max_fix_attempts is None else max_fix_attempts
        self.graph = self._build()

    # ---- graph -----------------------------------------------------------------------------
    def _build(self):
        g = StateGraph(AgentState)
        g.add_node("retrieve", self.retrieve)
        g.add_node("generate", self.generate)
        g.add_node("check", self.check)
        g.add_node("fix", self.fix)
        g.add_node("summarize", self.summarize)
        g.add_node("give_up", self.give_up)
        g.add_edge(START, "retrieve")
        g.add_edge("retrieve", "generate")
        g.add_edge("generate", "check")
        g.add_conditional_edges("check", self.route, {"ok": "summarize", "retry": "fix", "stop": "give_up"})
        g.add_edge("fix", "check")
        g.add_edge("summarize", END)
        g.add_edge("give_up", END)
        return g.compile()

    def run(self, request: str, workspace_name: str) -> AgentState:
        workspace = self.tools.create_workspace(workspace_name)
        self.tools.audit.record("request", workspace=workspace, request=request)
        state: AgentState = {"request": request, "workspace": workspace, "workspace_name": workspace_name,
                             "attempts": 0, "history": []}
        final = self.graph.invoke(state, {"recursion_limit": 4 * (self.max_fix_attempts + 3)})
        self.tools.audit.record("result", workspace=workspace, status=final["status"], attempts=final["attempts"],
                                llm_calls=self.llm.usage.calls, input_tokens=self.llm.usage.input_tokens,
                                output_tokens=self.llm.usage.output_tokens)
        return final

    # ---- nodes -----------------------------------------------------------------------------
    def retrieve(self, state: AgentState) -> AgentState:
        hits = self.tools.search_modules(state["request"], k=3)
        modules = [h["module"] for h in hits if h["score"] > 0] or [p.name for p in sorted(self.tools.settings.modules_dir.iterdir()) if p.is_dir()]
        ws = Path(state["workspace"])
        docs = []
        for name in modules:
            source = self.tools.module_source(ws, name)
            docs.append(f"### module {name}  (source = \"{source}\")\n{self.tools.read_module(name)}")
        return {"modules": modules, "context": "\n\n".join(docs)}

    def generate(self, state: AgentState) -> AgentState:
        prompt = prompts.GENERATE.format(request=state["request"], workspace_name=state["workspace_name"],
                                         modules=state["context"], rules=self.tools.platform_rules())
        answer = self.llm.complete(prompts.SYSTEM, [{"role": "user", "content": prompt}])
        files, notes = parse_files(answer)
        if not files:
            files = {"main.tf": "# the model returned no file\n"}
        self.tools.write_files(state["workspace"], files)
        return {"files": files, "notes": notes}

    def check(self, state: AgentState) -> AgentState:
        started = time.perf_counter()
        report = self.tools.run_checks(state["workspace"])
        history = state.get("history", []) + [{
            "attempt": state.get("attempts", 0),
            "passed": report["passed"],
            "blocking": report["blocking"],
            "seconds": round(time.perf_counter() - started, 1),
        }]
        return {"report": report, "history": history}

    def route(self, state: AgentState) -> str:
        if state["report"]["passed"]:
            return "ok"
        if state.get("attempts", 0) < self.max_fix_attempts:
            return "retry"
        return "stop"

    def fix(self, state: AgentState) -> AgentState:
        report = state["report"]
        problems = [*_check_details(report, failed_only=True), *[b for b in report["blocking"] if b.startswith("[")]]
        warnings = _workspace_warnings(report)
        files = self.tools.read_files(state["workspace"])
        prompt = prompts.FIX.format(
            problems="\n".join(f"- {p}" for p in problems) or "- (none)",
            warnings="\n".join(f"- {w}" for w in warnings[:15]) or "- (none)",
            files="\n\n".join(f"FILE: {n}\n```hcl\n{c}```" for n, c in files.items()),
        )
        messages = [{"role": "user", "content": prompts.GENERATE.format(
            request=state["request"], workspace_name=state["workspace_name"], modules=state["context"],
            rules=self.tools.platform_rules())},
            {"role": "assistant", "content": "(previous answer, shown below as current files)"},
            {"role": "user", "content": prompt}]
        answer = self.llm.complete(prompts.SYSTEM, messages)
        new_files, notes = parse_files(answer)
        if new_files:
            self.tools.write_files(state["workspace"], new_files)
        return {"files": {**files, **new_files}, "notes": notes or state.get("notes", ""),
                "attempts": state.get("attempts", 0) + 1}

    def summarize(self, state: AgentState) -> AgentState:
        report = state["report"]
        status = "needs_approval" if report["needs_approval"] else "ready_for_review"
        resources = self._resources(state)
        prompt = prompts.SUMMARY.format(request=state["request"], plan=report.get("plan_counts"), resources=resources,
                                        findings=report["findings"] or "none", notes=state.get("notes") or "none")
        summary = self.llm.complete(prompts.SYSTEM, [{"role": "user", "content": prompt}], max_tokens=1200).strip()
        summary = re.sub(r"^NOTES:\s*", "", summary)
        (Path(state["workspace"]) / "PR_DESCRIPTION.md").write_text(encoding="utf-8", data=_pr_body(state, summary, resources))
        return {"status": status, "summary": summary}

    def give_up(self, state: AgentState) -> AgentState:
        report = state["report"]
        summary = "The agent could not produce a configuration that passes the checks.\n\nStill blocking:\n" + \
            "\n".join(f"- {b}" for b in report["blocking"])
        return {"status": "failed", "summary": summary}

    def _resources(self, state: AgentState) -> str:
        try:
            return self.tools.explain_plan(state["workspace"])
        except Exception:
            return "(no plan available)"


def _check_details(report: dict[str, Any], failed_only: bool) -> list[str]:
    out = []
    for c in report["checks"]:
        if c["name"] in {"tflint", "checkov"}:
            continue
        if failed_only and c["status"] != "failed":
            continue
        out.append(f"{c['name']}: {c['summary']}")
        out.extend(f"  {d}" for d in c["details"][:10])
    return out


def _workspace_warnings(report: dict[str, Any]) -> list[str]:
    """Analyser findings on the generated files only (module internals are owned by the platform team)."""
    out = []
    for c in report["checks"]:
        if c["name"] in {"tflint", "checkov"} and c["status"] in {"failed", "warning"}:
            out.extend(d for d in c["details"] if "modules/" not in d)
    return out


def _pr_body(state: AgentState, summary: str, resources: str) -> str:
    report = state["report"]
    checks = "\n".join(f"| {c['name']} | {c['status']} | {c['summary']} |" for c in report["checks"])
    approval = "\n".join(f"- {a}" for a in report["needs_approval"]) or "- none"
    return f"""{summary}

## Request

> {state['request']}

## Plan

```
{resources}
```

## Checks

| Check | Status | Result |
|---|---|---|
{checks}

## Needs explicit approval

{approval}

## Agent

- Fix attempts: {state.get('attempts', 0)}
- Notes: {state.get('notes') or 'none'}

_Generated by TerraPilot. Nothing has been applied. Apply only after review, with `terrapilot apply`._
"""


def to_json(state: AgentState) -> str:
    keep = {k: state.get(k) for k in ("status", "workspace", "modules", "attempts", "history", "notes", "summary")}
    return json.dumps(keep, indent=2, ensure_ascii=False)


def explain(llm: LLM, tools: Toolbox, workspace: str, question: str) -> str:
    """Explain or review an existing configuration: runs the checks, then answers in plain words."""
    report = tools.run_checks(workspace)
    files = tools.read_files(workspace)
    try:
        resources = tools.explain_plan(workspace)
    except Exception:
        resources = "(no plan: the configuration does not validate)"
    checks = "\n".join(f"- {c['name']}: {c['status']} ({c['summary']})" for c in report["checks"])
    checks += "\n" + "\n".join(f"- {f}" for f in report["blocking"] + report["needs_approval"])
    prompt = prompts.EXPLAIN.format(question=question, resources=resources, checks=checks, rules=tools.platform_rules(),
                                    files="\n\n".join(f"FILE: {n}\n```hcl\n{c}```" for n, c in files.items()))
    return llm.complete("You explain infrastructure code clearly and point out risks.",
                        [{"role": "user", "content": prompt}], max_tokens=1500)
