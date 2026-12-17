# 把一次研究交给另一个 Agent

给接手者仓库目录或项目压缩包，再给下列三种材料之一。接手者需要能运行本地命令。所有相对路径从仓库根目录解析，任务包内的文件引用从 `pack.json` 所在目录解析。

| 你提供什么 | Agent 从哪里开始 | 能得到什么 |
|---|---|---|
| 一个研究领域，可附目标、比较条件与资料 | `./ra survey "handwritten digit recognition"`。换成对应英文短语 | arXiv 标题、摘要和来源。接手者核实代码、许可、判定标准与复现条件，再准备实验 |
| 已能运行的 v2 任务包，连同引用的资源 | [自动任务单](../examples/agent/local.json)或[半自动任务单](../examples/agent/review.json)，将 pack 改为目标文件 | 实测记录、研究问题、独立 pilot、冻结对照和报告 |
| 已有研究目录 | `./ra status runs/研究名`，再用 `./ra verify runs/研究名` | 研究进度、预算、证据文件和下一步。跨机器复核需完整研究目录，继续执行还需相同运行时和原资源路径 |

**可复制给 Agent 的委托**

> 进入 DIY Research Flow 仓库，阅读 AGENTS.md 和 docs/agent.md。领域为【领域】，目标为【希望比较的行为或指标】，现有材料为【资料路径、任务包路径或研究目录】。优先接手已有研究。只有领域时先列出可复现的基线、基准、优化器和排除理由，能准备好任务包再运行。使用本地引擎，按任务包预算运行，模式为【semi 或 auto】。需要人工决定时返回当前关口、候选和依据。交付研究目录、复核状态、核心差异、反例、缺测和局限。示例仅用于验证接入。

**首次使用**

在 macOS 或 Linux 上使用 Python 3.11 至 3.13，推荐 3.12。首次安装会创建仓库内的 `.venv`，通过 pip 安装依赖并校验示例配置。若 Python 不在 PATH，可运行 `RA_PYTHON=/path/to/python3.12 ./ra setup`。若压缩包解压后丢失执行权限，用 `sh ra` 代替 `./ra`。已有环境时直接从 `./ra check` 开始。

```bash
./ra setup
./ra check
./ra demo
./ra check examples/agent/local.json
./ra run examples/agent/local.json
```

`check` 在本地核查任务单、v2 结构、运行资源、镜像路径和所需配置。它不启动研究、不打开分区镜像内容，也不探测外部 API。镜像内容和摘要在对应分区实际启用时检查。无参数的 `./ra` 等价于 `./ra check`。`demo` 只做中性校准，预期得到 `calibrated` 和 `verified: true`。最后一条命令实际运行 [Optdigits 示例](../examples/optical/README.md)，预期 1,032 次本地执行，最终返回 `complete` 和已复核的文件路径。

**需要配置哪些 API**

| 用途 | 服务及数据 | 凭据 |
|---|---|---|
| 预检、本地自检、本地完整研究、查看、复核 | 本机执行，安装依赖需访问 pip 源或本地 wheel 目录 | 无 |
| `survey` 默认的 `metadata` | arXiv API，发送检索词，读取公开论文摘要 | 无，需要网络 |
| `survey` 指定 `claude` | arXiv 检索后由 CodeRelay 上的 Claude 筛选非空摘要列表 | `CODERELAY_2_API_KEY` |
| `study` 指定 `claude` | CodeRelay 接收候选信息和受限的 dev 失败轨迹，模型选择已登记干预 | 同一个 Key |
| 可选 `model.provider=claude_digit` | 用上述模型识别手写数字，发送对应轮次的像素，包括正式评测轮次。须选 claude 引擎 | 同一个 Key，按实际分类调用另计 |

模型固定为 `claude-opus-5-5`，SDK 地址固定为 `https://coderelay.cn`。本地、GEPA 和 GRASP 示例无需单独配置模型服务。无需 OpenAI、DeepSeek 或 GitHub API Key。只在研究者已选择付费运行且允许相应数据发送时使用 Claude。

本机优先从环境变量 `CODERELAY_2_API_KEY` 读取，否则读取 `FLOW_PROVIDERS` 指定的文件，未指定时沿用 `~/.config/issta-agent-reliability/providers.env`。可按 [配置模板](../.env.example) 在仓库外创建私有文件，只需填 `CODERELAY_2_API_KEY`。可选的 `CODERELAY_2_BASE_URL` 仅用于校验。项目不自动加载仓库内的 `.env`。密钥由运行环境提供，避免粘贴到委托、任务包、命令行参数和对话中。

```bash
export FLOW_PROVIDERS="$HOME/.config/diy-research-flow/providers.env"
./ra check examples/agent/claude.json
```

预检只显示配置是否存在，`connection_tested: false` 表明未验证套餐和额度。`missing_api` 时先处理环境变量或文件配置。`.venv/bin/python -m flow doctor` 会真实计费。底层 `python -m flow survey` 和旧版文本研究的默认引擎是 Claude。新入口的默认值见下表。

**任务单和任务包**

最小任务单是 `{"task":"study","pack":"examples/optical/pack.json"}`，默认半自动。只有检索词时可以用 `{"task":"survey","topic":"handwritten digit recognition"}`。将其保存为 JSON，再依次调用 `./ra check 文件名` 和 `./ra run 文件名`。可以用 `./ra schema` 与 `./ra pack-schema` 获取对应的 JSON Schema。

| 任务单字段 | 适用场景 | 填法 |
|---|---|---|
| task | 必填 | `survey` 或 `study` |
| name | 可选 | 新目录名，默认自动生成。以英文字母或数字开头，最多 64 位，可含点、下划线和连字符。已存在的名称会被拒绝 |
| topic、limit | survey | 英文短语必填，数量 1 至 30，默认 12。[示例](../examples/agent/survey.json) |
| pack | study | 必填，指向 v2 JSON 文件。操作旧版文本任务见 [README](../README.md) |
| engine | 可选 | 调研默认 `metadata`，研究默认 `local`。研究可用 `offline` 仅校准，两种任务均可显式选 `claude` |
| mode | study | `semi` 默认，在三个关口停下。经委托可选 `auto` 连续运行 |
| rounds、max_calls | study | 每条优化路径默认最多两轮。max_calls 限制 episode 和 SDK 提案尝试的合计，默认任务包的 episodes 加 8 |

任务单决定这次怎么运行。研究内容在 [v2 任务包](../examples/optical/pack.json) 中定义，包括领域和任务族、可复现起点、基准和程序判据、干预及正负探针、优化器、种子和预算。每个基准默认至少需要 dev 4 题、validation 3 题、pilot 3 题、test 10 题，每题至少 3 个配对种子。四项额度为 agent_tokens、optimizer_tokens、wall_s 和 episodes，按启动前预留计数。具体适配接口与限制见[多轮评测指南](episodes.md)。

**从调研到实验**

1. 调研目录返回 `literature.json` 和 `survey.md`。Claude 完成筛选时另有 `candidates.json`。外层 Agent 记录每个候选的来源、版本、许可、可用性和纳入理由。找到多个有代表性的起点后，给它们统一任务目标、评测协议和预算。当前命令只做初筛，无法自动安装或复现论文项目。
2. 用已核实的资料准备任务包和资源。当前 v2 支持本地封闭的 JavaScript 适配器、模型与程序判据。缺资源时交付候选表和明确缺口。已有任务包时直接运行。自检后按起点和优化器分别用开发集失败提案，验证集只选版。只从登记过的干预中选择。
3. 结合失败轨迹、跨起点共性和退步案例解释结果。当前程序固定检验单个改动能否在各起点上均带来正收益。先冻结问题和判据，再用独立 pilot 挑战它。冻结系统后在留出集比较原版、候选、移除改动的版本和重复运行。保留负结果，避免按留出成绩回选。
4. 报告中引用实际文件。说明题数与重复次数、配对差异和区间、修复与退步、未测到和竞争解释。若全体满分或预测没有变化，人工标记证据局限。当前 `complete` 只说明流程完成且没有缺测。

**接手运行中的研究**

成功调用的 stdout 是一个 JSON 对象，进度写 stderr。读取 `study` 或 `folder` 作为本次输出目录，读取 `artifacts` 获取已有证据路径。保留该目录和原始资源。调研与正式实验各用一个新目录。以下示例将 `runs/example-id` 换成上次返回的研究目录。

```bash
./ra status runs/example-id
./ra verify runs/example-id
```

| 返回值 | 下一步 |
|---|---|
| `ready` | 预检通过后按同一任务单运行。若已有 study 字段，先复核已建目录 |
| `surveyed` | 检查 papers 数和来源。为零时调整英文检索词，否则核实并准备研究任务包 |
| `waiting` | 向研究者展示 gate 和同名 JSON。scope 确认范围，question 确认研究问题，design 确认最终设计。由研究者运行 `.venv/bin/python -m flow approve runs/example-id scope`，最后一个参数以实际 gate 为准。批准会继续运行 |
| `running`、`paused` | 先看进程和错误。已有写入者时等待。复核后用 `./ra resume runs/example-id` 恢复。若预算用尽，仅在获准的范围内按[额度说明](episodes.md)增加对应上限。恢复会沿用原引擎 |
| `calibrated`、`invalid` | 阅读 calibration.json。通过自检后用新目录做完整研究，失败先查仪器 |
| `complete`、`insufficient`、`stopped` | 已关闭。读取已有报告、缺测原因或停止记录。避免修改目录重选结果 |

`status` 只查状态，`verified: false` 表示本次查询未做完整重放。研究运行和恢复返回时会调用 verify。它也能验证暂停中的记录。退出码 0 可能表示等待人工确认，务必检查 status。任务单非法、缺密钥、自检失败、预算中断等情形返回非零。配置问题查 `issues` 或 `error`，有 `study` 时保留路径。

**建议的交付格式**

```text
领域与研究目标
比较范围、排除原因与预算
状态、复核结果、研究目录和待确认关口
研究问题、竞争解释与 pilot 判定
冻结系统、配对提升区间、修复、退步、未测到、消融和重跑
证据文件路径、局限和仍缺的证据
```
