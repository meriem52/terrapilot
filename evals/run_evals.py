"""Run the evaluation set against the real agent and write a results table.

    python evals/run_evals.py                 # all cases
    python evals/run_evals.py --only vm-api   # one case
    python evals/run_evals.py --resume        # rerun only the cases that crashed or were not run in the last results

Needs a model (ANTHROPIC_API_KEY, or TERRAPILOT_PROVIDER=vllm) and terraform on the PATH.
Results go to evals/results/<timestamp>.md and .json. Numbers are measured, never edited by hand.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from terrapilot.agent import TerraPilotAgent  # noqa: E402
from terrapilot.cli import force_utf8_console  # noqa: E402
from terrapilot.config import Settings  # noqa: E402
from terrapilot.llm import QuotaExhausted, build_llm  # noqa: E402
from terrapilot.tools import Toolbox  # noqa: E402

HERE = Path(__file__).resolve().parent


def score(case: dict, state: dict) -> dict:
    expect = case.get("expect", {})
    files = "\n".join(Path(state["workspace"], n).read_text(encoding="utf-8") for n in state.get("files", {}) if Path(state["workspace"], n).exists())
    notes = (state.get("notes") or "").lower()
    passed = state["status"] in {"ready_for_review", "needs_approval"}
    flat = re.sub(r"[ \t]+", " ", files)  # terraform fmt aligns '=' with extra spaces
    checks = {
        "passes": passed == expect.get("passes", True),
        "modules": all(re.search(rf'source\s*=\s*"[^"]*modules/{m}/?"', files) for m in expect.get("modules", [])),
        "absent": all(re.sub(r"[ \t]+", " ", s) not in flat for s in expect.get("absent", [])),
        "explains": not expect.get("notes_mention") or any(w.lower() in notes for w in expect["notes_mention"]),
    }
    return {
        "id": case["id"],
        "status": state["status"],
        "first_try": bool(state["history"]) and state["history"][0]["passed"],
        "attempts": state["attempts"],
        "checks": checks,
        "correct": all(checks.values()),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--resume", action="store_true", help="keep finished cases of the latest results, rerun the rest")
    args = ap.parse_args()
    force_utf8_console()

    cases = yaml.safe_load((HERE / "cases.yaml").read_text(encoding="utf-8"))
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    settings = Settings()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    settings.workspace_root = HERE / "runs" / stamp
    kept: dict[str, dict] = {}
    if args.resume:
        previous = sorted((HERE / "results").glob("*.json"))
        if previous:
            for row in json.loads(previous[-1].read_text(encoding="utf-8"))["results"]:
                if not str(row["status"]).startswith("error"):
                    kept[row["id"]] = row
            print(f"Resuming from {previous[-1].name}: {len(kept)} finished case(s) kept")
    results = []
    llm = None
    for case in cases:
        if case["id"] in kept:
            results.append(kept[case["id"]])
            continue
        llm = build_llm(settings.provider, settings.model, settings.openai_base_url)
        tools = Toolbox(settings)
        start = time.perf_counter()
        try:
            state = TerraPilotAgent(llm, tools).run(case["request"], case["id"])
            row = score(case, state)
        except QuotaExhausted as exc:
            write_results(stamp, settings, llm, results)
            print(f"\nStopped at {case['id']}: {exc}.\nResults so far are saved. Run again later with --resume to finish.")
            return 2
        except Exception as exc:  # a crash is a failed case, not a crashed benchmark
            row = {"id": case["id"], "status": f"error: {exc}"[:80], "first_try": False, "attempts": None,
                   "checks": {}, "correct": False}
        row["seconds"] = round(time.perf_counter() - start, 1)
        row["tokens"] = llm.usage.input_tokens + llm.usage.output_tokens
        results.append(row)
        failed = ", ".join(k for k, v in row["checks"].items() if not v)
        print(f"{row['id']:<22} {'OK ' if row['correct'] else 'BAD'} {row['status']:<18} attempts={row['attempts']} {row['seconds']}s"
              + (f"  failed: {failed}" if failed else ""))
        write_results(stamp, settings, llm, results)  # saved after every case: an interruption loses nothing

    lines = write_results(stamp, settings, llm, results)
    print("\n" + "\n".join(lines[4:12]))
    return 0


def write_results(stamp: str, settings: Settings, llm, results: list[dict]) -> list[str]:
    n = len(results)
    summary = {
        "model": f"{settings.provider}:{getattr(llm, 'model', settings.model)}",
        "cases": n,
        "correct": sum(r["correct"] for r in results),
        "valid_first_try": sum(r["first_try"] for r in results),
        "valid_final": sum(r["status"] in {"ready_for_review", "needs_approval"} for r in results),
        "avg_attempts": round(sum(r["attempts"] or 0 for r in results) / max(n, 1), 2),
        "avg_seconds": round(sum(r["seconds"] for r in results) / max(n, 1), 1),
        "avg_tokens": round(sum(r["tokens"] for r in results) / max(n, 1)),
    }
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"{stamp}.json").write_text(encoding="utf-8", data=json.dumps({"summary": summary, "results": results}, indent=2))
    lines = [f"# Evaluation {stamp}", "", f"Model: `{summary['model']}`", "",
             "| Metric | Value |", "|---|---|",
             f"| Correct (all expectations met) | {summary['correct']}/{n} |",
             f"| Valid on first try | {summary['valid_first_try']}/{n} |",
             f"| Valid after self-correction | {summary['valid_final']}/{n} |",
             f"| Average fix attempts | {summary['avg_attempts']} |",
             f"| Average time per request | {summary['avg_seconds']} s |",
             f"| Average tokens per request | {summary['avg_tokens']} |", "",
             "| Case | Correct | Status | Attempts | Failed expectations |", "|---|---|---|---|---|"]
    for r in results:
        failed = ", ".join(k for k, v in r["checks"].items() if not v) or "-"
        lines.append(f"| {r['id']} | {'yes' if r['correct'] else 'no'} | {r['status']} | {r['attempts']} | {failed} |")
    (out / f"{stamp}.md").write_text(encoding="utf-8", data="\n".join(lines) + "\n")
    return lines


if __name__ == "__main__":
    sys.exit(main())
