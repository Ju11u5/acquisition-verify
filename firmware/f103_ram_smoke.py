"""Load the bundled STM32F103 VREFINT test into SRAM and record its UART output."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import struct
import sys
from functools import reduce
from operator import xor
from pathlib import Path

import serial

from capture_serial import read_csv

RAM_BASE = 0x20000800
RAM_TOP = 0x20005000
ACK = b"\x79"
DEVICE_IDS = (0x410, 0x414)
SAMPLE_COUNT = 120


def expect(conn: serial.Serial, length: int, phase: str) -> bytes:
    data = conn.read(length)
    if len(data) != length:
        raise TimeoutError(f"{phase}: received {len(data)} of {length} bytes")
    return data


def exchange(conn: serial.Serial, packet: bytes, phase: str) -> None:
    conn.write(packet)
    response = expect(conn, 1, phase)
    if response != ACK:
        raise ValueError(f"{phase}: expected ACK, got 0x{response.hex()}")


def checked_packet(payload: bytes) -> bytes:
    return payload + bytes((reduce(xor, payload),))


def command(conn: serial.Serial, code: int, phase: str) -> None:
    exchange(conn, bytes((code, code ^ 0xFF)), phase)


def run_from_sram(conn: serial.Serial, image: bytes) -> int:
    # AN3155. Only Get ID, Write Memory, Read Memory and Go are issued.
    conn.reset_input_buffer()
    exchange(conn, b"\x7f", "ROM sync (BOOT0=1, BOOT1=0, then reset)")
    command(conn, 0x02, "Get ID")
    if expect(conn, 1, "Get ID length") != b"\x01":
        raise ValueError("Expected a two-byte STM32 device ID")
    device_id = int.from_bytes(expect(conn, 2, "Device ID"), "big")
    if expect(conn, 1, "Get ID status") != ACK or device_id not in DEVICE_IDS:
        raise ValueError(f"Unsupported ROM device ID 0x{device_id:03x}")
    print(f"ROM sync OK. Chip ID: 0x{device_id:03x}", flush=True)

    for offset in range(0, len(image), 256):
        chunk = image[offset:offset + 256]
        address = checked_packet((RAM_BASE + offset).to_bytes(4, "big"))
        command(conn, 0x31, "Write Memory")
        exchange(conn, address, "SRAM write address")
        exchange(conn, checked_packet(bytes((len(chunk) - 1,)) + chunk), "Write SRAM data")
        command(conn, 0x11, "Read Memory")
        exchange(conn, address, "SRAM read address")
        command(conn, len(chunk) - 1, "SRAM read length")
        if expect(conn, len(chunk), "Read SRAM data") != chunk:
            raise ValueError(f"SRAM readback mismatch at offset 0x{offset:x}")

    print(f"SRAM readback matched {len(image)} bytes. Starting firmware.", flush=True)
    command(conn, 0x21, "Go")
    exchange(conn, checked_packet(RAM_BASE.to_bytes(4, "big")), "Go to SRAM")
    conn.parity = serial.PARITY_NONE
    return device_id


def measure(content: str) -> dict:
    rows = list(csv.DictReader(content.splitlines()))
    times = []
    codes = []
    for index, row in enumerate(rows):
        if int(row["sample"]) != index or int(row["frame"]) != index or row["channel"] != "V":
            raise ValueError(f"Unexpected sample sequence at CSV row {index + 2}")
        times.append(int(row["t_us"]))
        codes.append(int(row["code"]))
    periods = [later - earlier for earlier, later in zip(times, times[1:])]
    if times[0] != 0 or not 9950 <= min(periods) <= max(periods) <= 10050:
        raise ValueError("Unexpected device-clock cadence for the 10 ms profile")
    if not 1250 <= min(codes) <= max(codes) <= 2200:
        raise ValueError("VREFINT is outside the expected broad 12-bit code range")
    return {"samples": len(codes), "frame_gaps": 0, "device_clock_rate_hz": 1e6 / statistics.mean(periods),
            "frame_period_us_min": min(periods), "frame_period_us_max": max(periods),
            "code_min": min(codes), "code_max": max(codes), "code_mean": statistics.mean(codes)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--firmware", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    meta = args.out.with_suffix(".metadata.json")
    if args.out.exists() or meta.exists():
        parser.error("Capture or metadata already exists")
    image = args.firmware.read_bytes()
    if not 64 <= len(image) <= RAM_TOP - RAM_BASE - 1024:
        parser.error("Image must fit inside the approved SRAM window with stack space")
    stack_top, reset = struct.unpack_from("<II", image)
    if stack_top != RAM_TOP or not RAM_BASE + 64 <= reset < RAM_BASE + len(image) or not reset & 1:
        parser.error("Use the binary built with --ram-internal")
    padded = image + bytes((-len(image)) % 4)
    with serial.Serial(args.port, 115200, parity=serial.PARITY_EVEN, timeout=2, write_timeout=2) as conn:
        device = run_from_sram(conn, padded)
        conn.timeout = 0.45
        content = read_csv(conn, 8, SAMPLE_COUNT)
    evidence = {"origin": "bench", "scope": "ADC1_IN17 VREFINT, UART output, device-clock cadence",
                "device_id": f"0x{device:03x}", "firmware_sha256": hashlib.sha256(image).hexdigest(),
                "verified_sram_bytes": len(padded), "capture_sha256": hashlib.sha256(content.encode()).hexdigest(),
                **measure(content)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="ascii", newline="\n") as stream:
        stream.write(content)
    with meta.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
