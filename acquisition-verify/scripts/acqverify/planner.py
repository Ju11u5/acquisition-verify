"""Finite search over measured STM32F103 transition settings."""
from __future__ import annotations

import csv
import itertools
import statistics
from collections import defaultdict
from pathlib import Path

from .capture import metadata_for
from .schema import Case, F103_CYCLES, InputError, fail, number


def read_sweep(path: Path, case: Case) -> dict:
    columns = {"previous", "channel", "cycles", "condition", "sample_mv", "reference_mv", "uncertainty_mv"}
    grouped = defaultdict(list)
    if path.stat().st_size > 10_000_000:
        fail("Transition table exceeds 10 MB")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if len(reader.fieldnames or []) != len(columns) or set(reader.fieldnames or []) != columns:
            fail("Sweep columns: " + ",".join(sorted(columns)))
        for row in reader:
            try:
                prev, ch = row["previous"], row["channel"]
                if prev not in case.channels or ch not in case.channels or prev == ch:
                    fail("Invalid transition pair")
                time = float(row["cycles"])
                if time not in F103_CYCLES:
                    fail("Unsupported F103 sampling time")
                condition = row["condition"]
                if not condition or len(condition) > 60:
                    fail("Expected a condition label (for example nominal, reversed-inputs)")
                sample = number(float(row["sample_mv"]), "sample_mv", minimum=-20000, maximum=20000)
                ref = number(float(row["reference_mv"]), "reference_mv", minimum=0, maximum=case.full_scale_mv)
                unc = number(float(row["uncertainty_mv"]), "uncertainty_mv", minimum=0, maximum=case.full_scale_mv)
                if case.origin == "bench" and unc <= 0:
                    fail("Bench sweep requires positive uncertainty")
                grouped[(prev, ch, time, condition)].append(sample-ref+0.0)
                grouped[(prev, ch, time, condition, "bound")].append(abs(sample-ref)+unc)
            except (TypeError, ValueError) as exc:
                raise InputError(f"{path.name}:{reader.line_num}: {exc}") from exc
    if not grouped:
        fail("No transition measurements")
    return grouped


def plan(case: Case, sweep: Path, conditions: tuple[str, ...], repeats: int, overhead_us: float,
         metadata_path: Path | None = None) -> dict:
    if case.device != "stm32f103":
        fail("Transition-driven schedule synthesis is implemented for F103; other adapters audit real captures")
    labels = sorted(case.channels)
    if len(labels) < 2:
        fail("Transition planning needs at least two channels")
    if len(conditions) < 2 or len(set(conditions)) != len(conditions) or any(not c for c in conditions):
        fail("Use at least two distinct sweep conditions")
    if repeats < 3:
        fail("Require at least three repeats per transition, setting and condition")
    evidence = metadata_for(metadata_path, sweep, case)
    data = read_sweep(sweep, case)
    clock = case.timing["adc_clock_hz"]
    budget_us = min(case.period_us, 1e6/case.min_rate_hz)
    options: dict[tuple[str, str], list[dict]] = {}
    diagnostics = []
    missing = 0
    for prev, ch in itertools.permutations(labels, 2):
        candidates = []
        records = []
        for cycles in F103_CYCLES:
            samples = [data.get((prev, ch, cycles, c, "bound"), []) for c in conditions]
            n_min = min(map(len, samples))
            if n_min < repeats:
                missing += 1
                continue
            bound = max(max(group) for group in samples)
            item = {"previous": prev, "channel": ch, "sample_cycles": cycles,
                    "conversion_us": (cycles + 12.5) * 1e6 / clock,
                    "worst_error_with_uncertainty_mv": round(bound, 6),
                    "samples_per_condition_min": n_min}
            records.append(item)
            if bound <= case.max_error_mv:
                candidates.append(item)
        options[(prev, ch)] = candidates
        if records:
            diagnostics.append({"previous": prev, "channel": ch,
                                "shortest_test": records[0], "best_feasible": candidates[0] if candidates else None})

    legal = []
    attempts = 0
    # Fix the first channel to avoid counting cyclic rotations as different plans.
    for tail in itertools.permutations(labels[1:]):
        order = (labels[0],) + tail
        edges = list(zip(order[-1:] + order[:-1], order))
        attempts += 1
        if any(not options[edge] for edge in edges):
            continue
        chosen = [options[edge][0] for edge in edges]
        duration = overhead_us + sum(e["conversion_us"] for e in chosen)
        if duration > budget_us + 1e-9:
            continue
        worst = max(e["worst_error_with_uncertainty_mv"] for e in chosen)
        legal.append((duration, worst, order, chosen))

    effects = []
    for ch, condition in itertools.product(labels, conditions):
        for cycles in F103_CYCLES:
            bias = {}
            for prev in labels:
                group = data.get((prev, ch, cycles, condition), [])
                if len(group) >= repeats:
                    bias[prev] = round(statistics.median(group), 6)
            if len(bias) >= 2 and max(bias.values()) - min(bias.values()) > case.max_error_mv:
                effects.append({"channel": ch, "condition": condition, "sample_cycles": cycles,
                                "median_bias_by_predecessor_mv": bias})
                break
    result = {"origin": case.origin, "device": case.device, "sweep": evidence,
              "conditions": list(conditions), "orders_examined": attempts, "legal_orders": len(legal),
              "unmeasured_edge_settings": missing, "frame_budget_us": budget_us, "overhead_us": overhead_us,
              "transition_summary": diagnostics, "predecessor_effects": effects}
    if not legal:
        return {**result, "verdict": "unknown" if missing else "fail", "plan": None,
                "reason": "INSUFFICIENT_SWEEP" if missing else "NO_PLAN_MEETS_TIME_AND_ERROR"}
    duration, worst, order, edges = min(legal, key=lambda entry: entry[:3])
    return {**result, "verdict": "pass", "plan": {
        "order": list(order), "sample_cycles": {e["channel"]: e["sample_cycles"] for e in edges},
        "conversion_time_budget_us": round(duration, 6), "worst_tested_error_mv": worst,
        "transitions": edges}}


def emit_f103_header(path: Path, case: Case, order: tuple[str, ...], cycles: dict[str, float]):
    if set(case.channels) != {"A", "B", "C"} or any(case.channels[x].adc > 7 for x in case.channels):
        fail("Bundled F103 bench firmware profile needs channels A/B/C on PA0..PA7")
    if not 1000 <= case.period_us <= 1_000_000 or case.timing["adc_clock_hz"] != 4000000:
        fail("Bundled F103 firmware uses a 4 MHz ADC clock and a 1 ms to 1 s frame period")
    fields = [f"    {{ {case.channels[x].adc}u, {F103_CYCLES.index(cycles[x])}u, '{x}' }}" for x in order]
    lines = ["#pragma once", "", "/* Generated by acquisition-verify; F103 ADC1, HSI 8 MHz. */",
             f"#define FRAME_PERIOD_US {case.period_us}u",
             "#define ACQ_F103_CHANNELS \\", "    { " + ", ".join(x.strip() for x in fields) + " }", ""]
    with path.open("x", encoding="ascii", newline="\n") as f:
        f.write("\n".join(lines))
