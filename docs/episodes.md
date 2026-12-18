# 可选的 v2 本地多轮评测器

先完成 [上游调研和用户确认](agent.md)，并在真实环境中核对原版。只有协议本来兼容本地多轮执行时才考虑这个工具。若实现需原生 Python、外部服务或不同的任务定义，直接按[上游复现指南](reproduction.md)运行。严禁为了适配评测器另造基线、任务或答案。

## 已确认的兼容任务包

在下列命令中替换工作区、真实任务包和输出目录。`--workspace` 指向用户确认过的研究范围。研究目录必须是新目录。仓库内的回归夹具不可用于研究。

```bash
./ra setup
.venv/bin/python -m flow run runs/study --workspace runs/selection --pack runs/selection/pack.json --mode semi --engine local
.venv/bin/python -m flow status runs/study
.venv/bin/python -m flow verify runs/study
```

- `offline` 对每个本地起点和基准运行原版及每个单项干预的中性对照，只写校准结果。触发干预、动作变化或执行失败会给出 `invalid` 并以非零状态退出。校验通过显示 `calibrated`。自检不打开正式分区。
- `local` 默认运行完整研究，先校准再测量。默认 `semi` 模式在范围、问题、设计三个关口等待人工决定。批准和修改见[兼容评测器说明](agent.md#可选的兼容评测器)。`auto` 只自动处理后续关口，选型始终由用户确认。
- `claude` 显式启用付费服务。每条优化路径每轮最多一次 SDK 提案，从已经登记的干预中选择。模型只得到任务族、起点 ID、可选 ID、提示标签、优化器提名和有限的开发集失败证据。失败轨迹可能含输入，请确认可交给服务商处理。模型不负责打分、选版或终止判定。
- `verify` 检查已有记录的一致性，可以在暂停时运行。研究是否成功应同时查看 `status` 和 `calibration.json`。即使记录完整，校准也可能失败。已有研究完成后换用新目录和新的独立留出任务。

## 任务包

以 `./ra pack-schema` 和 [EpisodePack](../flow/episodes/spec.py) 为准。`domain`、每个基线和基准的 `id` 和 `source` 需与确认清单一致。原始版本、协议、任务来源仍须逐项检查。在包目录内提供 UTF-8 资源，允许 .js、.json、.md 和 .txt，单个文件不超过 8 MB。适配方需要核实数据、许可、任务定义与可复现性。目标、判定程序、协议、来源、许可、`license_checked: true`、`reproducible: true` 缺一不可。只提供镜像的题库应待上述条件满足后再加入。声明由适配方负责，程序无法代为判断许可是否适用。

每个基准默认至少有 4 个 dev、3 个 validation、3 个 pilot 和 10 个 test 任务，可用 `min_tasks` 同时设定四区下限，test 至少 10 个。任务 ID 全局唯一，同一原始输入摘要禁止跨分区。每题提供 `goal`、`input_digest`、`target_env.image` 和原始文件字节的 `target_env.sha256`。输入摘要由 [digest](../flow/spec.py) 对规范化 JSON 计算。每题默认 3 次，`repeats` 不得低于 3，也不能超过 `seeds` 中不同整数的数量，所有版本使用相同前缀。

镜像是本地只读 JSON，顶层键为所属任务 ID，每个值含 `input` 和该环境需要的私有状态。不同分区必须使用不同的镜像。只在访问相应分区时校验和存档镜像。任务包的元数据允许出现题号和摘要，但不应把原始输入或答案放进目标、配置、代码或中性样本。开发阶段冻结提案后才能读验证镜像。独立问题和判据固定后才打开 pilot。最终方案、对照、移除项、重复项、种子与镜像摘要写入 `frozen.json` 后才读取 test 镜像。

## 可插拔的组件

**基线。** `agents[]` 声明 ID、来源、槽位、阶段、配置、harness 和模型。上游 JavaScript 框架可提供 `framework`，包括包名和版本、来源 URL、完整 Git 提交号、CommonJS 文件和 SHA-256。宿主校验文件摘要，适配器通过只读绑定 `framework` 使用 `module.exports`。提交来源需由适配方核实。B2 至少有两个不同阶段，必须实际出现。B3 必须组合 harness 和已微调的权重，`fine_tuned_from` 与权重文件中的父摘要一致。模型名需与加载时和每次推理回包吻合。版本覆盖框架、适配器、配置、模型、干预内容、判题和环境程序、种子、重复数、镜像、运行器及运行时版本。

**每次执行。** 宿主通过标准输入传入单题工作负载，工作进程通过标准输出逐行发送进度和结果。一次 episode 一个临时目录和一个独立进程。环境、模型、每个探针和 harness 分别在无宿主回调的 QuickJS 上下文运行，禁止文件系统、网络、进程接口和跨题访问。每个上下文限 32 MiB。可使用纯 JavaScript 的 Promise。环境和判题程序由研究者信任并审核。此实现适合在本地封闭任务上验证流程，不提供原生 Python 上游程序、远端主机、OCI 镜像或多机编排。解释器隔离无法替代运行不可信代码所需的系统级安全审计。

下列链接只说明接口的工程测试，不能充当研究数据和实现。

| 组件 | 接口 |
|---|---|
| [环境](../tests/fixtures/optical/environment.js) | `provision(row)`、`healthcheck()`、`reset({seed})`、`advance(action)`、`teardown()`。每次从全新状态开始。前三个布尔类型的生命周期确认分别是 provision、healthcheck 和 teardown。reset 返回首个观察。advance 返回下一观察或最终 artifacts。重放要求环境仅依赖镜像、种子和动作 |
| [适配器](../tests/fixtures/optical/solo.js) | `start(request)` 返回 true。请求含 episode_id、task、goal、interventions、seed、budget、config 和 resources。`step(observation)` 返回 stage 及 query 或 action 之一。模型回包通过下一观察的 model_response 交付。最后一次 action 同时给出 claimed.labels |
| [本地模型](../tests/fixtures/optical/model.js) | `loadModel(weights)` 返回锁定的模型名。`predict(query)` 返回 model、非负整数 tokens 及业务结果。至少实际调用一次模型 |
| [独立判据](../tests/fixtures/optical/score.js) | `success_check(artifacts)` 仅接收环境产物，返回布尔 goal、非空 stages 分数表和 labels。宿主与 claimed.labels 比较，计算多标签精确率与召回率。阶段分为各阶段 [0,1] 分数的算术平均值 |

**干预。** `interventions[]` 的 id、kind、content、verify.probe、verify.expect 必填，addresses 可选。prompt、policy、memory 通过具名资源提供文本。skill 只通过 `readSkill(id)` 提供挂载内容，宿主在轨迹记录读取摘要。`probe({id, question})` 对启用和移除干预的上下文分别运行，响应必须命中预期，且去除该项后不能命中。每轮可在 `triggered` 上报已触发 ID。中性检查同时比较动作与查询。探针检查可观察的加载与行为，因果作用仍需独立消融检验。

**优化器。** v2 内置 `coverage`、`ordered`、`gepa`、`grasp`。coverage 优先处理开发失败中频繁出现的 gaps，ordered 按登记顺序。GEPA 和 GRASP 默认使用相同的 coverage 提名，每轮只筛选一项改动。筛选使用成对的开发集测量缓存，按任务 ID 排序后将末尾约四分之一的题作为内部验证集，不触碰正式验证集。库在候选标记和二值目标上运行，重复查询缓存不产生新执行。此实验不衡量自由生成干预的效果。新增提名器可作为受信任的 Python 包安装，使用如下入口，无需编辑 flow。

```toml
[project.entry-points."diy_flow.episode"]
my_method = "my_package:nominated_edit"
```

`nominated_edit(data)` 返回 `data["remaining"]` 中的一个 ID。输入包含 family、agent、remaining、hints 和 failures。插件运行在宿主，应锁定安装版本并审核代码。插件名称不能重名。v1 的 `diy_flow.text` 接口传入 [Trial](../flow/optim.py)，返回是否采纳。两个协议都从包中读取 `updater_task_family`。

## 额度与恢复

```bash
.venv/bin/python -m flow status runs/study
.venv/bin/python -m flow verify runs/study
.venv/bin/python -m flow resume runs/study --max-calls 2008 --max-episodes 2000 --max-wall-s 12000 --max-agent-tokens 32000 --max-optimizer-tokens 900000
```

每次启动前按最坏情况预留。agent_tokens、optimizer_tokens、wall_s、episodes 独立累计。单次默认 1,800 秒、200,000 tokens、128 轮，以任务包具体限制为准。wall_s 是累计执行预留秒数，等待人工确认和本地汇总不消耗额度。`--max-calls` 合计 episode 与外部提案尝试次数，默认是 episode 上限加 8。`--max-evals` 在 v2 兼作 episode 限额。若多个限额同时生效须同时满足。达到上限后暂停，已有额度只可增加。中断前未完成的预留在恢复时标记 interrupted，重新执行并重新预留。已有结果包括失败会直接复用。进程超时会终止整个工作进程组，下一次运行使用全新环境。

CodeRelay 使用仓库既有的 `CODERELAY_2_API_KEY` 或 `FLOW_PROVIDERS`。本地分类器无需密钥。只有显式选 `--engine claude` 才能启用 SDK。可选 `provider: "claude_digit"` 只接收 64 个 0 至 16 的整数，模型名固定为 `claude-opus-5-5`，需去掉本地权重和 predictor 并单独配置足够的 token 和时间额度。每次分类至少预留 100,000 tokens，协作时需按每题的最大分类次数设置。SDK 提案另预留 100,000 tokens 和 300 秒。密钥只供宿主的 SDK 使用，不进入 JS、任务 JSON 或报告。服务商只返回响应后的用量，超额或缺少回执时此次结果无效，无法替代服务商设置的硬性消费上限。

## 结果与复核

失败状态 env_unreachable、budget_exhausted 和 agent_error 单列为未测到，均不赋零分。ok 才计入统计。先对同题种子取均值，再对题等权平均。95% 百分位区间对整题连同其种子重采样 2,000 次。修复与退步按基准、任务、种子一一对齐，任一侧失败进入缺失清单。某一题只有部分成功观测时，描述性统计只包括测到的种子。不能将其解释为完整配对的效果。

只有通过筛选、验证配对完整且目标达成率严格提升的版本才能自动入选。默认选相对自身起点提升最大的版本。同分按提案顺序，均无正收益时保留首个原版并对首个候选做单独标明的诊断消融。独立 pilot 质疑单项干预在全部起点上都有效的假设，无提升即为反例，缺测则证据不足。pilot 不重选验证赢家。最后冻结原版、开发候选、系统、消融和同种子重跑。

| 文件 | 内容 |
|---|---|
| upstream.json、protocol.json、pack.json、assets.json、state.json | 用户确认的选型快照、初始协议、输入快照、运行资源、当前预算、确认及预留流水 |
| calibration.json、proposals/、screens/、analysis.json | 校准、提名、原生筛选、验证对照 |
| question.json、pilot.json、design.json、frozen.json | 问题、独立检验、设计与最终版本 |
| progress/、attempts/、images/ | 进度、原始执行回执和已开启的镜像。进度流用于诊断，正式复核依据为 attempts |
| results.json、report.md | 完整配对身份、阶段分数、均值、区间及人读报告 |

`verify` 从本地记录重放环境动作，核对每轮观察、模型名和回执、技能摘要、程序判分、版本、问题检验、留出对照及报告，不重复调用外部服务。它无法独立验证远端训练过程，也无法防止持有本机写权限的人同时伪造记录和摘要。运行产物可能含输入、轨迹与私有镜像，留在受保护的研究目录内。
