from __future__ import annotations

import html
import json


STYLE = """
:root{color-scheme:light;--ink:#172b34;--muted:#425963;--line:#cbd9db;--surface:#fff;--wash:#f2f7f7;
--accent:#116459;--red:#9f2e36;font:16px/1.6 system-ui,"Microsoft YaHei",sans-serif}
*{box-sizing:border-box}body{margin:0;background:var(--wash);color:var(--ink)}
main{width:min(1120px,calc(100% - 32px));margin:36px auto 70px}
header,section{background:var(--surface);padding:clamp(16px,3vw,32px);border:1px solid var(--line);
border-radius:12px;margin-bottom:16px}h1,h2{line-height:1.25}
h1{font-size:clamp(1.75rem,4vw,2.7rem);margin:10px 0}h2{font-size:1.3rem;margin:0 0 12px}
p{margin:8px 0}.secondary{color:var(--muted)}.tablescroll{overflow-x:auto}
.tag{display:inline-block;background:#e2f1ec;color:var(--accent);font-weight:650;padding:3px 10px;border-radius:6px}
.tag.fail{background:#fde9e7;color:var(--red)}.tag.unknown{background:#fff1cd;color:#684600}
table{border-collapse:collapse;width:100%;text-align:left;font-variant-numeric:tabular-nums}
td,th{padding:8px 10px;border-bottom:1px solid var(--line)}
th{font-weight:650;color:#314d55}tr:last-child td{border-bottom:0}ul{margin:0;padding-left:23px}
details pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:0.82rem}
code{color:#165a50}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(132px,1fr));gap:10px}
.value{padding:10px;border:1px solid var(--line);border-radius:6px}.value b{display:block;font-size:1.3rem}
"""

LABELS = {"pass": "通过", "fail": "未通过", "unknown": "证据不足", "missing": "缺少位号或引脚",
          "mismatch": "不一致"}
ORIGIN = {"analytic-model": "解析仿真", "fault-injection": "合成故障", "bench": "用户提供的实板记录"}
ISSUES = {
    "SCHEMATIC_PIN_MISMATCH": "原理图连接与声明不一致",
    "INSUFFICIENT_CAPTURE": "有效样本或时间跨度不足",
    "CHANNEL_RATE_LOW": "实际有效采样率低于要求",
    "ERROR_LIMIT_EXCEEDED": "对参考值的最大绝对误差超限",
    "REFERENCE_MARGIN_OVERLAP": "参考测量不确定度跨过误差限",
    "CHECK_CHANNEL_MAPPING": "读数更接近另一路的参考值，请复核通道、接线或数据标签",
    "CHECK_RANGE_OR_SATURATION": "出现大量满量程码，请检查量程、参考值和输入电压",
    "FRAME_LOSS": "缺帧或帧内缺通道",
    "SAMPLE_COUNTER_GAP": "序号不连续",
    "SCAN_ORDER_MISMATCH": "实际通道顺序与声明不符",
}


def esc(value) -> str:
    return html.escape(str(value))


def badge(value) -> str:
    return f'<span class="tag {esc(value)}">{esc(LABELS.get(value, value))}</span>'


def table(headers, rows):
    h = "".join(f"<th scope=col>{esc(x)}</th>" for x in headers)
    contents = "".join("<tr>" + "".join(f"<td>{esc(x)}</td>" for x in row) + "</tr>" for row in rows)
    return f'<div class="tablescroll"><table><thead><tr>{h}</tr></thead><tbody>{contents}</tbody></table></div>'


def capture_section(report):
    channels = report["measurements"]["channels"]
    values = table(("通道", "样本", "参考 mV", "实测中位数 mV", "最大误差 mV", "P95 误差 mV",
                    "有效 Hz", "误差验收", "速率验收"),
                   [(k, v["samples"], v.get("reference_mv", "—"), v.get("median_mv", "—"),
                     v.get("max_abs_error_mv", "—"), v.get("p95_abs_error_mv", "—"), v.get("rate_hz", "—"),
                     LABELS.get(v.get("error_status"), "—"), LABELS.get(v.get("rate_status"), "—"))
                    for k, v in channels.items()])
    timing = report["timing"]
    signal = "".join(f'<div class="value">{esc(key)}<b>{esc(val)}</b></div>'
                     for key, val in (("帧数", timing["observed_frames"]), ("缺帧", timing["missing_frames"]),
                                      ("不完整帧", timing["incomplete_frames"]),
                                      ("顺序异常帧", timing["order_fault_frames"])))
    findings = "".join(f"<li>{esc(ISSUES.get(f['code'], f['code']))}"
                       f" {esc(f.get('channel', ''))} <code>{esc(f['code'])}</code></li>"
                       for f in report["findings"]) or "<li>达到本案例的验收阈值。</li>"
    return (f"<section><h2>{esc(report['case'])} · {esc(report['device'])}</h2>{badge(report['verdict'])}"
            f'<div class="grid">{signal}</div>{values}<ul>{findings}</ul></section>')


def page(report: dict) -> str:
    origin = ORIGIN.get(report.get("origin"), "未知")
    if "comparison" in report:
        title = "采集改版对比"
        body = "<section><h2>同一刺激与验收阈值</h2>" + table(
            ("通道", "基线最大误差 mV", "修改后最大误差 mV", "误差变化 mV", "基线 Hz", "修改后 Hz"),
            [(r["channel"], r["baseline_error_mv"], r["candidate_error_mv"], r["error_change_mv"],
              r["baseline_rate_hz"], r["candidate_rate_hz"]) for r in report["comparison"]]) + "</section>"
        body += capture_section(report["baseline"]) + capture_section(report["candidate"])
        topology = report["candidate"]["design"]
    elif "plan" in report:
        title = "F103 采样方案"
        plan = report["plan"]
        if plan:
            body = (f"<section><h2>建议顺序</h2><p>{esc(' → '.join(plan['order']))}</p>"
                    f"<p>转换与开销预算 {esc(plan['conversion_time_budget_us'])} μs，"
                    f"扫参中最坏误差含参考不确定度 {esc(plan['worst_tested_error_mv'])} mV</p>"
                    + table(("前序通道", "当前通道", "采样周期", "扫参最坏误差 mV"),
                            [(r["previous"], r["channel"], r["sample_cycles"],
                              r["worst_error_with_uncertainty_mv"]) for r in plan["transitions"]])
                    + "</section>")
        else:
            body = f"<section><h2>当前证据下无可用方案</h2><p>{esc(report.get('reason'))}</p></section>"
        topology = None
    else:
        title = "采集链诊断"
        body = capture_section(report)
        topology = report["design"]
    if topology:
        body += "<section><h2>原理图连接证据</h2>" + table(("位号", "引脚", "要求", "网表", "状态"),
                    [(r["component"], r["terminal"], r["expected"], r["actual"] or "—",
                      LABELS[r["status"]]) for r in topology["checks"]]) + "</section>"
    details = esc(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{esc(title)}</title><style>{STYLE}</style></head><body><main>"
            f"<header>{badge(report['verdict'])}<h1>{esc(title)}</h1><p class=secondary>采集证据来源 · {esc(origin)}"
            "</p></header>" + body + "<section><details><summary>完整结果与输入哈希</summary>"
            f"<pre>{details}</pre></details></section></main></body></html>")
