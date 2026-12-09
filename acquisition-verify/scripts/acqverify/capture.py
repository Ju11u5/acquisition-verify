from __future__ import annotations

import csv
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from .schema import (Case, DEVICES, InputError, conversion_to_mv, expect_keys, fail, fingerprint,
                     read_json, string)


@dataclass(frozen=True)
class Reading:
    sample: int
    frame: int
    t_us: int
    channel: str
    code: int
    value_mv: float


def decimal_integer(text, name: str) -> int:
    try:
        if text is None or not text.strip():
            raise ValueError("empty field")
        return int(text, 10)
    except ValueError as exc:
        raise InputError(f"{name} must be a decimal integer") from exc


def read_capture(path: Path, case: Case) -> list[Reading]:
    if path.stat().st_size > 50_000_000:
        fail("Capture exceeds 50 MB")
    rows = []
    device = DEVICES[case.device]
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        supported = {"sample", "frame", "t_us", "channel", "code"}
        names = reader.fieldnames or []
        if len(names) != len(set(names)) or set(names) not in (supported, supported | {"calibrated_mv"}):
            fail("Capture columns: sample,frame,t_us,channel,code[,calibrated_mv]")
        for row in reader:
            context = f"{path.name}:{reader.line_num}"
            try:
                if None in row:
                    fail("Unexpected extra CSV field")
                sample, frame, t_us = (decimal_integer(row[k], k) for k in ("sample", "frame", "t_us"))
                if min(sample, frame, t_us) < 0 or any(v > 2**63-1 for v in (sample, frame, t_us)):
                    fail("Sample, frame and timestamp must be nonnegative 64-bit integers")
                if rows and (sample <= rows[-1].sample or frame < rows[-1].frame or t_us < rows[-1].t_us):
                    fail("Sample counter must strictly increase; frame and timestamp cannot go backwards")
                channel = row["channel"]
                if channel not in case.channels:
                    fail(f"Unknown channel {channel!r}")
                code = decimal_integer(row["code"], "code")
                if not device.code_min <= code <= device.code_max:
                    fail(f"ADC code {code} outside {device.code_min}..{device.code_max}")
                mv = None
                if row.get("calibrated_mv") not in ("", None):
                    mv = float(row["calibrated_mv"])
                    if not math.isfinite(mv) or not -20000 <= mv <= 20000:
                        fail("Invalid calibrated value")
                value = conversion_to_mv(case, code, mv)
                rows.append(Reading(sample, frame, t_us, channel, code, value))
            except (TypeError, ValueError) as exc:
                raise InputError(f"{context}: {exc}") from exc
    if len(rows) < 2:
        fail("Capture needs at least two samples")
    return rows


def metadata_for(path: Path | None, capture: Path, case: Case) -> dict:
    result = {"origin": case.origin, "capture_sha256": fingerprint(capture),
              "stimulus": case.stimulus}
    if path is None:
        if case.origin == "bench":
            fail("Bench capture needs --metadata with board, firmware, capture hash, and reference evidence")
        return result
    supplied = expect_keys(read_json(path), ("origin", "capture_sha256", "stimulus", "capture_id"),
                           ("board", "firmware_sha256", "reference_note"), "capture metadata")
    for key, actual in result.items():
        if supplied[key] != actual:
            fail(f"Capture metadata mismatch: {key}")
    string(supplied["capture_id"], "capture_id")
    if case.origin == "bench":
        for field in ("board", "firmware_sha256", "reference_note"):
            string(supplied.get(field), field)
        firmware_hash = supplied["firmware_sha256"]
        if len(firmware_hash) != 64 or any(c not in "0123456789abcdef" for c in firmware_hash):
            fail("Expected lowercase SHA-256 firmware digest")
        if any(channel.ref_uncertainty_mv <= 0 for channel in case.channels.values()):
            fail("Bench reference uncertainties must be positive")
    return supplied


def percentile(values: list[float], percentile_value: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * percentile_value) - 1)]


def round_metric(value: float) -> float:
    return round(value, 6)


def timing_evidence(case: Case, rows: list[Reading]) -> dict:
    frames: dict[int, list[str]] = {}
    missing_samples = 0
    jumps = []
    for i, row in enumerate(rows):
        frames.setdefault(row.frame, []).append(row.channel)
        if i:
            lost = row.sample - rows[i-1].sample - 1
            if lost and len(jumps) < 10:
                jumps.append({"after_sample": rows[i-1].sample, "count": lost})
            missing_samples += lost
    holes = rows[-1].frame - rows[0].frame + 1 - len(frames)
    incomplete = 0
    out_of_order = 0
    examples = []
    for frame_id, order in frames.items():
        if tuple(order) == case.order:
            continue
        wrong_membership = Counter(order) != Counter(case.order)
        incomplete += int(wrong_membership)
        out_of_order += int(not wrong_membership)
        if len(examples) < 10:
            examples.append({"frame": frame_id, "actual": order, "expected": list(case.order)})
    return {"observed_frames": len(frames), "missing_frames": holes, "incomplete_frames": incomplete,
            "order_fault_frames": out_of_order, "missing_samples_by_counter": missing_samples,
            "counter_gap_examples": jumps, "frame_fault_examples": examples}


def measurement_evidence(case: Case, rows: list[Reading]) -> tuple[dict, list[dict]]:
    by_channel = defaultdict(list)
    by_edge = defaultdict(list)
    previous = None
    for sample in rows:
        by_channel[sample.channel].append(sample)
        if previous and sample.sample == previous.sample + 1 and sample.frame - previous.frame <= 1:
            by_edge[(previous.channel, sample.channel)].append(sample)
        previous = sample
    metrics = {}
    findings = []
    for label, profile in case.channels.items():
        data = by_channel[label]
        if len(data) < 4 or data[-1].t_us == data[0].t_us:
            metrics[label] = {"samples": len(data), "status": "unknown"}
            findings.append({"code": "INSUFFICIENT_CAPTURE", "severity": "unknown", "channel": label})
            continue
        values = [x.value_mv for x in data]
        errors = [x - profile.ref_mv for x in values]
        absolute = [abs(e) for e in errors]
        measured = statistics.median(values)
        actual_rate = (len(data)-1) * 1e6 / (data[-1].t_us - data[0].t_us)
        dt = [b.t_us-a.t_us for a, b in zip(data, data[1:])]
        jitter = percentile([abs(d-case.period_us) for d in dt], 0.95)
        max_abs = max(absolute)
        met_error = ("pass" if max_abs + profile.ref_uncertainty_mv <= case.max_error_mv
                     else ("fail" if max_abs - profile.ref_uncertainty_mv > case.max_error_mv else "unknown"))
        met_rate = "pass" if actual_rate >= case.min_rate_hz else "fail"
        metrics[label] = {"samples": len(data), "reference_mv": profile.ref_mv,
                          "reference_uncertainty_mv": profile.ref_uncertainty_mv,
                          "median_mv": round_metric(measured),
                          "median_bias_mv": round_metric(statistics.median(errors)),
                          "max_abs_error_mv": round_metric(max_abs),
                          "p95_abs_error_mv": round_metric(percentile(absolute, 0.95)),
                          "rate_hz": round_metric(actual_rate), "p95_period_error_us": round_metric(jitter),
                          "error_status": met_error, "rate_status": met_rate}
        if met_rate == "fail":
            findings.append({"code": "CHANNEL_RATE_LOW", "severity": "fail", "channel": label})
        if met_error != "pass":
            findings.append({"code": "ERROR_LIMIT_EXCEEDED" if met_error == "fail" else "REFERENCE_MARGIN_OVERLAP",
                             "severity": met_error, "channel": label})
        competitors = [q for q in case.channels.values() if q.label != label]
        close = [q.label for q in competitors
                 if abs(q.ref_mv-profile.ref_mv) > 2*case.max_error_mv + q.ref_uncertainty_mv + profile.ref_uncertainty_mv
                 and abs(measured-q.ref_mv)+q.ref_uncertainty_mv <= case.max_error_mv]
        if met_error == "fail" and len(close) == 1:
            findings.append({"code": "CHECK_CHANNEL_MAPPING", "severity": "hint", "channel": label,
                             "matches_reference_of": close[0]})
        dev = DEVICES[case.device]
        clips = sum(d.code in (dev.code_min, dev.code_max) for d in data)
        if clips / len(data) >= 0.1 and met_error == "fail":
            findings.append({"code": "CHECK_RANGE_OR_SATURATION", "severity": "hint", "channel": label,
                             "saturated_samples": clips})
    edges = []
    for (prev, label), samples in sorted(by_edge.items()):
        if len(samples) < 4:
            continue
        median = statistics.median(s.value_mv for s in samples)
        edges.append({"previous": prev, "channel": label, "samples": len(samples),
                      "median_error_mv": round_metric(median - case.channels[label].ref_mv)})
    return {"channels": metrics, "observed_transitions": edges}, findings


def analyze(case: Case, rows: list[Reading], topology: dict, metadata: dict) -> dict:
    timing = timing_evidence(case, rows)
    measured, findings = measurement_evidence(case, rows)
    if topology["status"] != "pass":
        findings.append({"code": "SCHEMATIC_PIN_MISMATCH", "severity": "fail"})
    lost = timing["missing_frames"] + timing["incomplete_frames"]
    if lost > case.max_missing_frames:
        findings.append({"code": "FRAME_LOSS", "severity": "fail", "count": lost})
    if timing["missing_samples_by_counter"]:
        findings.append({"code": "SAMPLE_COUNTER_GAP",
                         "severity": "fail" if not case.max_missing_frames else "hint",
                         "count": timing["missing_samples_by_counter"]})
    if timing["order_fault_frames"]:
        findings.append({"code": "SCAN_ORDER_MISMATCH", "severity": "fail"})
    flags = {f["severity"] for f in findings}
    verdict = "fail" if "fail" in flags else ("unknown" if "unknown" in flags else "pass")
    return {"case": case.name, "device": case.device, "mode": case.mode, "origin": case.origin,
            "verdict": verdict, "design": topology, "capture": metadata, "timing": timing,
            "measurements": measured, "findings": findings,
            "limits": {"max_error_mv": case.max_error_mv, "min_rate_hz": case.min_rate_hz,
                       "max_missing_frames": case.max_missing_frames}}


def require_comparable(before: Case, after: Case):
    keys = ("stimulus", "max_error_mv", "min_rate_hz", "max_missing_frames", "origin")
    for key in keys:
        if getattr(before, key) != getattr(after, key):
            fail(f"Baseline and candidate differ in {key}; use the same test conditions and thresholds")
    if before.channels.keys() != after.channels.keys():
        fail("Baseline and candidate do not have the same logical channels")
    for label, c in before.channels.items():
        other = after.channels[label]
        if (c.ref_mv, c.ref_uncertainty_mv, c.net, c.component, c.terminal) != (
            other.ref_mv, other.ref_uncertainty_mv, other.net, other.component, other.terminal
        ):
            fail(f"Baseline and candidate differ in reference or schematic endpoint for {label}")


def compare_reports(before: dict, after: dict) -> dict:
    rows = []
    for label, a in before["measurements"]["channels"].items():
        b = after["measurements"]["channels"][label]
        if "rate_hz" not in a or "rate_hz" not in b:
            continue
        rows.append({"channel": label, "baseline_error_mv": a["max_abs_error_mv"],
                     "candidate_error_mv": b["max_abs_error_mv"],
                     "error_change_mv": round_metric(b["max_abs_error_mv"]-a["max_abs_error_mv"]),
                     "baseline_rate_hz": a["rate_hz"], "candidate_rate_hz": b["rate_hz"]})
    return {"baseline": before, "candidate": after, "comparison": rows,
            "origin": before["origin"], "verdict": after["verdict"]}
