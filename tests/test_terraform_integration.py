"""End-to-end checks with the real Terraform CLI. Skipped when terraform is not installed."""

import shutil
from pathlib import Path

import pytest
from conftest import FIXTURES

pytestmark = pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")


def load(tools, fixture: str) -> str:
    ws = tools.create_workspace(fixture)
    modules = tools.module_source(Path(ws), "x").rsplit("/", 1)[0]
    text = (FIXTURES / fixture / "main.tf").read_text(encoding="utf-8").replace("{MODULES}", modules)
    tools.write_files(ws, {"main.tf": text})
    return ws


def test_compliant_configuration_passes(tools):
    report = tools.run_checks(load(tools, "good"))
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["validate"]["status"] == "passed"
    assert by_name["plan"]["status"] == "passed", by_name["plan"]["details"]
    assert report["passed"], report["blocking"]
    assert report["plan_counts"]["create"] >= 10


def test_non_compliant_configuration_is_blocked(tools):
    report = tools.run_checks(load(tools, "bad"))
    blocking = " ".join(report["blocking"])
    assert not report["passed"]
    assert "region us-east-1 is not allowed" in blocking
    assert "ports [22] open to 0.0.0.0/0" in blocking
    assert "missing tags: cost_center" in blocking
