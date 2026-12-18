from pathlib import Path

from terrapilot.agent import TerraPilotAgent, parse_files
from terrapilot.llm import ScriptedLLM

ANSWER = """NOTES:
- cost_center not given: declared as a variable

FILE: main.tf
```hcl
module "assets" {}
```
FILE: variables.tf
```hcl
variable "cost_center" {}
```
"""


def fake_report(passed: bool) -> dict:
    return {
        "checks": [{"name": "validate", "status": "passed" if passed else "failed",
                    "summary": "ok" if passed else "1 error(s)", "details": [] if passed else ["Unsupported argument"]}],
        "findings": [], "blocking": [] if passed else ["validate"], "needs_approval": [], "passed": passed,
        "plan_counts": {"create": 4},
    }


def test_parse_files_reads_notes_and_files():
    files, notes = parse_files(ANSWER)
    assert set(files) == {"main.tf", "variables.tf"}
    assert notes.startswith("- cost_center")


def test_agent_fixes_until_checks_pass(tools, monkeypatch):
    reports = iter([fake_report(False), fake_report(True)])
    monkeypatch.setattr(tools, "run_checks", lambda ws: next(reports))
    llm = ScriptedLLM([ANSWER, ANSWER, "Creates a private bucket."])
    state = TerraPilotAgent(llm, tools, max_fix_attempts=3).run("a private bucket", "bucket-dev")

    assert state["status"] == "ready_for_review"
    assert state["attempts"] == 1
    assert [h["passed"] for h in state["history"]] == [False, True]
    assert "Unsupported argument" in llm.prompts[1][-1]["content"]  # the error went back to the model
    assert (Path(state["workspace"]) / "PR_DESCRIPTION.md").read_text(encoding="utf-8").startswith("Creates a private bucket.")
    assert (Path(state["workspace"]) / "variables.tf").exists()


def test_agent_gives_up_after_max_attempts(tools, monkeypatch):
    monkeypatch.setattr(tools, "run_checks", lambda ws: fake_report(False))
    llm = ScriptedLLM([ANSWER] * 3)
    state = TerraPilotAgent(llm, tools, max_fix_attempts=2).run("a private bucket", "bucket-fail")
    assert state["status"] == "failed"
    assert state["attempts"] == 2
    assert llm.usage.calls == 3


def test_destructive_plan_needs_approval(tools, monkeypatch):
    report = fake_report(True) | {"needs_approval": ["[approval] destructive-change module.b: resource would be deleted"]}
    monkeypatch.setattr(tools, "run_checks", lambda ws: report)
    state = TerraPilotAgent(ScriptedLLM([ANSWER, "summary"]), tools).run("remove the bucket", "bucket-rm")
    assert state["status"] == "needs_approval"


def test_agent_gives_module_sources_relative_to_workspace(tools, monkeypatch):
    monkeypatch.setattr(tools, "run_checks", lambda ws: fake_report(True))
    llm = ScriptedLLM([ANSWER, "summary"])
    TerraPilotAgent(llm, tools).run("a private encrypted bucket", "src-check")
    first_prompt = llm.prompts[0][0]["content"]
    assert 'source = "' in first_prompt and "/modules/storage_bucket" in first_prompt
