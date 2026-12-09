from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .schema import Case, InputError, fail, fingerprint, read_json


def read_enet(path: Path) -> dict[tuple[str, str], str]:
    doc = read_json(path)
    if not isinstance(doc, dict) or doc.get("version") != "2.0.0":
        fail("Only the JLCEDA .enet 2.0.0 netlist format is supported")
    components = doc.get("components")
    if not isinstance(components, dict):
        fail("JLCEDA netlist missing component dictionary")
    terminals = {}
    for comp in components.values():
        if not isinstance(comp, dict):
            fail("Invalid netlist component")
        props, pins = comp.get("props"), comp.get("pinInfoMap")
        if not isinstance(props, dict) or not isinstance(pins, dict):
            continue
        ref = props.get("Designator")
        if not isinstance(ref, str) or not ref:
            continue
        for key, pin in pins.items():
            if not isinstance(pin, dict):
                fail(f"Invalid netlist pin: {ref}.{key}")
            term = pin.get("number", key)
            net = pin.get("net") or ""
            if not isinstance(term, str) or not isinstance(net, str):
                fail(f"Invalid pin number or net: {ref}.{key}")
            target = (ref, term)
            if target in terminals:
                fail(f"Ambiguous duplicate designator and pin: {ref}.{term}")
            terminals[target] = net
    if not terminals:
        fail("No numbered terminals with designators in JLCEDA netlist")
    return terminals


def verify_nets(path: Path, case: Case) -> dict:
    terminals = read_enet(path)
    targets = [(c.component, c.terminal, c.net) for c in case.channels.values()] + list(case.fixture)
    rows = []
    for ref, pin, net in targets:
        actual = terminals.get((ref, pin))
        rows.append({"component": ref, "terminal": pin, "expected": net, "actual": actual,
                     "status": "pass" if actual == net else ("missing" if actual is None else "mismatch")})
    return {"status": "pass" if all(row["status"] == "pass" for row in rows) else "fail",
            "sha256": fingerprint(path), "checks": rows}


def export_active_netlist(executable: str | None, session: str, page_uuid: str, output: Path, script: Path):
    exe = executable or shutil.which("lceda-pro") or shutil.which("easyeda-pro")
    if not exe:
        fail("Install EasyEDA Pro/JLCEDA Pro CLI or pass --executable")
    args = json.dumps({"page_uuid": page_uuid})
    cmd = [exe, "invoke", "--session", session, "--args", args, "--code-file",
           str(script.resolve()), "--timeout", "20000"]
    try:
        run = subprocess.run(cmd, capture_output=True, timeout=27, check=False)
        envelope = json.loads(run.stdout.decode("utf-8-sig"))
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise InputError(f"EDA CLI did not return a readable envelope: {exc}") from exc
    if run.returncode or not envelope.get("ok"):
        fail(f"EDA CLI refused export: {envelope.get('error', {}).get('message', 'unknown error')}")
    val = envelope.get("value")
    if not isinstance(val, dict) or val.get("page_uuid") != page_uuid:
        fail("CLI returned an unexpected schematic page")
    net = val.get("netlist")
    parsed = json.loads(net) if isinstance(net, str) else None
    if not isinstance(parsed, dict) or parsed.get("version") != "2.0.0" or not parsed.get("components"):
        fail("EDA returned an empty or unsupported netlist")
    with output.open("x", encoding="utf-8", newline="\n") as f:
        f.write(net)
    return {"status": "exported", "page_uuid": page_uuid, "filename": output.name,
            "sha256": fingerprint(output)}
