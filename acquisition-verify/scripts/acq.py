"""Acquisition Verify CLI, Python 3.10+."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from acqverify import __version__
from acqverify.capture import analyze, compare_reports, metadata_for, read_capture, require_comparable
from acqverify.eda import export_active_netlist, verify_nets
from acqverify.planner import emit_f103_header, plan
from acqverify.report import page
from acqverify.schema import InputError, fail, number, read_case, write_json

EXIT = {"pass": 0, "fail": 1, "unknown": 3}


def diagnosis(case, enet, csv_path, metadata):
    evidence = metadata_for(metadata, csv_path, case)
    return analyze(case, read_capture(csv_path, case), verify_nets(enet, case), evidence)


def save_report(directory: Path, result: dict):
    directory.mkdir(parents=True, exist_ok=True)
    result["skill_version"] = __version__
    write_json(directory/"report.json", result)
    (directory/"report.html").write_text(page(result), encoding="utf-8")
    print(json.dumps({"verdict": result["verdict"], "origin": result["origin"],
                      "report": directory/"report.json"}, default=str))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    diag = sub.add_parser("diagnose", help="Audit one capture against its circuit and limits")
    diag.add_argument("--case", type=Path, required=True)
    diag.add_argument("--enet", type=Path, required=True)
    diag.add_argument("--capture", type=Path, required=True)
    diag.add_argument("--metadata", type=Path)
    diag.add_argument("--out", type=Path, required=True)
    comp = sub.add_parser("compare", help="Compare A/B captures or two MCUs at the same test conditions")
    for prefix in ("baseline", "candidate"):
        for name in ("case", "capture"):
            comp.add_argument(f"--{prefix}-{name}", type=Path, required=True)
        comp.add_argument(f"--{prefix}-metadata", type=Path)
    comp.add_argument("--enet", type=Path, required=True)
    comp.add_argument("--out", type=Path, required=True)
    planner = sub.add_parser("plan", help="Search measured F103 transitions for a feasible schedule")
    planner.add_argument("--case", type=Path, required=True)
    planner.add_argument("--sweep", type=Path, required=True)
    planner.add_argument("--metadata", type=Path)
    planner.add_argument("--condition", action="append", required=True)
    planner.add_argument("--min-repeats", type=int, default=3)
    planner.add_argument("--overhead-us", type=float, required=True)
    planner.add_argument("--emit-header", type=Path)
    planner.add_argument("--out", type=Path, required=True)
    eda = sub.add_parser("export-enet", help="Read the specified active schematic without changing the editor")
    eda.add_argument("--session", required=True)
    eda.add_argument("--page-uuid", required=True)
    eda.add_argument("--executable")
    eda.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "export-enet":
            script = Path(__file__).with_name("export_enet.js")
            print(json.dumps(export_active_netlist(args.executable, args.session, args.page_uuid, args.out, script)))
            return 0
        sources = {value.resolve() for key, value in vars(args).items()
                   if isinstance(value, Path) and key not in ("out", "emit_header")}
        report_files = {(args.out / name).resolve() for name in ("report.json", "report.html")}
        if sources & report_files:
            fail("Output would overwrite an input file")
        if args.command == "diagnose":
            case = read_case(args.case)
            result = diagnosis(case, args.enet, args.capture, args.metadata)
        elif args.command == "compare":
            before, after = read_case(args.baseline_case), read_case(args.candidate_case)
            require_comparable(before, after)
            a = diagnosis(before, args.enet, args.baseline_capture, args.baseline_metadata)
            b = diagnosis(after, args.enet, args.candidate_capture, args.candidate_metadata)
            result = compare_reports(a, b)
        else:
            case = read_case(args.case)
            overhead = number(args.overhead_us, "overhead_us", minimum=0, maximum=case.period_us)
            result = plan(case, args.sweep, tuple(args.condition), args.min_repeats, overhead, args.metadata)
            if args.emit_header and result["verdict"] == "pass":
                if args.emit_header.resolve() in sources | report_files:
                    fail("Header path conflicts with an input or report file")
                proposed = result["plan"]
                emit_f103_header(args.emit_header, case, tuple(proposed["order"]), proposed["sample_cycles"])
        save_report(args.out, result)
        return EXIT[result["verdict"]]
    except (OSError, InputError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
