"""Request one structured response from the installed DSH headless profile."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("turn", choices=("plan", "review"))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--dsh", default="dsh")
    args = parser.parse_args()
    launcher = shutil.which(args.dsh)
    if launcher is None:
        parser.error("DSH launcher was not found")
    workspace = args.workspace.resolve()
    output = workspace / f"{args.turn}.json"
    if output.exists():
        parser.error("Use a fresh stage output")
    task = (workspace / f"{args.turn}-prompt.txt").read_text(encoding="utf-8")
    schema = (workspace / f"{args.turn}.schema.json").read_text(encoding="utf-8")
    text = task + "\nReturn a single valid JSON object. Do not use tools. JSON schema follows:\n" + schema
    cmd = [launcher, "headless", "--json", "-"]
    result = subprocess.run(cmd, cwd=workspace, input=text.encode(), capture_output=True, timeout=125)
    (workspace / f"{args.turn}.dsh.jsonl").write_bytes(result.stdout)
    result.check_returncode()
    events = (json.loads(line) for line in result.stdout.decode("utf-8-sig").splitlines() if line.startswith("{"))
    final = next((event.get("text") for event in reversed(list(events)) if event.get("type") == "final"), None)
    if not final:
        parser.exit(2, "DSH did not return a final response\n")
    payload = re.sub(r"\A\s*```(?:json)?\s*|\s*```\s*\Z", "", final)
    output.write_text(json.dumps(json.loads(payload)) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
