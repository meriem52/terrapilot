"""Command line interface.

    terrapilot generate "a private encrypted bucket for invoices, dev, owner team-billing" --name invoices-dev
    terrapilot explain workspaces/invoices-dev "what does this create and is it safe?"
    terrapilot check workspaces/invoices-dev
    terrapilot apply workspaces/invoices-dev          # asks a human to type the plan code
    terrapilot audit
    terrapilot mcp [--http]
    terrapilot adk "a private encrypted bucket for invoices, dev, owner team-billing"   # Google ADK agent
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .config import Settings


def _llm(settings: Settings):
    from .llm import build_llm

    return build_llm(settings.provider, settings.model, settings.openai_base_url)


def _slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:5]
    return "-".join(words)[:40] or "workspace"


def cmd_generate(args: argparse.Namespace, settings: Settings) -> int:
    from .agent import TerraPilotAgent, to_json
    from .tools import Toolbox

    tools = Toolbox(settings)
    agent = TerraPilotAgent(_llm(settings), tools)
    state = agent.run(args.request, args.name or _slug(args.request))
    if args.json:
        print(to_json(state))
    else:
        print(f"\nStatus: {state['status']}   workspace: {state['workspace']}   fix attempts: {state['attempts']}\n")
        print(state.get("summary", ""))
        if state["status"] != "failed":
            print(f"\nPull request description: {Path(state['workspace']) / 'PR_DESCRIPTION.md'}")
    if args.open_pr and state["status"] != "failed":
        from .github import open_pull_request

        url = open_pull_request(Path(state["workspace"]), Path(args.repo_dir), args.open_pr, f"terrapilot/{Path(state['workspace']).name}")
        tools.audit.record("pull_request_opened", url=url)
        print(f"Draft pull request: {url}")
    return 0 if state["status"] != "failed" else 1


def cmd_check(args: argparse.Namespace, settings: Settings) -> int:
    from .tools import Toolbox

    report = Toolbox(settings).run_checks(str(Path(args.workspace).resolve()))
    for c in report["checks"]:
        print(f"{c['status']:>8}  {c['name']:<9} {c['summary']}")
        for d in c["details"][:8]:
            print(f"          {d}")
    for f in report["blocking"] + report["needs_approval"]:
        print(f"  ! {f}")
    print("\nPASSED" if report["passed"] else "\nBLOCKED")
    return 0 if report["passed"] else 1


def cmd_explain(args: argparse.Namespace, settings: Settings) -> int:
    from .agent import explain
    from .tools import Toolbox

    print(explain(_llm(settings), Toolbox(settings), str(Path(args.workspace).resolve()), args.question))
    return 0


def cmd_apply(args: argparse.Namespace, settings: Settings) -> int:
    from .approval import ApprovalError
    from .tools import Toolbox

    tools = Toolbox(settings)
    ws = str(Path(args.workspace).resolve())
    report = tools.run_checks(ws)
    if not report["passed"]:
        print("Checks are failing; nothing will be applied.")
        return 1
    print(tools.explain_plan(ws))
    for item in report["needs_approval"]:
        print(f"  ! {item}")
    code = tools.gate.challenge(Path(ws))
    typed = input(f"\nType the plan code {code} to approve this exact plan (anything else cancels): ")
    try:
        approval = tools.gate.approve(Path(ws), settings.actor, typed)
        print(tools.apply(ws, approval))
    except ApprovalError as exc:
        print(f"Not applied: {exc}")
        return 1
    return 0


def cmd_audit(args: argparse.Namespace, settings: Settings) -> int:
    from .audit import AuditLog

    for entry in AuditLog(settings.audit_log).entries(session_only=False)[-args.last:]:
        print(json.dumps(entry, ensure_ascii=False))
    return 0


def cmd_mcp(args: argparse.Namespace, settings: Settings) -> int:
    from .mcp_server import main

    main(http=args.http)
    return 0


def cmd_adk(args: argparse.Namespace, settings: Settings) -> int:
    try:
        from .adk_agent import run
    except ImportError:
        print('The ADK agent needs Google ADK: pip install -e ".[adk]" (Python 3.11+)')
        return 1
    from .tools import Toolbox

    result = run(args.request, Toolbox(settings), workspace_name=args.name)
    print(result["answer"])
    if args.verbose:
        print("\nTool calls: " + ", ".join(result["tool_calls"]))
    return 0


def force_utf8_console() -> None:
    """Windows consoles may use a legacy code page; accents in requests and answers must not crash."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    force_utf8_console()
    parser = argparse.ArgumentParser(prog="terrapilot", description="Natural language to validated Terraform.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a configuration from a request")
    g.add_argument("request")
    g.add_argument("--name", help="workspace name (default: from the request)")
    g.add_argument("--json", action="store_true")
    g.add_argument("--open-pr", metavar="OWNER/REPO", help="open a draft pull request in this repository")
    g.add_argument("--repo-dir", default=".", help="local clone of that repository")
    g.set_defaults(fn=cmd_generate)

    c = sub.add_parser("check", help="run every check on a workspace")
    c.add_argument("workspace")
    c.set_defaults(fn=cmd_check)

    e = sub.add_parser("explain", help="explain or review a workspace in plain words")
    e.add_argument("workspace")
    e.add_argument("question", nargs="?", default="What does this configuration create, and is anything risky?")
    e.set_defaults(fn=cmd_explain)

    a = sub.add_parser("apply", help="apply a reviewed plan after explicit human approval")
    a.add_argument("workspace")
    a.set_defaults(fn=cmd_apply)

    au = sub.add_parser("audit", help="show the audit trail")
    au.add_argument("--last", type=int, default=30)
    au.set_defaults(fn=cmd_audit)

    m = sub.add_parser("mcp", help="run the MCP server")
    m.add_argument("--http", action="store_true")
    m.set_defaults(fn=cmd_mcp)

    k = sub.add_parser("adk", help="same job, with the Google ADK agent: the model chooses the tool calls")
    k.add_argument("request")
    k.add_argument("--name", help="workspace name (default: the agent chooses)")
    k.add_argument("--verbose", action="store_true", help="list the tool calls")
    k.set_defaults(fn=cmd_adk)

    args = parser.parse_args(argv)
    return args.fn(args, Settings())


if __name__ == "__main__":
    sys.exit(main())
