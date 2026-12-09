---
name: acquisition-verify
description: Diagnose and compare embedded sensor acquisition using a JLCEDA ENET 2.0 netlist, explicit ADC configuration and raw timestamped CSV. Use for channel swaps, ADC error or rate, missing frames, F103 transition-dependent settling, or a port between F103, ESP32-S3, RP2040 and ADS1115.
---

# Acquisition Verify

Use `scripts/acq.py` from this skill directory with Python 3.10 or newer. The same commands and result schema apply across hosts. Start with `--help` on the relevant subcommand for options.

1. Identify the ADC and acquisition mode, the intended net/terminal per channel, the reference levels and uncertainty, and the error and effective-rate limits. Load [input contracts](references/inputs.md) when creating or reviewing a case file. Existing case fields are the test contract. Ask for an unresolved threshold or reference rather than inventing one.
2. Use the supplied JLCEDA ENET 2.0 netlist. To read an active schematic, use `export-enet` with the exact editor session and page UUID as described in the input reference. Treat a netlist as evidence of design connections and the channel assignment as an explicit MCU mapping. A shared fixture connector is not proof of physical wiring.
3. Choose the command matching the task:
   - `diagnose` checks schematic terminals, frame and sample counters, channel sequence, measured rate, and error against the reference.
   - `compare` replays two captures against the same stimulus and limits. It can compare different devices if logical channels and references match.
   - `plan` enumerates F103 scan orders and legal per-channel timings from controlled transition sweeps. Use it when the user has comparable sweeps for at least two conditions. For a compatible F103 bench profile, optionally emit a new C header. Read [settling and limits](references/planning.md) before interpreting or applying the plan.
4. Inspect `report.json` and its verdict. Then cite the affected channel, net, measured metric, limit, provenance and remaining ambiguity. Exit 0 means the enabled checks passed for this input, 1 means a test limit failed, 2 means invalid input, and 3 means insufficient evidence.

Distinguish a netlist mismatch, a data signature hint and a measured fault. A reading close to another channel's reference suggests a mapping problem and calls for an independent check. A counter gap detects a lost record at its measurement boundary. It cannot establish where upstream loss occurred. A fixed channel order alone does not prove predecessor-dependent settling. A modeled recommendation stays a hypothesis until a fresh capture verifies it.

Existing hardware access and project-write permissions come from the user task. The CLI performs read-only design checks and emits reports and optional profile files. Use a bench capture only with the correct board, reference, and capture metadata. Refer to its acquisition timestamps and converter calibration appropriately.
