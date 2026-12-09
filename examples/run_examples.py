from __future__ import annotations

import argparse
import html
import json
import subprocess
import sys
from pathlib import Path

from generate import NET, ROOT, generate

CLI = ROOT/"acquisition-verify/scripts/acq.py"


def run(out: Path) -> list[dict]:
    if out.resolve() == ROOT or (ROOT/"examples").resolve() in out.resolve().parents:
        raise ValueError("Use a separate reports directory, not the project or its examples directory")
    out.mkdir(parents=True, exist_ok=True)
    data = out/"inputs"
    generate(data, None)
    results = []

    def scenario(name, title, code, command, keys=()):
        directory=out/name
        argv=[sys.executable,str(CLI),*map(str,command),"--out",str(directory)]
        actual=subprocess.run(argv,capture_output=True,text=True,encoding="utf-8",timeout=35)
        if not (directory/"report.json").is_file():
            raise RuntimeError(f"{name}: {actual.stderr or actual.stdout}")
        report=json.loads((directory/"report.json").read_text(encoding="utf-8"))
        findings={x["code"] for x in report.get("findings",[])}
        if actual.returncode!=code or not set(keys).issubset(findings):
            raise RuntimeError(f"{name}: expected {code} {keys}; actual {actual.returncode} {sorted(findings)}")
        results.append({"name":name,"title":title,"expected_exit":code,"actual_exit":actual.returncode,
                        "verdict":report["verdict"],"origin":report["origin"],
                        "finding_codes":sorted(findings),"report":f"{name}/report.html"})
        print(f"{name}: observed {actual.returncode}, expected {code}; {report['origin']}", flush=True)
        return report

    def base_diag(prefix):
        return ["diagnose","--case",data/f"{prefix}.json","--capture",data/f"{prefix}.csv","--enet",NET]

    scenario("01-stm-baseline","F103 基线误差超限",1,base_diag("stm-base"),("ERROR_LIMIT_EXCEEDED",))
    plan=scenario("02-stm-plan","F103 根据两组条件求采样方案",0,
         ["plan","--case",data/"stm-base.json","--sweep",data/"transition-sweep.csv",
          "--condition","range-a","--condition","range-b","--overhead-us",60])
    if not plan["predecessor_effects"]:
        raise RuntimeError("Expected a predecessor-dependent error in the controlled sweep")
    generate(data,out/"02-stm-plan/report.json")
    change=scenario("03-stm-ab","F103 用独立输入复验改动",0,
            ["compare","--enet",NET,"--baseline-case",data/"stm-base.json",
             "--baseline-capture",data/"stm-base.csv","--candidate-case",data/"stm-optimized.json",
             "--candidate-capture",data/"stm-optimized.csv"])
    before=max(row["baseline_error_mv"] for row in change["comparison"])
    after=max(row["candidate_error_mv"] for row in change["comparison"])
    if not (before > 12 >= after):
        raise RuntimeError("Expected the held-out baseline to exceed the error threshold")
    if not after<before or any(row["candidate_rate_hz"]<98 for row in change["comparison"]):
        raise RuntimeError("The optimized plan must improve the largest error at the required throughput")
    results[-1]["max_error_change_mv"]=[before,after]
    scenario("04-rp-fault","RP2040 缺帧与数据串路",1,base_diag("rp-fault"),
             ("FRAME_LOSS","SAMPLE_COUNTER_GAP","CHECK_CHANNEL_MAPPING"))
    scenario("05-esp-fault","ESP32-S3 掉速与饱和",1,base_diag("esp-fault"),
             ("CHANNEL_RATE_LOW","CHECK_RANGE_OR_SATURATION"))
    scenario("06-ads-model","外置 ADS1115 的量程标度",0,base_diag("ads-model"))
    scenario("07-cross-mcu","F103 与 RP2040 同条件对照",0,
             ["compare","--enet",NET,"--baseline-case",data/"stm-optimized.json",
              "--baseline-capture",data/"stm-optimized.csv","--candidate-case",data/"rp-model.json",
              "--candidate-capture",data/"rp-model.csv"])
    (out/"examples.json").write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return results


def index(out: Path, rows: list[dict]) -> None:
    def e(x): return html.escape(str(x))
    verdict={"pass":"通过","fail":"阻断","unknown":"证据不足"}
    origin={"analytic-model":"解析仿真或生成参考数据","fault-injection":"合成故障"}
    detail = "".join(
        f'<tr><th scope="row"><a href="{e(x["report"])}">{e(x["title"])}</a></th>'
        f'<td>{e(origin[x["origin"]])}</td><td>{e(verdict[x["verdict"]])}</td>'
        f'<td>{x["actual_exit"]} / {x["expected_exit"]}</td></tr>' for x in rows)
    (out/"index.html").write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>跨平台采集验收 · 可复现实验</title>
    <style>
    :root{{font:16px/1.65 system-ui, "Microsoft YaHei",sans-serif;color:#183442;background:#f1f5f7}}
    main{{max-width:1050px;margin:0 auto;padding:clamp(18px,5vw,52px)}}
    header{{border-bottom:2px solid #2c656f;margin-bottom:22px}}h1{{font-size:clamp(1.9rem,4vw,2.9rem);line-height:1.23}}
    a{{color:#095b70;text-underline-offset:4px}}.wrap{{overflow:auto}}
    table{{border-collapse:collapse;width:100%;min-width:560px;background:#fff;border:1px solid #b5cbd2}}
    th,td{{padding:11px 14px;text-align:left;border-bottom:1px solid #cbd9de}}td{{font-variant-numeric:tabular-nums}}
    thead{{background:#e4eef2}}footer{{font-size:.92rem;margin-top:16px}}
    </style><main><header><h1>跨平台传感器采集验收</h1>
    <p>同一份嘉立创前端网表，{len(rows)} 个可复跑用例。点击案例查看测量指标、原理图引脚、异常与输入哈希。</p></header>
    <div class=wrap><table><thead><tr><th>案例</th><th>数据来源</th><th>工程判定</th><th>实际 / 预期退出码</th></tr></thead>
    <tbody>{detail}</tbody></table></div>
    <footer>前端网表来自实际嘉立创工程。这个页面的波形和采样值来自模型或合成故障，适合验证诊断逻辑。实板验证需接入对应测试板。
    <br>#嘉立创EDA AI生态热身赛</footer></main>""",encoding="utf-8")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,default=ROOT/"reports")
    args=parser.parse_args()
    index(args.out,run(args.out))
