"""Create deterministic model and fault cases. This never labels data as bench."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"acquisition-verify/scripts"))
from acqverify.schema import F103_CYCLES, read_case, write_json  # noqa: E402
from acqverify.eda import verify_nets  # noqa: E402

NET = ROOT/"examples/design/front-end.enet"
PIN_MAP = {"stm32f103": ((0,"PA0"), (1,"PA1"), (2,"PA2")),
           "rp2040": ((0,"GPIO26"), (1,"GPIO27"), (2,"GPIO28")),
           "esp32s3": ((3,"GPIO4"), (4,"GPIO5"), (5,"GPIO6")),
           "ads1115": ((0,"AIN0"), (1,"AIN1"), (2,"AIN2"))}
MODES = {"stm32f103":"software-sequence", "rp2040":"round-robin",
         "esp32s3":"continuous", "ads1115":"single-shot"}
HOLDOUT = {"A": 2540, "B": 340, "C": 1575}
SWEEP = {"range-a":{"A":2625,"B":325,"C":1540}, "range-b":{"A":440,"B":2540,"C":720}}
CHANNELS = "ABC"


def parse_value(text: str, unit: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([pnumkM]?)(.+)", text)
    if not match or match[3] != unit:
        raise ValueError(f"Expected a value ending in {unit}: {text}")
    powers = {"p":1e-12,"n":1e-9,"u":1e-6,"m":1e-3,"":1,"k":1e3,"M":1e6}
    return float(match[1])*powers[match[2]]


def fixture_values():
    parts = {x["props"]["Designator"]: x["props"].get("Value")
             for x in json.loads(NET.read_text(encoding="utf-8-sig"))["components"].values()}
    return {label: (parse_value(parts[f"R{i}"], "Ω"),parse_value(parts[f"C{i}"], "F"))
            for i,label in enumerate(CHANNELS,1)}


def acquisition_mv(previous, reference, r_source, c_filter, duration_us, r_switch=1000, c_sample=8e-12):
    """Two-node, two-capacitor track phase with a fully recovered external node."""
    gs, gw = 1/r_source, 1/r_switch
    trace = -(gs+gw)/c_filter - gw/c_sample
    determinant = gs*gw/(c_filter*c_sample)
    fast = (trace-math.sqrt(trace*trace-4*determinant))/2
    slow = determinant/fast
    initial = previous-reference
    derivative = -gw/c_sample*initial
    weight_fast = (derivative-slow*initial)/(fast-slow)
    t = duration_us/1e6
    return reference + weight_fast*math.exp(fast*t) + (initial-weight_fast)*math.exp(slow*t)


def ideal_code(mv, full=3300, codes=4096):
    return max(0, min(codes-1, round(mv*codes/full)))


def make_case(name, device, *, origin="analytic-model", order="ABC", settings=None, period=10000):
    timing = {
        "stm32f103":{"adc_clock_hz":4000000,"sample_cycles":settings or dict.fromkeys(CHANNELS, 1.5)},
        "rp2040":{"conversion_rate_hz":1200},
        "esp32s3":{"conversion_rate_hz":1200, "atten_db":dict.fromkeys(CHANNELS,12)},
        "ads1115":{"data_rate_sps":860,"i2c_hz":400000},
    }[device]
    channels = []
    checks = [{"component":"J2","terminal":"4","net":"GND"},
              {"component":"J1","terminal":"4","net":"GND"}]
    for i, (ch, (adc,pin)) in enumerate(zip(CHANNELS, PIN_MAP[device]), 1):
        net = f"ADC_{ch}"
        channels.append({"id":ch,"adc":adc,"pin":pin,"component":"J2","terminal":str(i),
                         "net":net,"ref_mv":HOLDOUT[ch],"ref_uncertainty_mv":0.25})
        checks += [{"component":f"R{i}","terminal":"1","net":f"SRC_{ch}"},
                   {"component":f"R{i}","terminal":"2","net":net},
                   {"component":f"C{i}","terminal":"1","net":"GND"},
                   {"component":f"C{i}","terminal":"2","net":net}]
    return {"schema":1,"name":name,"device":device,"mode":MODES[device],"origin":origin,
            "stimulus":"shared-front-end-holdout-v1","channels":channels,"order":list(order),
            "period_us":period,"full_scale_mv":4096 if device=="ads1115" else 3300,
            "code_scale":{"ads1115":"linear-ads1115","esp32s3":"calibrated-mv"}.get(device,"linear-unipolar"),
            "limits":{"max_error_mv":12,"min_rate_hz":98,"max_missing_frames":0},
            "fixture_checks":checks,"timing":timing}


def build_sweep(path, values):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("previous","channel","cycles","condition","sample_mv","reference_mv","uncertainty_mv"))
        for condition, expected in SWEEP.items():
            for prev in CHANNELS:
                for ch in CHANNELS:
                    if ch == prev:
                        continue
                    for cycles in F103_CYCLES:
                        for shift in (-0.33,0,0.33):
                            mv = acquisition_mv(expected[prev],expected[ch],*values[ch],cycles/4)+shift
                            val = ideal_code(mv)*3300/4096
                            writer.writerow((prev,ch,cycles,condition,round(val,6),expected[ch],0.25))


def build_capture(doc, path: Path, values: dict, fault=None):
    device=doc["device"]
    order=doc["order"]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer=csv.writer(stream, lineterminator="\n")
        writer.writerow(["sample","frame","t_us","channel","code"]
                        + (["calibrated_mv"] if device=="esp32s3" else []))
        sample=0
        previous=HOLDOUT[order[-1]]
        for frame in range(72):
            elapsed=frame * (12500 if fault=="slow" else doc["period_us"])
            for i,ch in enumerate(order):
                # Keep counters when synthesizing a missing frame.
                sample+=1
                if frame==17 and fault=="drop-swap":
                    continue
                jitter_mv=((frame+i)%5-2)*0.12
                ref=HOLDOUT[ch]
                if device=="stm32f103":
                    cycles=doc["timing"]["sample_cycles"][ch]
                    mv=acquisition_mv(previous,ref,*values[ch],cycles/4)
                    previous=mv
                else:
                    mv=ref
                if fault=="drop-swap" and ch in "AB":
                    mv=HOLDOUT["B" if ch=="A" else "A"]
                if fault=="slow" and ch=="C":
                    mv=3300
                code=ideal_code(mv+jitter_mv,full=4096,codes=32768) if device=="ads1115" else ideal_code(mv+jitter_mv)
                writer.writerow([sample-1,frame,elapsed,ch,code]
                                + ([round(min(3300,mv+jitter_mv),3)] if device=="esp32s3" else []))


def generate(out: Path, plan_path: Path | None):
    out.mkdir(parents=True, exist_ok=True)
    values=fixture_values()
    configs={
        "stm-base":(make_case("F103 固定序列与最短采样时间","stm32f103"),None),
        "rp-model":(make_case("RP2040 正常编码参考","rp2040"),None),
        "rp-fault":(make_case("RP2040 合成缺帧与 A/B 数据互换","rp2040",origin="fault-injection"),"drop-swap"),
        "esp-fault":(make_case("ESP32-S3 合成掉速与通道饱和","esp32s3",origin="fault-injection"),"slow"),
        "ads-model":(make_case("ADS1115 转换标度参考","ads1115"),None),
    }
    if plan_path:
        plan_doc=json.loads(plan_path.read_text(encoding="utf-8"))["plan"]
        configs["stm-optimized"]=(make_case("F103 调参后，独立输入复验","stm32f103",
                                           order=plan_doc["order"], settings=plan_doc["sample_cycles"]),None)
    for prefix,(doc,fault) in configs.items():
        case_path=out/f"{prefix}.json"
        write_json(case_path,doc)
        assert verify_nets(NET,read_case(case_path))["status"]=="pass"
        build_capture(doc,out/f"{prefix}.csv",values,fault)
    build_sweep(out/"transition-sweep.csv",values)
    write_json(out/"model.json",{
        "origin":"analytic-model","rc_values_from_actual_netlist":values,
        "f103_track_model":{"r_switch_ohm":1000,"c_sample_pf":8,"adc_clock_hz":4000000},
        "sweep_stimuli_mv":SWEEP,"held_out_stimulus_mv":HOLDOUT,
        "assumptions":["Illustrative switch and capacitor values, not a calibrated chip model.",
                       "External node fully recovers before its next acquisition.",
                       "ESP32-S3, RP2040 and ADS1115 reference rows are generated, not electrical simulations."]})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--plan",type=Path)
    args=parser.parse_args()
    generate(args.out,args.plan)
