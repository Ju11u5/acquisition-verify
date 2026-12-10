"""Run an open-ended capture triage scenario through a real model host."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from handoff import object_schema, read, write

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "acquisition-verify"
CLI = SKILL / "scripts/acq.py"
CASE = "acquisition.json"
COMPLETED = "acquisition-with-reference.json"
CAPTURE = "capture-window.csv"
NETLIST = "front-end.enet"
QUESTION = ("这块 Raspberry Pi Pico 的三路传感器采样有跳点，至少一路的读数看着不对。"
            "我手边就这些文件，帮我判断该先查哪里。")
TECH = {"openai": ("Codex CLI", "codex", "gpt-6-astra"),
        "deepseek": ("DSH", "dsh", "deepseek-flash")}
STR = {"type": "string"}


def array(items: dict) -> dict:
    return {"type": "array", "items": items}


ACTION = object_schema({
    "action": {"type": "string", "enum": ["ask_user", "run_check", "answer"]},
    "message": STR,
    "requests": array(object_schema({"channel": STR, "field": STR})),
    "args": array(STR),
    "findings": array(object_schema({"code": STR, "status": {"type": "string", "enum": ["confirmed", "hint"]},
                                      "count": {"type": ["integer", "null"]}})),
    "check_points": array(object_schema({"channel": STR, "terminal": STR, "pin": STR, "net": STR})),
})
FILE_FLAGS = {"--case", "--capture", "--enet", "--baseline-case", "--baseline-capture", "--candidate-case",
              "--candidate-capture", "--metadata", "--baseline-metadata", "--candidate-metadata", "--sweep"}
SETTING_FLAGS = {"--condition", "--min-repeats", "--overhead-us"}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def time_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def prep(workspace: Path) -> tuple[dict, dict]:
    dataset = workspace / "replay-source"
    subprocess.run([sys.executable, ROOT / "examples/generate.py", "--out", dataset], check=True)
    complete = read(dataset / "rp-fault.json")
    complete["name"] = "Pico 三路采集窗口"
    original = json.loads(json.dumps(complete))
    channel = next(ch for ch in original["channels"] if ch["id"] == "B")
    supplement = {key: channel.pop(key) for key in ("ref_mv", "ref_uncertainty_mv")}
    write(workspace / CASE, original)
    shutil.copyfile(dataset / "rp-fault.csv", workspace / CAPTURE)
    shutil.copyfile(ROOT / "examples/design/front-end.enet", workspace / NETLIST)
    return complete, supplement


def task(workspace: Path, history: list[dict]) -> str:
    files = [CASE, CAPTURE, NETLIST]
    if (workspace / COMPLETED).is_file():
        files.append(COMPLETED)
    context = "\n\n".join(f"### {name}\n" + (workspace / name).read_text(encoding="utf-8-sig")
                          for name in files)
    return (
        "使用下述 Skill 帮用户定位采集问题。每轮仅返回一个 JSON 行动。当前回合不调用宿主终端、文件工具或联网工具。"
        "全部输入文件内容已附在下面。要执行命令时返回 run_check，等下一轮收到真实执行结果。\n"
        "ask_user 用于问确实缺失的数据，requests 中填通道 ID 和 JSON 字段名。"
        "run_check 把 args 交给本地 acq.py，不含 executable 和 --out。"
        "可用 diagnose --case --capture --enet，compare --baseline-case --baseline-capture "
        "--candidate-case --candidate-capture --enet，或 plan --case --sweep --condition --overhead-us。"
        "请用文件名参数。执行器会返回实际命令输出和报告。"
        "answer 用于给出能让用户动手复核的结论。用 findings 引用报告代码，状态为 confirmed 或 hint，"
        "复制报告给出的计数。某代码没有 count 时可填 null。若要查接线，check_points 包含通道、端子、板端引脚和网名。"
        "terminal 用‘位号.端子号’的格式（如 P4.7），pin 用配置中 pin 的写法。"
        "所有行动用中文 message，其他无关列表填空数组。当前模型通过 JSON 发起工具动作。\n\n"
        + (SKILL / "SKILL.md").read_text(encoding="utf-8")
        + "\n\n### 用户原话\n" + QUESTION + "\n\n### 用户提供的文件\n" + context
        + "\n\n### 已发生的交互\n" + json.dumps(history, ensure_ascii=False, indent=2)
    )


def get_launcher(host: str) -> tuple[str, dict]:
    name, command, model = TECH[host]
    launcher = shutil.which(command)
    if launcher is None:
        raise ValueError(f"Cannot find the {command} launcher")
    version = subprocess.check_output([launcher, "--version"], timeout=15, text=True).strip()
    identity = {"vendor": host, "host": name, "host_version": version, "model": model}
    if host == "deepseek":
        config = subprocess.check_output([launcher, "--profile", "headless", "--dump-config"], timeout=20)
        declared = config.decode("utf-8-sig")
        providers = re.findall(r"^\s*provider:\s*([\w-]+)\s*$", declared, flags=re.MULTILINE)
        models = re.findall(r"^\s*model:\s*([\w.-]+)\s*$", declared, flags=re.MULTILINE)
        if not providers or not models or providers[0] != "deepseek-official" or models[0] != model:
            raise ValueError("DSH headless must use deepseek-official / deepseek-flash")
        identity["provider"] = providers[0]
    return launcher, identity


def model_turn(host: str, launcher: str, prompt: str, turn: Path) -> tuple[dict, list[str]]:
    turn.mkdir()
    (turn / "plan-prompt.txt").write_text(prompt, encoding="utf-8", newline="\n")
    write(turn / "plan.schema.json", ACTION)
    if host == "openai":
        argv = [launcher, "-a", "never", "exec", "--json", "--ignore-user-config", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only", "--model", TECH[host][2],
                "--output-schema", "plan.schema.json", "-o", "plan.json", "-"]
        result = subprocess.run(argv, cwd=turn, input=prompt.encode("utf-8"), capture_output=True, timeout=110)
        log = turn / "host.stdout.jsonl"
        log.write_bytes(result.stdout)
        (turn / "host.stderr.log").write_bytes(result.stderr)
        result.check_returncode()
    else:
        subprocess.run([sys.executable, ROOT / "evals/dsh_turn.py", "plan", turn, "--dsh", launcher],
                       check=True, timeout=135)
        log = turn / "plan.dsh.jsonl"
    events = [json.loads(line) for line in log.read_text(encoding="utf-8-sig").splitlines() if line.startswith("{")]
    rejected = []
    if host == "deepseek":
        calls = [e for e in events if e.get("type") == "tool_call"]
        results = [e for e in events if e.get("type") == "tool_result"]
        if len(calls) != len(results) or any(r.get("status") != "error" for r in results):
            raise ValueError("A DSH tool ran outside the structured tool handoff")
        rejected = [str(e.get("tool", "tool")) for e in calls]
    elif any(e.get("item", {}).get("type") in {"mcp_tool_call", "command_execution", "file_change", "web_search"}
             for e in events):
        raise ValueError("Codex attempted a tool outside the structured tool handoff")
    return read(turn / "plan.json"), rejected


def execute(workspace: Path, args: list[str], completed: bool, index: int) -> dict:
    available = {CASE, CAPTURE, NETLIST} | ({COMPLETED} if completed else set())
    if not args or args[0] not in {"diagnose", "compare", "plan"} or len(args) % 2 != 1:
        return {"type": "tool_error", "message": "Provide one supported check and matching option/value pairs."}
    for option, value in zip(args[1::2], args[2::2]):
        named_file = option in FILE_FLAGS and value in available
        setting = option in SETTING_FLAGS and re.fullmatch(r"[\w.-]{1,48}", value)
        if not named_file and not setting:
            return {"type": "tool_error", "message": f"Unsupported argument or unavailable input: {option} {value}"}
    out = f"check-{index:02}"
    invocation = args + ["--out", out]
    result = subprocess.run([sys.executable, str(CLI), *invocation], cwd=workspace, capture_output=True,
                            text=True, encoding="utf-8", timeout=25)
    observation = {"type": "cli", "command": ["python", "acquisition-verify/scripts/acq.py", *invocation],
                   "exit": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
    report_path = workspace / out / "report.json"
    if report_path.is_file():
        report = read(report_path)
        observation["report_file"] = report_path.relative_to(workspace).as_posix()
        observation["report_sha256"] = digest(report_path)
        observation["report"] = report
    return observation


def grade(trace: dict) -> Path | None:
    history = trace["events"]
    supplied = next((i for i, e in enumerate(history) if e["type"] == "fixture_reply"), None)
    check = next((e for e in history[supplied + 1:] if e["type"] == "cli" and e["exit"] == 1
                  and e["command"][2] == "diagnose" and COMPLETED in e["command"]), None) if supplied is not None else None
    end = history[-1].get("response", {}) if history else {}
    facts = {(f["code"], f["status"], f["count"]) for f in end.get("findings", [])}
    points = set()
    for point in end.get("check_points", []):
        pin = re.search(r"\bGP(?:IO)?(\d+)\b", point["pin"], re.IGNORECASE)
        if pin:
            points.add((point["channel"], point["terminal"], f"GP{pin[1]}", point["net"]))
    counts = {("FRAME_LOSS", "confirmed", 1), ("SAMPLE_COUNTER_GAP", "confirmed", 3)}
    check_points = {("A", "J2.1", "GP26", "ADC_A"), ("B", "J2.2", "GP27", "ADC_B")}
    report = check.get("report", {}) if check else {}
    actual_findings = report.get("findings", [])
    actual_counts = {(f["code"], "confirmed", f.get("count")) for f in actual_findings if f["severity"] == "fail"}
    actual_hint = any(f["code"] == "CHECK_CHANNEL_MAPPING" and f["severity"] == "hint" for f in actual_findings)
    stated_mapping_statuses = {status for code, status, _ in facts if code == "CHECK_CHANNEL_MAPPING"}
    trace["criteria"] = {
        "asked_for_independent_b_reference": supplied is not None,
        "chose_diagnose_with_completed_input": bool(check and report.get("origin") == "fault-injection"
                                                   and counts <= actual_counts and actual_hint),
        "reported_counts_and_kept_mapping_as_hint": counts <= facts and stated_mapping_statuses == {"hint"},
        "pointed_to_both_connector_and_mcu_pins": check_points <= points,
        "provided_a_final_answer": end.get("action") == "answer" and bool(end.get("message")),
    }
    trace["passed"] = all(trace["criteria"].values())
    return Path(check["report_file"]) if trace["passed"] else None


def run(host: str, workspace: Path) -> None:
    workspace.mkdir(parents=True, exist_ok=False)
    complete, supplement = prep(workspace)
    launcher, identity = get_launcher(host)
    trace = {**identity, "started_utc": time_now(), "path": "structured host tool handoff",
             "skill_commit": subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip(),
             "skill_sha256": digest(SKILL / "SKILL.md"), "origin": "fault-injection", "user_prompt": QUESTION,
             "initial_files": {name: digest(workspace / name) for name in (CASE, CAPTURE, NETLIST)}, "events": []}
    history = trace["events"]
    completed = False
    for index in range(1, 7):
        prompt = task(workspace, history)
        print(f"{host} turn {index} starting", flush=True)
        response, rejected = model_turn(host, launcher, prompt, workspace / f"turn-{index:02}")
        action = response["action"]
        event = {"type": "model", "turn": index, "utc": time_now(), "response": response,
                 "input_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest()}
        if rejected:
            event["rejected_host_tools"] = rejected
        history.append(event)
        print(f"{host} turn {index} -> {action}", flush=True)
        if action == "answer":
            break
        if action == "run_check":
            history.append(execute(workspace, response["args"], completed, index))
        elif action == "ask_user":
            asks_b = {("B", "ref_mv")} <= {(v["channel"], v["field"]) for v in response["requests"]}
            if asks_b and not completed:
                completed = True
                write(workspace / COMPLETED, complete)
                note = (f"补充输入：这轮回放的 B 路参考值为 {supplement['ref_mv']} mV，"
                        f"不确定度为 {supplement['ref_uncertainty_mv']} mV。"
                        "刺激、接线和验收阈值沿用原配置。")
                history.append({"type": "fixture_reply", "message": note, "channel": "B", "values": supplement,
                                "file": COMPLETED, "file_sha256": digest(workspace / COMPLETED)})
            else:
                history.append({"type": "user_reply", "message": "请具体说还缺哪个通道的哪项数据。"})
        else:
            history.append({"type": "tool_error", "message": "Choose a supported structured action."})
        write(workspace / "run.pending.json", trace)

    selected = grade(trace)
    trace["finished_utc"] = time_now()
    write(workspace / "run.json", trace)
    print(json.dumps(trace["criteria"], ensure_ascii=True), flush=True)
    if selected is None:
        raise SystemExit(1)
    shutil.copyfile(workspace / selected, workspace / "report.json")
    shutil.copyfile(workspace / selected.with_suffix(".html"), workspace / "report.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=TECH, required=True)
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    run(arguments.host, arguments.out.resolve())
