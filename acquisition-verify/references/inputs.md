# Input contracts

Use `examples/generate.py` in the project repository to see complete example case JSON and CSV. Paths in the CLI are ordinary local paths. The analysis scripts run without external Python packages.

## Hardware case

Case schema is 1. Each case indicates `device`, `mode`, `name`, `origin`, `stimulus`, `period_us`, `code_scale`, `full_scale_mv`, `order`, `timing`, `channels`, and `limits`. The optional `fixture_checks` adds terminal-to-net facts to the gate.

| Device | Mode | Cycle and conversion description |
| --- | --- | --- |
| `stm32f103` | `software-sequence` | ADC1. `timing.adc_clock_hz` and `timing.sample_cycles` by logical channel. |
| `esp32s3` | `continuous` | ADC1. `timing.conversion_rate_hz`, `timing.atten_db` by logical channel. Use externally calibrated millivolts for an accuracy check when available. |
| `rp2040` | `round-robin` | Mask sets the ascending cyclic sequence, which may start at a selected channel. `timing.conversion_rate_hz`. |
| `ads1115` | `single-shot` | Single-ended mux. `timing.data_rate_sps` and `timing.i2c_hz`. ADC code is signed and full-scale denominator is 32768. The chosen PGA range still has to respect board supply and pin limits. |

A channel contains `id`, ADC number `adc`, `pin` (for example `PA0`), `net`, component designator `component`, pin number string `terminal`, `ref_mv` and `ref_uncertainty_mv`. For a rig, component/terminal is its mating connector pin and the ADC pin is the declared hookup. For an integrated design both may identify pins of the MCU itself. ADC channel mappings and allowed order are validated for these adapters. An untested chip requires a reviewed mapping, an adapter and evidence. Passing checks for one family member does not extend its support automatically.

Limits are `max_error_mv`, `min_rate_hz`, and `max_missing_frames`. Comparison requires the same references, stimulus, topology expectations and limits. Reported sample rate uses same-channel timestamps across the capture. The error gate uses worst recorded absolute error together with the declared reference uncertainty. If the uncertainty interval straddles the threshold, the verdict is unknown. A pass applies to the captured conditions.

## Capture and evidence

CSV header:

```text
sample,frame,t_us,channel,code
```

Add `calibrated_mv` when the case requests `code_scale: calibrated-mv`. Each row has the retained sample counter, frame counter, monotonic timestamp in microseconds, logical channel, and ADC code. Use complete frames. Record where the hardware timestamp was taken. The supplied demo firmware timestamps each retained frame, so its timestamps support frame cadence and channel throughput. They do not measure inter-channel aperture skew.

Possible origins are `bench`, `analytic-model`, and `fault-injection`. At origin `bench`, supply a JSON sidecar with `origin`, `capture_sha256`, `stimulus`, `capture_id`, `board`, `firmware_sha256`, and `reference_note`. The analyzer checks the capture hash. The person acquiring the data supplies the board, reference, and flashed build identity. The optional serial capture helper creates the sidecar from the selected firmware and your reference note.

## Obtain the JLCEDA netlist

Use the ENET 2.0 export from the project's schematic. If the target schematic page is already active, the skill can retrieve it through the EDA CLI without changing the editor:

```bash
python scripts/acq.py export-enet --session SESSION_ID --page-uuid PAGE_UUID --out capture.enet
```

Get session IDs using `lceda-pro session list` and use the active page UUID for the intended design. If the executable is not on PATH, add `--executable PATH`. After editing the schematic, save it and verify exported terminal mappings before interpreting hardware results.

JLCEDA Pro 4.1.117.3627a1cf was used for the included native project and netlist. The public EPRO2 copy omits optional document owner metadata. The official project format and APIs are versioned.
