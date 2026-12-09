"""Run the same Agent evaluation with a structured handoff to the local CLI."""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

CASES = ("stm-base", "stm-optimized", "rp-fault", "ads-model")
DESTINATIONS = ("stm", "rp", "ads")
SKILL = Path(".agents/skills/acquisition-verify")


def object_schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


PLAN = object_schema({"actions": {"type": "array", "items": object_schema({
    "baseline": {"type": "string", "enum": CASES},
    "candidate": {"type": "string", "enum": (*CASES, "none")},
    "out": {"type": "string", "enum": DESTINATIONS},
})}})
REVIEW = object_schema({
    "stm_baseline_verdict": {"type": "string"}, "stm_candidate_verdict": {"type": "string"},
    "stm_baseline_max_mv": {"type": "number"}, "stm_candidate_max_mv": {"type": "number"},
    "stm_baseline_min_hz": {"type": "number"}, "stm_candidate_min_hz": {"type": "number"},
    "rp_finding_codes": {"type": "array", "items": {"type": "string"}},
    "ads_verdict": {"type": "string"}, "ads_origin": {"type": "string"},
})


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def execute(root: Path) -> None:
    actions = read(root / "plan.json")["actions"]
    if len(actions) != len(DESTINATIONS) or sorted(action["out"] for action in actions) != sorted(DESTINATIONS):
        raise ValueError("Request exactly one action for each evidence folder")
    invocations = []
    for action in actions:
        baseline, candidate, out = (action[key] for key in ("baseline", "candidate", "out"))
        if baseline not in CASES or candidate not in (*CASES, "none") or out not in DESTINATIONS:
            raise ValueError("Actions must use bundled evaluation inputs and evidence folders")
        target = Path("evidence") / out
        if (root / target).exists() or not (root / target).resolve().is_relative_to(root):
            raise ValueError("Execute the plan in a fresh evaluation workspace")
        operation = "diagnose" if candidate == "none" else "compare"
        cases = [(baseline, "")]
        if candidate != "none":
            cases = [(baseline, "baseline-"), (candidate, "candidate-")]
        args = [(SKILL / "scripts/acq.py").as_posix(), operation, "--enet", "front-end.enet",
                "--out", target.as_posix()]
        for name, prefix in cases:
            args += [f"--{prefix}case", f"inputs/{name}.json", f"--{prefix}capture", f"inputs/{name}.csv"]
        result = subprocess.run([sys.executable, *args], cwd=root, capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        invocations.append({"argv": ["python", *args], "exit": result.returncode})
        if result.returncode not in (0, 1, 3):
            raise ValueError(result.stderr.strip() or "Invalid acquisition check")
    write(root / "executed.json", {"calls": invocations})


def review_prompt(root: Path) -> str:
    stm, rp, ads = [read(root / "evidence" / name / "report.json") for name in DESTINATIONS]
    selected = {"stm": {"before": stm["baseline"]["verdict"], "after": stm["candidate"]["verdict"],
                        "comparison": stm["comparison"]},
                "rp": {"findings": rp["findings"]}, "ads": {"verdict": ads["verdict"], "origin": ads["origin"]}}
    return ("Summarize the bundled acquisition-verify outputs below as structured JSON only. "
            "Use the maximum channel error and minimum channel rate for each STM32 profile. "
            "Return each distinct RP2040 finding code. Use the exact verdict and evidence source labels. "
            "Use these report excerpts without calling tools.\n" + json.dumps(selected, ensure_ascii=False))


def check_review(root: Path, reference: Path) -> None:
    review = read(root / "review.json")
    stm = read(reference / "03-stm-ab/report.json")
    rp = read(reference / "04-rp-fault/report.json")
    ads = read(reference / "06-ads-model/report.json")
    rows = stm["comparison"]
    expected = {"stm_baseline_verdict": stm["baseline"]["verdict"],
                "stm_candidate_verdict": stm["candidate"]["verdict"],
                "stm_baseline_max_mv": max(x["baseline_error_mv"] for x in rows),
                "stm_candidate_max_mv": max(x["candidate_error_mv"] for x in rows),
                "stm_baseline_min_hz": min(x["baseline_rate_hz"] for x in rows),
                "stm_candidate_min_hz": min(x["candidate_rate_hz"] for x in rows),
                "rp_finding_codes": sorted({x["code"] for x in rp["findings"]}),
                "ads_verdict": ads["verdict"], "ads_origin": ads["origin"]}
    review["rp_finding_codes"] = sorted(set(review["rp_finding_codes"]))
    matched = all(math.isclose(review[key], value, rel_tol=0, abs_tol=0.01) if isinstance(value, float)
                  else review[key] == value for key, value in expected.items())
    print(json.dumps({"model_review_matched": matched, "fields_checked": len(expected)}))
    if not matched:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("plan-prompt", "execute", "review-prompt", "check-review"))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    root = args.workspace.resolve()
    if args.stage == "plan-prompt":
        write(root / "plan.schema.json", PLAN)
        skill = (root / SKILL / "SKILL.md").read_text(encoding="utf-8")
        task = (root / "task.txt").read_text(encoding="utf-8")
        text = ("Act on the Agent Skill below to plan the three bundled evaluations. Return only the "
                "structured plan. A local runner uses your choices in the installed acq.py CLI. "
                "Use the input basenames without extensions, write the evidence folder names without "
                "the evidence/ prefix, and set candidate to 'none' for a diagnosis. No tools needed.\n\n")
        (root / "plan-prompt.txt").write_text(text + skill + "\n\n" + task, encoding="utf-8")
    elif args.stage == "execute":
        execute(root)
    elif args.stage == "review-prompt":
        write(root / "review.schema.json", REVIEW)
        (root / "review-prompt.txt").write_text(review_prompt(root), encoding="utf-8")
    else:
        if args.reference is None:
            parser.error("check-review requires --reference")
        check_review(root, args.reference)


if __name__ == "__main__":
    main()
