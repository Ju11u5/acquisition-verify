# 跨平台传感器采集诊断与验收 Skill

#嘉立创EDA AI生态热身赛

把嘉立创原理图、主控配置和原始采样数据放进同一份报告。发现串路、误差、低速或缺帧时，结果会指出具体通道、原理图位号、指标和证据。支持用同一份输入和阈值比较换主控前后的效果。F103 可从跨通道扫参选出采样顺序和每路采样时间，并生成可编译的配置头。

本作品为 AI Agent 赛道的 Skill，项目在 2026-12-09 新建。参赛立项目标及分解见 [验收表](docs/acceptance.md)。所有测试材料均为本项目新建。

## 下载

- [完整体验包 ZIP](https://github.com/Ju11u5/acquisition-verify/releases/download/v0.1.0/Acquisition-Verify-v0.1.0-quickstart.zip) 包含 Skill、嘉立创工程、源码、可运行样例和离线报告。解压后从 `开始使用.md` 或 `reports/index.html` 进入。
- [Skill 安装包 ZIP](https://github.com/Ju11u5/acquisition-verify/releases/download/v0.1.0/Acquisition-Verify-v0.1.0-skill.zip) 用于把 Skill 安装到自己的 Agent 项目中。

## 快速复现

安装 Python 3.10+，在仓库根目录运行：

```bash
python examples/run_examples.py
python -m unittest discover -s tests -v
```

打开 `reports/index.html`，可进入每例的 HTML 和 JSON 报告。在无硬件或无 EDA 客户端的机器上，可以用仓库中的真实 ENET 和公开的模型数据复跑全部案例。原理图来自真实嘉立创 CLI，样例采样数据为明确标记的模型或故障注入。

## 案例与预期

| 案例 | 输入变化 | 预期 |
|---|---|---|
| F103 原始配置 | 固定扫描顺序，三路均为最短采样时间 | 最大误差超限，退出 1 |
| F103 方案 | 两组已知电压条件下的跨通道扫参 | 找到可行周期和顺序，退出 0 |
| F103 独立复验 | 用第三组独立电压比较原配置和改后配置 | 误差降低且有效率满足 98 Hz 下限，退出 0 |
| RP2040 异常 | 缺整帧并混淆 A/B 的数值 | 检出帧和序号缺口，提出接线或标签复核提示，退出 1 |
| ESP32-S3 异常 | 有效率降到 80 Hz 且 C 饱和 | 检出低速和误差超限，退出 1 |
| ADS1115 | 有符号原始码和 4.096 V 满量程 | 标度符合预期，退出 0 |
| 同前端换主控 | F103 与 RP2040 使用同一刺激、连线和限值 | 生成逐通道对照，退出 0 |

脚本会验证各案例退出码、关键发现及 F103 修改前后数据。单例也可独立运行：

```bash
python acquisition-verify/scripts/acq.py diagnose --case reports/inputs/rp-fault.json --capture reports/inputs/rp-fault.csv --enet examples/design/front-end.enet --out reports/rp-check
```

## 安装 Skill

把本仓库的 `acquisition-verify/` 文件夹复制到 Agent 的项目技能目录。内层须直接包含 `SKILL.md` 和 `scripts/`。

| 宿主 | 项目内位置 |
|---|---|
| Codex | `.agents/skills/acquisition-verify/` |
| Claude Code | `.claude/skills/acquisition-verify/` |
| Qwen Code | `.qwen/skills/acquisition-verify/` |

把嘉立创网表、ADC 配置和采样 CSV 交给 Agent。可以问「这块 Pico 的读数像是串路，还有几个点跳变。用 acquisition-verify 判断我该先查接线、采样周期还是量程，指出还需要哪些测量数据。」Skill 指引模型核对证据、选择检查并解读报告。Python 计算指标并保留可复算的结果。[Agent Skills 标准](https://agentskills.io/specification) · [模型验证记录](docs/compatibility.md)

## 工程和固件

原理图、CLI 原生网表和导出校验在 [examples/design](examples/design/)。共用前端为每路串联电阻及对地电容。J2 的三个通道可以接到三种开发板的对应 ADC 引脚。也可以接到由 Pico 控制的 ADS1115 低速外置转换器。

[台架复验方法](docs/bench.md) 包含引脚、固件构建、串口采集命令、可重复的刺激和验收条件。[数据契约](acquisition-verify/references/inputs.md) 说明所有输入字段。[优化说明](acquisition-verify/references/planning.md) 说明求解约束、复验和证据边界。

## 演示和运行记录

- [双模型排查演示 MP4](https://github.com/Ju11u5/acquisition-verify/releases/download/v0.1.0/Acquisition-Verify-v0.1.0-agent-triage-cn.mp4) 从 Pico 采样异常出发，回放 OpenAI 和 DeepSeek 如何发现缺失参考值、选择检查、指出复核引脚。视频含普通话旁白和画内字幕。[原始运行记录与复现命令](docs/agent-triage.md)
- [项目演示视频和下载](https://github.com/Ju11u5/acquisition-verify/releases/tag/v0.1.0) 包含七个用例、F103 模型前后复验及 STM32 实板内部参考采集记录。

## 当前验证范围

真实 EDA CLI 网表和工程已导出。F103 基线及生成配置、Pico/RP2040 内置 ADC、Pico + ADS1115、ESP32-S3 各目标已编译。STM32 实板回传 120 帧内部参考采样，读回校验确认 Flash 内容一致。OpenAI 与 DeepSeek 的模型在同一组样例上各通过 3 份报告和 9 项解读字段的核验。外部三路的绝对精度和其他主控的实板测试仍待复验。查看 [构建记录](examples/evidence/firmware-builds.json)、[兼容性记录](docs/compatibility.md)。

活动来源：[嘉立创 EDA AI 生态热身赛](https://oshwhub.com/activities/ai-hardware-tool-ecosystem)。
