# DIY Research Flow

给 Agent 一个领域，让它调查领先开源方法和公认评测，**先把选型交给你确认**。确认后，Agent 在真实的上游环境中复现原版、比较优化方法、分析轨迹、验证假设。一次研究一个工作区，工作区之间独立。

## 直接委托

把仓库或压缩包交给能查阅资料、运行本地命令的 Agent，替换下面的领域即可。

> 请读 AGENTS.md 和 docs/agent.md，研究【领域】。先调研领先的开源 baseline 和 benchmark，列出处于可比条件下的候选、官方入口、来源、版本、运行要求和推荐理由，发给我确认后再继续。禁止合成样例和基线。确认后你可以自主选择上游工具和研究方法，先复现原版，再优化和分析。交付可重建的环境、命令、原始证据和局限。复现不了就报告原因。

## 第一阶段只做调研

在 macOS 或 Linux 的仓库根目录使用 Python 3.9+。这一阶段无需安装项目依赖、配置模型或准备任务包。解压后若无执行权限，用 `sh ra`。

```bash
./ra
./ra init "替换为研究领域" --name selection
```

`init` 只创建空白的 `runs/selection/selection.json`。Agent 自主查阅榜单、论文、官方仓库和数据页，按[交接指南](docs/agent.md)填表。可选的 `./ra survey "英文检索词" --workspace runs/selection` 只查 arXiv 元数据，检索结果仍需核实。

```bash
./ra review runs/selection
./ra status runs/selection
```

`review` 生成 `review.md`。Agent 应把内容展示给用户，在 `waiting` 停下。即使选择自动模式、有现成任务包，也必须先确认。更改选型或比较条件要重新送审。用户可亲自运行 `./ra confirm runs/selection` 查看提案并输入当前确认语，也可在对话中回复该确认语，由 Agent 如实登记。

## 确认后复现和研究

- **默认走上游原生流程。** Agent 获取指定版本、建立独立环境，用官方任务和判分器跑原版。沿用上游支持的 CLI、SDK、容器或项目脚本，不限语言。参见[环境和证据交接](docs/reproduction.md)。当前仓库不附带各领域的依赖、权重或服务。
- **研究路径开放。** Agent 可选优化器、开发新的 harness、调查失败轨迹、设计对照与消融。分开记录原版和变体。缺少真实资源时保留阻塞和缺测，禁止自造替代品。
- **移交工作区。** `./ra record` 登记复现资料或阻塞。`./ra verify runs/selection` 检查当前选型和登记文件摘要。`./ra handoff runs/selection` 预览文件清单，追加 `--output runs/transfer.zip` 可打包给另一台机器。默认忽略 `runs/`，移交前检查共享权限。文件校验无法证明用户身份、来源真实性或结果可复现，仍需实际重跑。

## 可选工具

| 需要 | 入口 |
|---|---|
| 选型字段、确认、恢复、API 配置 | [Agent 交接指南](docs/agent.md) |
| 真实环境、命令、证据、单轮实验设计 | [复现清单](docs/reproduction.md) |
| 上游协议本身兼容封闭的本地多轮执行 | [v2 评测器](docs/episodes.md) |
| 上游已有文本执行器，指标为精确匹配 | [v1 文本评测器](docs/text.md) |

仅使用可选评测器、SDK 或开发测试时需要 `./ra setup`，使用 Python 3.11–3.13。默认不调用付费模型。仅经授权选用 CodeRelay Claude 时配置 `CODERELAY_2_API_KEY`，[配置模板](.env.example)留在仓库外使用。

维护者可运行 `.venv/bin/python -m unittest -v`。仓库中的历史任务和适配器仅供工程回归，禁止作为研究起点或论文证据。
