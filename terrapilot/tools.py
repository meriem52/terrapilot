"""The tools the agent (and any MCP client) may use.

Design rules:
* every call is written to the audit log, with its arguments and outcome;
* tools are read-only or confined to a workspace directory;
* nothing here can change real infrastructure except ``apply``, which demands an approval
  bound to the exact plan (see ``approval.py``) and is not exposed over MCP.
"""

from __future__ import annotations

import functools
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import policy, terraform
from .approval import Approval, ApprovalGate
from .audit import AuditLog
from .config import Settings
from .knowledge import KnowledgeBase

ALLOWED_SUFFIXES = {".tf", ".tfvars", ".md"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")


class ToolError(ValueError):
    pass


def audited(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def wrapper(self: Toolbox, *args: Any, **kwargs: Any) -> Any:
        start = time.perf_counter()
        try:
            result = fn(self, *args, **kwargs)
        except Exception as exc:
            self.audit.record("tool_call", tool=fn.__name__, args=_short(args, kwargs), outcome="error", error=str(exc),
                              ms=round((time.perf_counter() - start) * 1000))
            raise
        self.audit.record("tool_call", tool=fn.__name__, args=_short(args, kwargs), outcome="ok",
                          ms=round((time.perf_counter() - start) * 1000))
        return result

    return wrapper


class Toolbox:
    def __init__(self, settings: Settings | None = None, audit: AuditLog | None = None) -> None:
        self.settings = settings or Settings()
        self.audit = audit or AuditLog(self.settings.audit_log, actor=self.settings.actor)
        self.kb = KnowledgeBase.from_dirs(self.settings.modules_dir, self.settings.rules_dir)
        self.gate = ApprovalGate(self.audit)

    # ---- knowledge -------------------------------------------------------------------------
    @audited
    def search_modules(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        """Find the platform modules that match a need described in plain words."""
        return [{"module": h.chunk.title, "score": h.score, "summary": _first_paragraph(h.chunk.text)}
                for h in self.kb.search(query, k=k, source_prefix="module:")]

    @audited
    def read_module(self, name: str) -> str:
        """Full documentation and variable definitions of one platform module."""
        mod = self.settings.modules_dir / name
        if not _NAME.match(name.replace("_", "-")) or not mod.is_dir():
            raise ToolError(f"unknown module: {name}")
        parts = [(mod / "README.md").read_text(encoding="utf-8")]
        parts.append("## variables.tf\n```hcl\n" + (mod / "variables.tf").read_text(encoding="utf-8") + "```")
        return "\n\n".join(parts)

    @audited
    def platform_rules(self) -> str:
        """The rules every generated configuration must follow."""
        return self.kb.all_rules()

    # ---- workspace -------------------------------------------------------------------------
    @audited
    def create_workspace(self, name: str) -> str:
        """Create an empty working directory for a new configuration."""
        if not _NAME.match(name):
            raise ToolError("workspace name: lowercase letters, digits and dashes, 2 to 41 characters")
        path = self.settings.workspace_root / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def module_source(self, workspace: Path, module: str) -> str:
        # Terraform wants forward slashes in local module sources, on Windows too.
        target = self.settings.modules_dir / module
        try:
            return Path(os.path.relpath(target, workspace)).as_posix()
        except ValueError:  # Windows: workspace and modules on different drives
            return target.resolve().as_posix()

    @audited
    def write_files(self, workspace: str, files: dict[str, str]) -> list[str]:
        """Write Terraform files into a workspace. Paths outside it are refused."""
        root = self._workspace(workspace)
        written = []
        for name, content in files.items():
            target = (root / name).resolve()
            if root not in target.parents or target.suffix not in ALLOWED_SUFFIXES:
                raise ToolError(f"refused path: {name}")
            if target.name.endswith("_override.tf"):
                raise ToolError("override files are reserved for the sandbox")
            target.write_text(encoding="utf-8", data=content.rstrip() + "\n")
            written.append(target.name)
        return written

    @audited
    def read_files(self, workspace: str) -> dict[str, str]:
        root = self._workspace(workspace)
        return {p.name: p.read_text(encoding="utf-8") for p in sorted(root.glob("*.tf"))}

    # ---- checks ----------------------------------------------------------------------------
    @audited
    def run_checks(self, workspace: str, run_plan: bool | None = None) -> dict[str, Any]:
        """fmt, init, validate, plan (sandbox), tflint, checkov and platform policies."""
        root = self._workspace(workspace)
        run_plan = self.settings.run_plan if run_plan is None else run_plan
        results: list[terraform.CheckResult] = [terraform.fmt(root)]
        findings = policy.check_sources(root)
        plan_json: dict[str, Any] | None = None

        init = terraform.init(root)
        results.append(init)
        if init.ok:
            validate = terraform.validate(root)
            results.append(validate)
            if validate.status == "passed" and run_plan:
                plan = terraform.plan(root, sandbox=True)
                results.append(plan)
                plan_json = plan.data.get("plan")
        if plan_json:
            findings += policy.check_plan(plan_json)
        results.append(terraform.tflint(root))
        results.append(terraform.checkov(root))

        blocking_checks = [r for r in results if r.status == "failed" and r.name in {"fmt", "init", "validate", "plan"}]
        report = {
            "workspace": str(root),
            "checks": [r.as_dict() for r in results],
            "findings": [f.__dict__ for f in findings],
            "blocking": [r.name for r in blocking_checks] + [str(f) for f in policy.blocking(findings)],
            "needs_approval": [str(f) for f in policy.needs_approval(findings)],
            "plan_counts": next((r.data.get("counts") for r in results if r.name == "plan" and r.data), None),
        }
        report["passed"] = not report["blocking"]
        (root / "checks.json").write_text(encoding="utf-8", data=json.dumps(report, indent=2))
        return report

    @audited
    def explain_plan(self, workspace: str) -> str:
        """Human-readable list of what the saved plan would create, change or destroy."""
        root = self._workspace(workspace)
        plan_file = root / "plan.json"
        if not plan_file.exists():
            raise ToolError("no plan yet: run the checks first")
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        icons = {"create": "+", "update": "~", "delete": "-", "read": "<=", "no-op": " "}
        lines = []
        for rc in plan.get("resource_changes", []):
            actions = rc["change"]["actions"]
            mark = "-/+" if set(actions) == {"create", "delete"} else icons.get(actions[0], "?")
            lines.append(f"{mark} {rc['address']} ({rc['type']})")
        return "\n".join(lines) or "no changes"

    # ---- the only action with side effects on real infrastructure ---------------------------
    def apply(self, workspace: str, approval: Approval | None) -> str:
        root = self._workspace(workspace)
        self.gate.verify(root, approval)
        self.audit.record("apply_started", workspace=str(root), approver=approval.approver if approval else None)
        proc = terraform._run(["terraform", "apply", "-input=false", "-no-color", "tfplan"], root, timeout=3600)
        outcome = "ok" if proc.returncode == 0 else "error"
        self.audit.record("apply_finished", workspace=str(root), outcome=outcome)
        if proc.returncode != 0:
            raise ToolError(proc.stderr[-2000:])
        return proc.stdout[-2000:]

    def _workspace(self, workspace: str) -> Path:
        root = Path(workspace).resolve()
        ws_root = self.settings.workspace_root.resolve()
        if root != ws_root and ws_root not in root.parents:
            raise ToolError("workspace must live under the TerraPilot workspace root")
        if not root.is_dir():
            raise ToolError(f"no such workspace: {workspace}")
        return root


def _first_paragraph(text: str) -> str:
    paras = [p.strip() for p in text.split("\n\n") if p.strip() and not p.startswith("#")]
    return paras[0] if paras else ""


def _short(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    def cut(v: Any) -> Any:
        if isinstance(v, str) and len(v) > 200:
            return v[:200] + "..."
        if isinstance(v, dict):
            return {k: cut(x) for k, x in v.items()}
        return v

    return {"args": [cut(a) for a in args], **{k: cut(v) for k, v in kwargs.items()}}
