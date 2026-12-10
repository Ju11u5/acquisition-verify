# 兼容性验证

## 工程与硬件

| 目标 | 已完成的验证 |
|---|---|
| 嘉立创 | 国版 4.1.117.3627a1cf，从真实编辑器导出网表与工程。 |
| STM32F103 | 基线和优化版编译，模型前后对照。实板采集内部参考 VREFINT。 |
| ESP32-S3 | ESP-IDF v5.5 编译，回放掉速与饱和。 |
| RP2040 | Pico SDK 2.2.0 编译，回放缺帧与通道异常。 |
| Pico + ADS1115 | Pico SDK 2.2.0 编译，核对参考数据与编码标度。 |

各目标的外部电压精度仍待实测。参见 [构建和台架方法](bench.md)。

## 模型实测

同一 Skill `0.1.0`、同一份嘉立创网表和同一套三个场景。模型根据 `SKILL.md` 选择操作和输入，Python 只执行评估集允许的 CLI 调用。模型再根据实际报告解读结果。校验器逐项比对三个完整 JSON 报告、HTML 产物及九个解读字段。

| 厂商与模型标识 | 宿主版本 | 测试路径 | 结果 |
|---|---|---|---|
| OpenAI `gpt-6-astra` | Codex CLI `0.163.0` | 结构化交接 | [3/3 报告，9/9 字段](../examples/evidence/models/openai/run.json) |
| DeepSeek `deepseek-official / deepseek-flash` | DSH `0.2.1-rc.2` | 结构化交接 | [3/3 报告，9/9 字段](../examples/evidence/models/deepseek/run.json) |

F103 案例期望原配置阻断、修改后通过，最大误差约 149.84 → 4.02 mV，每路仍为 100 Hz。RP2040 期望阻断，报告包含帧缺失、全局样本序号缺口和 A/B 映射提示。ADS1115 期望通过，来源为模型参考数据。

另有一个从异常现象和文件出发的 Pico 排查。两家模型都主动在回放中获取缺失的 B 路参考值，再执行 `diagnose`，并指出 J2 端子与 ADC 引脚的复核位置。[开放式排查验证](agent-triage.md)

在本机的嵌套运行中，Codex 的直接终端调用受 Windows 策略限制，DSH 直接终端调用遇到目录 ACL `Win32 5`。以上两行记录结构化交接的实测。Claude Code、Qwen Code 提供标准 Skill 安装路径，未做带模型的验收。参考 [Agent Skills 标准](https://agentskills.io/specification)、[Claude Code](https://code.claude.com/docs/en/skills)、[Qwen Code](https://qwenlm.github.io/qwen-code-docs/en/users/features/skills/)。

## 复现模型验证

需要 Python 3.10+、对应的已登录 Agent，且当前宿主可访问对应模型。以下为 Windows PowerShell。目录 `proof-openai` 应为空缺路径。

```powershell
python examples/run_examples.py
python evals/prepare.py --source-replay reports --out proof-openai
python evals/handoff.py plan-prompt proof-openai
$Proof = (Resolve-Path proof-openai).Path
Get-Content -Raw -Encoding utf8 "$Proof/plan-prompt.txt" | codex -a never exec --sandbox read-only --ignore-user-config --ephemeral --skip-git-repo-check --model gpt-6-astra --cd $Proof --output-schema "$Proof/plan.schema.json" -o "$Proof/plan.json" -
python evals/handoff.py execute proof-openai
python evals/verify.py --workspace proof-openai --reference-replay reports
python evals/handoff.py review-prompt proof-openai
Get-Content -Raw -Encoding utf8 "$Proof/review-prompt.txt" | codex -a never exec --sandbox read-only --ignore-user-config --ephemeral --skip-git-repo-check --model gpt-6-astra --cd $Proof --output-schema "$Proof/review.schema.json" -o "$Proof/review.json" -
python evals/handoff.py check-review proof-openai --reference reports
```

复现 DeepSeek 时把工作目录改为 `proof-deepseek`，并以如下命令替换对应的两次 Codex 调用。DSH 的 `headless` 配置需选用记录中的模型。此脚本把相同的提示词和 JSON Schema 发给 DSH，保存模型输出。

```powershell
python evals/dsh_turn.py plan proof-deepseek
python evals/dsh_turn.py review proof-deepseek
```

参考 [Agent Skills 标准](https://agentskills.io/specification)、[Claude Code](https://code.claude.com/docs/en/skills)、[Qwen Code](https://qwenlm.github.io/qwen-code-docs/en/users/features/skills/)。
