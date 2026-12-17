# DIY Research Flow

个人用单轮研究工具。一次研究对应一个目录。程序负责执行、打分、冻结、恢复和复核，各次研究互相独立。可使用本地流程，也可显式启用 Claude Agent SDK 和 CodeRelay 的 `claude-opus-5-5`。

**交给其他 Agent 时，先让它读 [AGENTS.md](AGENTS.md)，再用根目录的 [ra](ra) 运行。** [交接指南](docs/agent.md) 包含可复制的委托、所需字段、API 配置和输出约定。

首次使用在仓库根目录运行下列命令。已有可用的 `.venv` 时可跳过安装。安装通过 pip 获取依赖，后两步在本机完成，均无需模型密钥。

```bash
./ra setup
./ra demo
./ra run examples/agent/local.json
```

| 手里的材料 | 入口 | 产物 |
|---|---|---|
| 只有领域 | `./ra survey "handwritten digit recognition"`，替换为英文检索词 | arXiv 元数据和初筛报告。外层 Agent 核实候选并准备任务包 |
| 已有 v2 任务包 | 复制 [任务单](examples/agent/review.json)，改 `pack`，依次执行 `./ra check 请求.json` 和 `./ra run 请求.json` | 研究目录、审批点或经过复核的报告 |
| 已有研究目录 | `./ra status runs/研究名` 和 `./ra verify runs/研究名` | 当前进度、复核结果和下一步 |

本地完整研究用 `local`，仅校准用 `offline`。文献元数据用 `metadata`，需要联网。仅显式启用 `claude` 需要 `CODERELAY_2_API_KEY`，可用 `./ra check examples/agent/claude.json` 检查配置，不发送模型请求。新入口的运行结果是 JSON，包含 `status` 和 `next`。

## 直接使用 Python 命令

使用 macOS 或 Linux，Python 3.11 至 3.13。当前在 macOS arm64 和 Python 3.12 验证。以下命令都在仓库根目录执行。已创建环境时可直接使用 `.venv/bin/python`。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### 多轮环境评测（v2）

推荐从[手写数字任务包](examples/optical/README.md)开始。两条命令分别运行中性自检和完整本地研究，都不调用付费服务。每条 `run` 命令使用新目录。

```bash
.venv/bin/python -m flow run runs/neutral --engine offline --pack examples/optical/pack.json
.venv/bin/python -m flow run runs/digits --engine local --mode auto --pack examples/optical/pack.json
.venv/bin/python -m flow verify runs/digits
```

查看 `runs/digits/report.md`。示例用固定版本的 PocketFlow 运行本地单智能体、协作流程和搭配微调权重的单智能体，按同一题和同一种子比较。可检查分阶段得分、未测到、消融及重复运行。实际测量覆盖本地 JavaScript 适配器和 UCI 数据。真实远程机器与论文系统的复现仍需要各自的独立验证。

含 `"schema_version": 2` 的包自动选择多轮评测，默认引擎为 `local`，默认模式为 `semi`。新版 `offline` 仅运行中性自检。手动确认沿用下面的三个关口。输入契约、插件、凭据、预算和隔离范围见[多轮评测指南](docs/episodes.md)。

### 旧版文本任务（v1）

不传 `--pack` 时仍用原来的文本示例。以下文字中关于 60 秒执行器、精确匹配和两项额度的说明均适用于 v1。

```bash
.venv/bin/python -m flow run runs/example --mode auto --engine offline
.venv/bin/python -m flow verify runs/example
.venv/bin/python -m flow predict runs/example " Warehouse   39 "
```

内置数据是 [26 个手写标签](examples/labels.json)，含两个规则执行器。离线模式不调用模型。查看 `runs/example/report.md`，会看到逐个起点的干预效果、研究问题、验证结果、组合和移除单个改动的对照。

## 接通 Opus

SDK 使用 Claude 套餐。通过环境变量 `CODERELAY_2_API_KEY` 传入密钥，或由 `FLOW_PROVIDERS` 指向仓库外的配置文件。默认沿用 `~/.config/issta-agent-reliability/providers.env`。固定服务地址为 `https://coderelay.cn`。详见[配置样例](.env.example)和[交接指南](docs/agent.md)。下面是付费的底层 CLI 示例。

```bash
.venv/bin/python -m flow doctor
.venv/bin/python -m flow run runs/opus1 --mode auto --engine claude
```

`doctor` 发送一次真实请求。v1 默认研究模式为 `semi`，默认引擎为 `claude`。每次决策是独立的 SDK 会话，不开放工具，拒绝返回其他模型名的响应。v1 决策模型会看到任务说明、候选描述、部分开发集错误和轨迹、验证集汇总、pilot 结果。v2 的提案模型只接收候选信息和开发阶段的失败证据。请只使用可交给该模型服务处理的数据。冻结测试样本不交给提案模型。

## 半自动

每条批准命令都会继续运行至下一次确认。可以直接批准，也可以用 `--change` 调整指定字段。确认的版本在 `state.json` 的 `approvals` 中保留。原始提案另存为三个同名 JSON 文件。

```bash
.venv/bin/python -m flow run runs/review --engine offline --mode semi
.venv/bin/python -m flow approve runs/review scope
.venv/bin/python -m flow approve runs/review question --note '优先检查相同样本引入的相关性'
.venv/bin/python -m flow approve runs/review design
.venv/bin/python -m flow status runs/review
```

| 确认点 | 已产生的证据 | 此时能改什么 |
|---|---|---|
| scope | 候选范围和理由 | `agents`、`reason`。例如在批准命令后增加 `--change '{"agents":["edge"],"reason":"只检查一个起点"}'` |
| question | analysis.json 和搜索轨迹 | `rq`、`explanation`、`alternative`。保持干预和判定标准一致 |
| design | pilot.json 和拟合成版本 | `agent`、`append`、`reason`。追加列表要有实测来源，可以留空 |

可用 `python -m flow stop runs/review --note "终止原因"` 关闭等待中的研究。正在运行时可先按 Ctrl+C 暂停。命令行的 `python` 指当前虚拟环境的解释器。

## 文献检索和 v1 文本适配

```bash
.venv/bin/python -m flow survey runs/literature "text normalization" --limit 5
.venv/bin/python -m flow run runs/other --pack my-domain.json --runner ./my-runner --mode semi
```

`survey` 使用英文精确短语查询 arXiv，默认一次模型筛选。加 `--engine metadata` 只下载元数据。相同目录重复运行将复用 `literature.json` 和已生成的候选，换检索词或样本量请用新目录。模型筛选验证引用的论文编号，名称和适用性还需要核实。论文清单和可执行实验分开，工具不会把摘要里的成绩当成本地结果，也不会自行安装论文仓库。

用示例 JSON 定义任务包。每个 Agent 记录来源、初始动作列表，可选 `unavailable` 说明不能复现的原因。没有数量配额。基准至少有 4 个 dev 样本，validation、pilot、test 各至少 1 个。同一原始输入不能跨分区。按样本计算精确匹配，各基准合并后按题数加权。样本量只满足程序运行条件。正式研究需要独立设计样本量、抽样和不确定性分析。

内置执行器只支持 [spec.py](flow/spec.py) 中的字符串变换。对真实 Agent，请提供可信的本地可执行文件。每次调用在标准输入读取一条 JSON，标准输出写一条记录。程序核查返回的 `loaded` 与要求完全相同。外部脚本要从真实执行中确认加载，单纯回显不能证明生效。

```json
{"agent":"edge","input":" x ","edits":["trim","upper"]}
```

```json
{"output":"X","loaded":["trim","upper"],"trace":[{"edit":"trim","changed":true},{"edit":"upper","changed":true}]}
```

程序只把 PATH 传给执行器，不会将模型密钥放进请求。外部程序与研究目录处于同一台机器，有当前用户的文件访问权限。接入其他项目时由适配器负责独立环境、资源和外部账单。单次进程等待 60 秒。执行失败、不可用和答错分别记录。未成功加载候选的路径不进入性能统计。

## v1 预算与恢复

```bash
.venv/bin/python -m flow resume runs/opus1 --max-calls 10 --max-evals 3000
.venv/bin/python -m unittest -v
```

- 默认搜索两轮，每轮每条路径至多一个外部提案。默认最多预留 8 个 SDK 决策会话和 2000 次执行器调用。开始调用前记账，失败和中断不回退。SDK 自身的网络重试不能视为零成本。调用次数限制不等同于费用上限。doctor 与 survey 单独计费。
- 原子写入，单写者锁定。已完成的决策、候选试验和评测批次都按文件复用。中途终止的批次从头再跑，旧的消耗仍计入。外部运行器变更需另开目录。结果文件由摘要校验，不能防止同时篡改本地状态和结果。
- `state.json` 保存预算、决策、批准与事件。原始输入见 `pack.json`，开发和验证记录见 `search/` 与 `trials/`，问题和独立验证见 `question.json` 与 `pilot.json`，最终配置和结果见 `frozen.json` 与 `results.json`。
- `verify` 复核已完成的产物和原始预测，不能替代独立复现实验。完成后再尝试其他方案应使用新目录及新的留出数据。目录位于 `runs/` 时默认被 Git 忽略。

## v1 研究范围

首版把研究问题限定为单个已测试改动能否给每个符合条件的起点带来净修复。系统可以给出反例和负结果。GEPA 和 GRASP 接受统一的外部提案，保留各自的选择流程，内部反馈使用相同的精确匹配。VeRO 负责原版及候选的独立评分。论文级成本对照、跨环境评估和通用代码合成不在当前示例的验证范围内。研究记录用于下一步设计论文实验。
