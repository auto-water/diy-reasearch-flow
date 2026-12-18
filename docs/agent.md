# 把研究交给任意 Agent

给接手者仓库、研究领域和可用资源的说明。领域是唯一必填项。目标指标、预算上限、机器权限、已有项目和不希望使用的方法都可选。委托文本见 [README](../README.md#直接委托)，行为约定见 [AGENTS.md](../AGENTS.md)。Claude Code 通过 [CLAUDE.md](../CLAUDE.md) 读取同一套约定。

## 1. 调研领先的开源项目

从仓库根目录执行。空白机器使用 Python 3.9+ 标准库。路径相对仓库根目录，后续将 `runs/selection` 换成实际工作区。新领域用新目录。已有目录先查看 `./ra status 工作区`，避免覆盖。

```bash
./ra init "研究领域" --name selection
```

`./ra` 和 `./ra check` 返回当前入口指引。`init` 创建空清单并返回字段名。由接手的 Agent 实际检索，可自行选择检索工具、语言、来源和轮数。即便已有用户指定的候选或任务包，也要查证在该领域的位置、同类项目与可运行条件。无需凑满固定数量。

- **baseline**。从最新官方榜单、论文实验、近期独立采用情况反查开源实现。核实官方归属、提交或版本、推理入口、依赖和权重。写明领先依据的时间、赛道、底模、预算、是否使用额外数据。若条件不同，分组或剔除，避免直接排名。
- **benchmark**。从多个有代表性的工作交叉核实使用情况。确认官方仓库、数据发布、可用划分、许可、评分器、复现说明和访问要求。区分公开题目、隐藏评分和受限资源。无法获得的材料如实列入缺口。
- **比较计划**。说明哪些组合可比较，怎样控制底模、推理和优化预算，选用什么官方指标和数据划分。列出硬件、软件、预计费用、外部依赖和仍待验证的前提。标注上游报告和本机环境信息，首次调研不宣称已复现。

可选命令 `./ra survey "英文短语" --workspace runs/selection --limit 12` 在 `sources/` 中保存独立的 arXiv 检索记录。每次 1–30 条。不带工作区时自动创建一个。结果只作线索，继续核查官方材料。无结果、接口不可用时换检索词或直接查其他来源。无可靠来源时交付缺口，不能填造清单。

## 2. 让用户看到并决定

编辑 `selection.json`。顶层保留 `domain`，填写 `comparison`，在 `exclusions` 说明其他候选和排除原因。详细笔记可另存 Markdown。两个列表 `baselines`、`benchmarks` 各至少一个真实开源项目。每项包含以下字符串。

| 字段 | 要写的依据 |
|---|---|
| `id`、`name` | 组内唯一短 ID 和官方名称。ID 以字母或数字开头，最多 64 个字符，可含点、下划线和连字符 |
| `source`、`revision` | 官方仓库或数据发布页的公开 URL，以及可定位的提交、版本或数据快照 |
| `license` | 经核实的代码、数据和权重许可及相关约束 |
| `evidence`、`why` | 榜单、论文或采用证据 URL，以及领先依据、可比性和选择理由。多条来源可在理由中补充 |
| `entry` | 官方文档中的实际运行入口。基准写明取数和评分方式 |
| `environment` | 依赖与硬件、权限、预算及当前可用和缺失的条件 |

```bash
./ra review runs/selection
```

展示返回的 `prompt` 或完整的 `review.md`，给出你的推荐和备选。在 `waiting / selection` **停止并等待用户**。不能自行照抄确认语，不能把“开始调研”、沉默、自动模式或旧确认当成本版批准。不要提前拉取实验代码和数据、安装环境、实现适配器、跑分和调参。用户修改选型就修订清单、重新送审。相同内容重复 review 保留当前版本，变更后需新确认。

用户可亲自在终端执行 `./ra confirm runs/selection`，或在对话里明确回复 `review.md` 展示的当版确认语。只有确实收到该原话才可用 `./ra confirm runs/selection --reply "用户实际回复的原文"` 转录。记录动作本身不启动实验。这个版本号用于防止误用旧决定。它无法鉴别回复者身份，尤其不能以工具能写文件为由代替用户作决定。

## 3. 在确认范围内自主开展研究

看到 `confirmed` 后，根据[复现交接清单](reproduction.md)在真实环境复现，再选优化器和实验路径。默认由外层 Agent 使用各项目的原生工具。不要求统一 SDK、语言、任务包、优化器列表或固定研究问题。允许为接入写薄适配器、日志解析器和新方法。**严禁自造或生成样例、答案和原版 baseline**，不得用代理规则模拟官方项目。更换原版、版本、数据集或比较条件时重新提请确认。在原计划内处理依赖、重试、分析和设计变体无需反复请示。

工作区的 `./ra status` 查看当前版本，`./ra verify` 和 `./ra resume` 还会核对已登记的文件。`research_required` 表示缺调研或清单已变，`waiting` 表示等用户选型，`confirmed` 表示可以在授权范围内推进。上述命令不会启动原生项目。输出为一个 JSON 对象，进度写入 stderr。退出码 0 也可能在等用户，必须检查 `status` 和 `next`。

## 4. 需要哪些 API

| 场景 | 配置 |
|---|---|
| 工作区管理、选型、证据索引 | 无需网络、付费 API 或 SDK。外层 Agent 查证资料需要可访问的来源 |
| 可选的 `./ra survey` | 通过 arXiv API 发送检索词，读取公开摘要，无需密钥 |
| 上游原生环境 | 以项目真实要求为准。确认前列出需要的服务、变量名、费用和待授权事项，确认后按授权配置 |
| 可选本地评测器 | `local`、`offline` 无需付费 API，安装依赖需要 pip 源或本地 wheel |
| 显式选择 `claude` 的任务单 | CodeRelay 的 `claude-opus-5-5`。调研只筛选已取得的摘要，评测提案使用开发失败证据。仅在用户已授权费用和数据外发时使用 |

CodeRelay 从环境变量 `CODERELAY_2_API_KEY` 或 `FLOW_PROVIDERS` 指向的仓库外私有文件读取，默认文件为 `~/.config/issta-agent-reliability/providers.env`。见[配置模板](../.env.example)。地址固定为 `https://coderelay.cn`。不需要向工作区提供其他服务的 Key。密钥不能写入对话、命令行参数、清单、任务包或日志。`check` 只检验配置存在性，`connection_tested: false` 表示没有发送请求。`python -m flow doctor` 发送真实付费请求。

## 可选的兼容评测器

只有在已确认项目确实符合协议时使用。运行 `./ra setup` 创建 Python 3.11–3.13 的独立环境，也可设置 `RA_PYTHON`。从 [semi](../examples/agent/review.json)、[auto](../examples/agent/local.json) 或 [Claude](../examples/agent/claude.json) 任务单复制并修改真实路径。这些文件只描述运行方式。运行前检查选型和上游证据。任务包内引用相对包文件目录。用 `./ra schema` 和 `./ra pack-schema` 查看格式。

```bash
./ra check 请求.json
./ra run 请求.json
./ra status 研究目录
./ra verify 研究目录
```

`task=study` 需要 `workspace` 和 `pack`，默认 `engine=local`、`mode=semi`、`rounds=2`。可指定未占用的 `name` 和 `max_calls`。预检会核对清单、资源和镜像路径，不打开留出镜像。只有 `ready` 才能运行。`task=survey` 接受 `topic`、`limit` 和可选引擎，默认 `metadata`。仅调研可在确认前进行。

- `semi` 在 scope、question、design 另设人工决定。展示 gate 和同名文件，研究者可执行 `.venv/bin/python -m flow approve 研究目录 关口` 继续。`auto` 仅自动处理这些后续关口。
- 恢复前检查 `status`、`verify`、进程和预算。对已确认的暂停研究使用 `./ra resume 研究目录`。旧版无选型记录的研究可查看和复核。保留完整的原目录与当时的资源和工作区。
- `calibrated` 表示完成校准，`invalid` 查校准失败，`insufficient` 查缺测，`complete` 表示该评测流程结束。不能直接据此推断复现成功或假设成立。参见 [v2 多轮评测](episodes.md) 和 [v1 文本评测](text.md)。
