"""Capture the bundled bench firmware's complete CSV window via a chosen port."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import time
from pathlib import Path

import serial

HEADER = ["sample", "frame", "t_us", "channel", "code"]
count = 120 * 3


def capture(port: str, baud: int, wait_seconds: float) -> str:
    print("Waiting for the firmware CSV. Reset the selected test board to begin.", file=sys.stderr)
    with serial.Serial(port, baud, timeout=0.45) as conn:
        return read_csv(conn, wait_seconds, count)


def read_csv(conn: serial.Serial, wait_seconds: float, expected_samples: int) -> str:
    lines = []
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        line = conn.readline(512).decode("ascii", errors="replace").strip()
        if line.startswith("# acquisition_error"):
            raise ValueError(line)
        if line.split(",") in (HEADER, HEADER + ["calibrated_mv"]):
            lines = [line]
        elif lines and line == "# done":
            rows = list(csv.reader(io.StringIO("\n".join(lines))))
            if len(rows) != expected_samples + 1 or any(len(row) != len(rows[0]) for row in rows[1:]):
                raise ValueError(f"Expected {expected_samples} complete samples; received {len(rows)-1}")
            return "\n".join(lines) + "\n"
        elif lines and line:
            if not line[0].isdigit():
                raise ValueError(f"Unexpected line during capture: {line[:200]}")
            lines.append(line)
            if len(lines) > expected_samples + 1:
                raise ValueError("Too many data rows without # done marker")
    raise TimeoutError("No complete capture received")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",required=True)
    parser.add_argument("--baud",type=int,default=115200)
    parser.add_argument("--wait",type=float,default=20)
    parser.add_argument("--firmware",type=Path,required=True)
    parser.add_argument("--board",required=True)
    parser.add_argument("--stimulus",required=True)
    parser.add_argument("--reference-note",required=True)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    meta=args.out.with_suffix(".metadata.json")
    if args.out.exists() or meta.exists():
        parser.error("Capture or metadata already exists")
    if not 1 <= args.wait <= 90:
        parser.error("--wait must be 1 to 90 seconds")
    firmware_hash=hashlib.sha256(args.firmware.read_bytes()).hexdigest()
    content=capture(args.port,args.baud,args.wait).encode("ascii")
    with args.out.open("xb") as stream:
        stream.write(content)
    evidence={"origin":"bench","capture_sha256":hashlib.sha256(content).hexdigest(),
              "stimulus":args.stimulus,"capture_id":args.out.stem,"board":args.board,
              "firmware_sha256":firmware_hash,"reference_note":args.reference_note}
    with meta.open("x",encoding="utf-8",newline="\n") as stream:
        stream.write(json.dumps(evidence,ensure_ascii=False,indent=2)+"\n")
    print(meta)


if __name__=="__main__":
    try:
        main()
    except (OSError, ValueError, serial.SerialException) as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(2)
