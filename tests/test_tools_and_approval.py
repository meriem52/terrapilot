import json
from pathlib import Path

import pytest

from terrapilot.approval import ApprovalError
from terrapilot.tools import ToolError


def test_write_files_stays_inside_the_workspace(tools):
    ws = tools.create_workspace("demo")
    assert tools.write_files(ws, {"main.tf": "# ok"}) == ["main.tf"]
    for bad in ("../escape.tf", "/etc/passwd.tf", "script.sh", "x_override.tf"):
        with pytest.raises(ToolError):
            tools.write_files(ws, {bad: "x"})


def test_workspace_outside_root_is_refused(tools, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(ToolError):
        tools.read_files(str(outside))


def test_every_tool_call_is_audited(tools):
    tools.search_modules("bucket")
    ws = tools.create_workspace("audited")
    with pytest.raises(ToolError):
        tools.write_files(ws, {"../x.tf": ""})
    events = [(e["tool"], e["outcome"]) for e in tools.audit.entries()]
    assert events == [("search_modules", "ok"), ("create_workspace", "ok"), ("write_files", "error")]


def test_read_module_returns_doc_and_variables(tools):
    text = tools.read_module("storage_bucket")
    assert "Module `storage_bucket`" in text and 'variable "kms_key_arn"' in text
    with pytest.raises(ToolError):
        tools.read_module("../rules")


def test_approval_is_bound_to_the_exact_plan(tools):
    ws = Path(tools.create_workspace("approve"))
    (ws / "tfplan").write_bytes(b"plan v1")
    code = tools.gate.challenge(ws)
    with pytest.raises(ApprovalError):
        tools.gate.approve(ws, "alice", "wrong")
    approval = tools.gate.approve(ws, "alice", code)
    tools.gate.verify(ws, approval)
    (ws / "tfplan").write_bytes(b"plan v2")
    with pytest.raises(ApprovalError):
        tools.gate.verify(ws, approval)
    with pytest.raises(ApprovalError):
        tools.apply(str(ws), None)
    events = [e["event"] for e in tools.audit.entries()]
    assert "approval_rejected" in events and "approval_granted" in events


def test_explain_plan_lists_actions(tools):
    ws = Path(tools.create_workspace("explain"))
    (ws / "plan.json").write_text(encoding="utf-8", data=json.dumps({"resource_changes": [
        {"address": "module.b.aws_s3_bucket.this", "type": "aws_s3_bucket", "change": {"actions": ["create"]}},
        {"address": "module.vm.aws_instance.this", "type": "aws_instance", "change": {"actions": ["delete", "create"]}},
    ]}))
    assert tools.explain_plan(str(ws)).splitlines() == [
        "+ module.b.aws_s3_bucket.this (aws_s3_bucket)",
        "-/+ module.vm.aws_instance.this (aws_instance)",
    ]
