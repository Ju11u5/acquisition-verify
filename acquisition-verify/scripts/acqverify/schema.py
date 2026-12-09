from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path


class InputError(ValueError):
    """An input cannot support the requested check."""


NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,23}\Z")
F103_CYCLES = (1.5, 7.5, 13.5, 28.5, 41.5, 55.5, 71.5, 239.5)
ADS1115_RATES = (8, 16, 32, 64, 128, 250, 475, 860)


@dataclass(frozen=True)
class Device:
    label: str
    mode: str
    channel_pins: dict[int, str]
    code_min: int
    code_max: int
    sequence: str


# Exact supported acquisition paths. Values refer to the ADC input, not
# arbitrary pads on a particular board variant.
DEVICES = {
    "stm32f103": Device("STM32F103 ADC1", "software-sequence",
                         {i: f"PA{i}" for i in range(8)} | {8: "PB0", 9: "PB1"}
                         | {10+i: f"PC{i}" for i in range(6)}, 0, 4095, "programmable"),
    "esp32s3": Device("ESP32-S3 ADC1", "continuous",
                       {i: f"GPIO{i+1}" for i in range(10)}, 0, 4095, "pattern"),
    "rp2040": Device("RP2040 ADC", "round-robin",
                      {i: f"GPIO{26+i}" for i in range(4)}, 0, 4095, "ascending"),
    "ads1115": Device("ADS1115 single-ended", "single-shot",
                       {i: f"AIN{i}" for i in range(4)}, -32768, 32767, "programmable"),
}
ORIGINS = {"bench", "analytic-model", "fault-injection"}


def fail(message: str):
    raise InputError(message)


def expect_keys(value, required, optional=(), context="object"):
    if not isinstance(value, dict):
        fail(f"{context} must be a JSON object")
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing or extra:
        fail(f"{context}: missing {sorted(missing)}, unknown {sorted(extra)}")
    return value


def number(value, context, *, minimum=None, maximum=None) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        fail(f"{context} must be a finite number")
    val = float(value)
    if minimum is not None and val < minimum or maximum is not None and val > maximum:
        fail(f"{context} outside allowed range [{minimum}, {maximum}]")
    return val


def integer(value, context, *, minimum=None, maximum=None) -> int:
    if type(value) is not int:
        fail(f"{context} must be an integer")
    number(value, context, minimum=minimum, maximum=maximum)
    return value


def string(value, context, *, identifier=False) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        fail(f"{context} must be nonempty text (up to 200 characters)")
    if identifier and not NAME.fullmatch(value):
        fail(f"{context} must be an ASCII identifier")
    return value


def array(value, context, *, minimum=1, maximum=64) -> list:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        fail(f"{context} must have {minimum} to {maximum} items")
    return value


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path: Path, *, limit=20_000_000):
    if path.stat().st_size > limit:
        fail(f"JSON exceeds {limit} bytes: {path.name}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_pairs,
                          parse_constant=lambda literal: fail(f"Invalid JSON number: {literal}"))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise InputError(f"{path.name}: invalid JSON: {exc}") from exc


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


@dataclass(frozen=True)
class Channel:
    label: str
    adc: int
    pin: str
    net: str
    component: str
    terminal: str
    ref_mv: float
    ref_uncertainty_mv: float


@dataclass(frozen=True)
class Case:
    name: str
    device: str
    mode: str
    origin: str
    stimulus: str
    channels: dict[str, Channel]
    order: tuple[str, ...]
    period_us: int
    full_scale_mv: float
    code_scale: str
    max_error_mv: float
    min_rate_hz: float
    max_missing_frames: int
    timing: dict
    fixture: tuple[tuple[str, str, str], ...]


def read_case(path: Path) -> Case:
    fields = ("schema", "name", "device", "mode", "origin", "stimulus", "channels",
              "order", "period_us", "full_scale_mv", "code_scale", "limits", "timing")
    doc = expect_keys(read_json(path), fields, ("fixture_checks",), "case")
    if integer(doc["schema"], "schema") != 1:
        fail("Only case schema 1 is supported")
    name = string(doc["name"], "name")
    device_id = string(doc["device"], "device")
    device = DEVICES.get(device_id)
    if device is None:
        fail(f"Unknown device: {device_id}; supported paths: {', '.join(DEVICES)}")
    if doc["mode"] != device.mode:
        fail(f"{device_id} currently supports mode {device.mode}")
    if doc["origin"] not in tuple(ORIGINS):
        fail("origin must be bench, analytic-model, or fault-injection")
    stimulus = string(doc["stimulus"], "stimulus")
    period = integer(doc["period_us"], "period_us", minimum=100, maximum=60_000_000)
    fs = number(doc["full_scale_mv"], "full_scale_mv", minimum=1, maximum=20_000)
    if doc["code_scale"] not in ("linear-unipolar", "linear-ads1115", "calibrated-mv"):
        fail("Unknown code_scale")
    if doc["code_scale"] == "linear-ads1115" and device_id != "ads1115":
        fail("linear-ads1115 requires ADS1115")
    if doc["code_scale"] == "linear-unipolar" and device_id == "ads1115":
        fail("ADS1115 requires its signed scale or calibrated-mv")
    channels = {}
    used_adc = set()
    used_terminals = set()
    for row in array(doc["channels"], "channels", maximum=6):
        expect_keys(row, ("id", "adc", "pin", "net", "component", "terminal", "ref_mv",
                          "ref_uncertainty_mv"), context="channel")
        label = string(row["id"], "channel id", identifier=True)
        adc = integer(row["adc"], f"{label}.adc")
        pin = string(row["pin"], f"{label}.pin")
        comp = string(row["component"], f"{label}.component")
        term = string(row["terminal"], f"{label}.terminal")
        if label in channels or adc in used_adc or (comp, term) in used_terminals:
            fail("Channel IDs, converter inputs and schematic terminals must be unique")
        if device.channel_pins.get(adc) != pin:
            fail(f"{label}: {device_id} ADC input {adc} must map to {device.channel_pins.get(adc)}")
        ref = number(row["ref_mv"], f"{label}.ref_mv", minimum=0, maximum=fs)
        unc = number(row["ref_uncertainty_mv"], f"{label}.ref_uncertainty_mv", minimum=0, maximum=fs)
        channels[label] = Channel(label, adc, pin, string(row["net"], "net"), comp, term, ref, unc)
        used_adc.add(adc)
        used_terminals.add((comp, term))
    order = tuple(string(v, "order item") for v in array(doc["order"], "order", maximum=6))
    if len(order) != len(channels) or set(order) != set(channels):
        fail("order must contain each channel exactly once")
    if device.sequence == "ascending":
        ascending = tuple(sorted(order, key=lambda c: channels[c].adc))
        i = ascending.index(order[0])
        if order != ascending[i:] + ascending[:i]:
            fail("RP2040 round-robin can choose the start channel; the enabled channel mask fixes the cyclic order")
    limits = expect_keys(doc["limits"], ("max_error_mv", "min_rate_hz", "max_missing_frames"),
                         context="limits")
    max_error = number(limits["max_error_mv"], "max_error_mv", minimum=0.001, maximum=fs)
    min_rate = number(limits["min_rate_hz"], "min_rate_hz", minimum=0.001, maximum=100000)
    max_loss = integer(limits["max_missing_frames"], "max_missing_frames", minimum=0)
    if min_rate > 1e6 / period * 1.001:
        fail("Requested minimum rate exceeds nominal frame rate")
    timing = validate_timing(device_id, doc["timing"], channels)
    fixture = []
    for x in array(doc.get("fixture_checks", []), "fixture_checks", minimum=0):
        expect_keys(x, ("component", "terminal", "net"), context="fixture check")
        fixture.append(tuple(string(x[key], key) for key in ("component", "terminal", "net")))
    return Case(name, device_id, device.mode, doc["origin"], stimulus, channels, order, period,
                fs, doc["code_scale"], max_error, min_rate, max_loss, timing, tuple(fixture))


def validate_timing(device: str, timing, channels) -> dict:
    if device == "stm32f103":
        expect_keys(timing, ("adc_clock_hz", "sample_cycles"), context="F103 timing")
        integer(timing["adc_clock_hz"], "adc_clock_hz", minimum=600000, maximum=14000000)
        vals = expect_keys(timing["sample_cycles"], channels, context="sample_cycles")
        for label, value in vals.items():
            if number(value, f"{label} sample cycles") not in F103_CYCLES:
                fail(f"{label} uses an unsupported STM32F103 sample time")
    elif device == "esp32s3":
        expect_keys(timing, ("conversion_rate_hz", "atten_db"), context="ESP32-S3 timing")
        integer(timing["conversion_rate_hz"], "conversion_rate_hz", minimum=611, maximum=83333)
        for label, value in expect_keys(timing["atten_db"], channels, context="atten_db").items():
            if number(value, f"{label} attenuation") not in (0, 2.5, 6, 12):
                fail(f"{label} uses an unsupported ESP32-S3 attenuation")
    elif device == "rp2040":
        expect_keys(timing, ("conversion_rate_hz",), context="RP2040 timing")
        integer(timing["conversion_rate_hz"], "conversion_rate_hz", minimum=733, maximum=500000)
    else:
        expect_keys(timing, ("data_rate_sps", "i2c_hz"), context="ADS1115 timing")
        if integer(timing["data_rate_sps"], "data_rate_sps") not in ADS1115_RATES:
            fail("Unsupported ADS1115 data rate")
        if integer(timing["i2c_hz"], "i2c_hz") not in (100000, 400000):
            fail("This ADS1115 adapter uses 100 kHz or 400 kHz I2C")
    return timing


def conversion_to_mv(case: Case, code: int, mv: float | None = None) -> float:
    if case.code_scale == "calibrated-mv":
        if mv is None:
            fail("This case requires calibrated_mv in every valid capture row")
        return mv
    if case.code_scale == "linear-ads1115":
        return code * case.full_scale_mv / 32768
    # 12-bit ideally spans 4096 code bins. Use a chip-provided or measured
    # calibrated value for an accuracy claim on paths with nonlinear ADCs.
    return code * case.full_scale_mv / 4096
