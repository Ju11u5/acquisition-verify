# 从异常现象定位复核引脚

两家模型的起始输入相同，只有一句异常描述和三份文件。

> 这块 Raspberry Pi Pico 的三路传感器采样有跳点，至少一路的读数看着不对。我手边就这些文件，帮我判断该先查哪里。

输入使用真实嘉立创 CLI 网表与故障注入 CSV。配置里保留接线映射、阈值及 A/C 路的参考值，B 路的参考电压和不确定度在追问后才提供。Python 执行器按每轮模型返回的结构化命令运行仓库 CLI，并把实际报告交回模型。型号、动作、回复、退出码及文件哈希均保留在记录中。

[初始配置](../examples/evidence/agent-triage/acquisition.json) · [采样 CSV](../examples/evidence/agent-triage/capture-window.csv) · [嘉立创网表](../examples/design/front-end.enet) · [补充后的配置](../examples/evidence/agent-triage/acquisition-with-reference.json)

## 实跑结果

| 模型与宿主 | 实际路径 | 运行记录 |
|---|---|---|
| OpenAI `gpt-6-astra`，Codex CLI `0.163.0` | 第 1 轮追问 B 路参考值。补齐后选择 `diagnose`，最后给出复核引脚 | [OpenAI](../examples/evidence/agent-triage/openai.json) |
| DeepSeek `deepseek-flash`，DSH `0.2.1-rc.2` | 先尝试 `diagnose`，收到缺字段错误后追问 B 路参考值。补齐后重跑并给出复核引脚 | [DeepSeek](../examples/evidence/agent-triage/deepseek.json) |

两家在同一版 Skill 上均通过 5 项判据。两份 CLI 报告的 SHA-256 一致。报告确认日志缺少第 17 帧，共缺 3 条采样记录。A、B 的电压接近对方参考值，两家都建议复核 `J2.1 → GPIO26` 与 `J2.2 → GPIO27`。A/B 映射是数据线索，物理接线原因需独立复测。[报告 JSON](../examples/evidence/agent-triage/report.json)

## 复现

在仓库 Git 工作树中使用 Python 3.10+。已登录的 Codex CLI 和 DSH 命令应位于 `PATH`。DSH 的 `headless` 配置用 `deepseek-official / deepseek-flash`。为每次运行指定新目录。

```bash
python evals/triage.py --host openai --out proof-triage-openai
python evals/triage.py --host deepseek --out proof-triage-deepseek
```

每次输出包含输入、模型轮次和 `run.json`。通过时还会保存实际 `report.json` 与 `report.html`。两家使用同样的用户问题、文件内容和判据。回放夹具在模型请求缺失数据后提供预置参考读数，本例用于检验模型的排查过程。

配音版按四个画面阶段分句，字幕直接烧录在画面底部。旁白采用 RVC 音色。[Maobailing 模型来源](https://huggingface.co/maotianchen/maobailing_rvc)

[配音与硬字幕版 MP4](https://github.com/Ju11u5/acquisition-verify/releases/download/v0.1.0/Acquisition-Verify-v0.1.0-agent-triage-cn.mp4) · [双模型回归记录](compatibility.md)
