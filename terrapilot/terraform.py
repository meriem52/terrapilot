"""Thin wrappers around the Terraform CLI and the static analysers.

Every function returns a ``CheckResult`` instead of raising, so the agent can feed errors back
to the model. A missing binary gives ``status="skipped"``, never a crash.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SANDBOX_OVERRIDE = "terrapilot_sandbox_override.tf"

# Lets `terraform plan` run without cloud credentials: nothing is created, the provider never
# calls AWS for the resources the platform modules use.
_SANDBOX_PROVIDER = """provider "aws" {
  access_key                  = "sandbox"
  secret_key                  = "sandbox"
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
}
"""


@dataclass
class CheckResult:
    name: str
    status: str  # "passed" | "failed" | "warning" | "skipped"
    summary: str = ""
    details: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status != "failed"

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": self.status, "summary": self.summary, "details": self.details}


# One shared provider cache: without it every workspace downloads the AWS provider (hundreds of MB).
PLUGIN_CACHE = Path(os.getenv("TF_PLUGIN_CACHE_DIR", Path.home() / ".terraform.d" / "plugin-cache"))


def _run(cmd: list[str], cwd: Path, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    PLUGIN_CACHE.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "CHECKPOINT_DISABLE": "1",
           "TF_PLUGIN_CACHE_DIR": str(PLUGIN_CACHE), "TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE": "1"}
    # Full path: on Windows some tools are .cmd/.exe wrappers that need it.
    cmd = [shutil.which(cmd[0]) or cmd[0], *cmd[1:]]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)


def available(binary: str) -> bool:
    return shutil.which(binary) is not None


def fmt(workdir: Path) -> CheckResult:
    if not available("terraform"):
        return CheckResult("fmt", "skipped", "terraform not installed")
    proc = _run(["terraform", "fmt", "-recursive"], workdir)
    if proc.returncode != 0:
        return CheckResult("fmt", "failed", "terraform fmt could not parse the files", [proc.stderr.strip()])
    changed = [line for line in proc.stdout.splitlines() if line.strip()]
    return CheckResult("fmt", "passed", f"{len(changed)} file(s) reformatted", changed)


def init(workdir: Path) -> CheckResult:
    if not available("terraform"):
        return CheckResult("init", "skipped", "terraform not installed")
    proc = _run(["terraform", "init", "-backend=false", "-input=false", "-no-color"], workdir, timeout=600)
    if proc.returncode != 0:
        return CheckResult("init", "failed", "terraform init failed", _tail(proc.stderr))
    return CheckResult("init", "passed", "providers and modules installed")


def validate(workdir: Path) -> CheckResult:
    if not available("terraform"):
        return CheckResult("validate", "skipped", "terraform not installed")
    proc = _run(["terraform", "validate", "-json", "-no-color"], workdir)
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return CheckResult("validate", "failed", "terraform validate crashed", _tail(proc.stderr))
    diags = [_format_diag(d) for d in report.get("diagnostics", []) if d.get("severity") == "error"]
    if not report.get("valid", False):
        return CheckResult("validate", "failed", f"{len(diags)} error(s)", diags)
    return CheckResult("validate", "passed", "configuration is valid")


def plan(workdir: Path, sandbox: bool = True) -> CheckResult:
    if not available("terraform"):
        return CheckResult("plan", "skipped", "terraform not installed")
    override = workdir / SANDBOX_OVERRIDE
    if sandbox:
        override.write_text(encoding="utf-8", data=_SANDBOX_PROVIDER)
    try:
        proc = _run(["terraform", "plan", "-input=false", "-no-color", "-out=tfplan", "-lock=false"], workdir, timeout=600)
        if proc.returncode != 0:
            return CheckResult("plan", "failed", "terraform plan failed", _tail(proc.stderr or proc.stdout))
        show = _run(["terraform", "show", "-json", "tfplan"], workdir)
        plan_json = json.loads(show.stdout)
    finally:
        if sandbox and override.exists():
            override.unlink()
    (workdir / "plan.json").write_text(encoding="utf-8", data=json.dumps(plan_json, indent=2))
    counts = summarize_actions(plan_json)
    summary = ", ".join(f"{n} to {a}" for a, n in counts.items() if n) or "no changes"
    return CheckResult("plan", "passed", summary, data={"plan": plan_json, "counts": counts})


def tflint(workdir: Path) -> CheckResult:
    if not available("tflint"):
        return CheckResult("tflint", "skipped", "tflint not installed")
    proc = _run(["tflint", "--format=json", "--recursive"], workdir)
    try:
        issues = json.loads(proc.stdout).get("issues", [])
    except json.JSONDecodeError:
        return CheckResult("tflint", "failed", "tflint crashed", _tail(proc.stderr))
    details = [f"{i['rule']['name']}: {i['message']} ({i['range']['filename']}:{i['range']['start']['line']})" for i in issues]
    errors = [i for i in issues if i["rule"]["severity"] == "error"]
    return CheckResult("tflint", "failed" if errors else ("warning" if issues else "passed"), f"{len(issues)} issue(s)", details)


def checkov(workdir: Path, skip_checks: list[str] | None = None) -> CheckResult:
    if os.getenv("TERRAPILOT_SKIP_CHECKOV") == "1":
        return CheckResult("checkov", "skipped", "disabled by TERRAPILOT_SKIP_CHECKOV")
    if not available("checkov"):
        return CheckResult("checkov", "skipped", "checkov not installed")
    cmd = ["checkov", "-d", str(workdir), "--framework", "terraform", "-o", "json", "--quiet", "--compact",
           "--download-external-modules", "false", "--skip-download"]
    if skip_checks:
        cmd += ["--skip-check", ",".join(skip_checks)]
    proc = _run(cmd, workdir, timeout=600)
    try:
        report = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return CheckResult("checkov", "failed", "checkov crashed", _tail(proc.stderr))
    reports = report if isinstance(report, list) else [report]
    failed = []
    for r in reports:
        for f in r.get("results", {}).get("failed_checks", []):
            failed.append(f"{f['check_id']} {f['check_name']} on {f['resource']} ({f['file_path']})")
    # Advisory: platform policies (policy.py) are the blocking gate; checkov adds a second opinion.
    return CheckResult("checkov", "warning" if failed else "passed", f"{len(failed)} failed check(s)", failed)


def summarize_actions(plan_json: dict[str, Any]) -> dict[str, int]:
    counts = {"create": 0, "update": 0, "replace": 0, "delete": 0}
    for rc in plan_json.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        if actions == ["create"]:
            counts["create"] += 1
        elif actions == ["update"]:
            counts["update"] += 1
        elif "delete" in actions and "create" in actions:
            counts["replace"] += 1
        elif actions == ["delete"]:
            counts["delete"] += 1
    return counts


def _format_diag(d: dict[str, Any]) -> str:
    rng = d.get("range") or {}
    where = f" ({rng.get('filename')}:{rng.get('start', {}).get('line')})" if rng else ""
    detail = f": {d['detail']}" if d.get("detail") else ""
    return f"{d.get('summary', 'error')}{detail}{where}"


def _tail(text: str, lines: int = 25) -> list[str]:
    return [line for line in text.strip().splitlines()[-lines:] if line.strip()]
