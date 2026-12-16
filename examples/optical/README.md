# 双视图手写数字示例

这个任务包验证多轮交互、协作、微调权重接入和独立判定。开发、验证、独立 pilot 和最终留出各用 4、12、8、10 道题。每题用种子 17、31、54 各跑一次，每个版本的留出结果共 30 次。样本量用于流程验收，区间只反映这批题的抽样不确定性。

```bash
.venv/bin/python -m flow run runs/digits --mode auto --engine local --pack examples/optical/pack.json
.venv/bin/python -m flow verify runs/digits
```

## 任务与适配器

一幅 8×8 数字灰度图分两轮给出，按种子选择棋盘、上下和左右三种互补遮挡。智能体申请下一视图，调用独立的数字分类器后提交一个整数和结论标签。[环境](environment.js)只向智能体返回当前观察。提交后环境产生是否识别正确、是否提交、已见视图数及遗漏记录。[判定程序](score.js)要求看完全部视图并答对，另记观察、提交、识别三项部分分与结论标签。任务语义和指标是本项目为流程验证定义的，不能直接与原始单图分类成绩比较。

| 起点 | 调度与模型 |
|---|---|
| B1 · solo | [单个 PocketFlow 节点](solo.js)在多轮间保存状态，用独立上下文中的基础权重分类 |
| B2 · team | [PocketFlow 协作图](team.js)由读取、复核、提交三个角色共享队列。读取角色汇总，复核角色逐视图投票，提交角色汇报多数结果，平票采用汇总预测 |
| B3 · tuned | 复用 solo，替换为继续训练的权重，权重文件中保存基础权重 SHA-256 |

原版只保留最后一帧。[retain](memory.json) 把容量改为 2。正向探针要求容量为 2，移除干预后应回到 1。单视图全零中性对照不应触发记忆策略。GEPA 和 GRASP 使用相同的候选和已测开发集结果，各自做一次筛选。只有一个候选时，不能用重复版本比较优化器优劣。这里的本地分类器是小型线性模型，调用不耗 LLM token。框架来自上游，三个适配器和任务协议由本项目实现。

## 本地验收记录

2026 年 12 月 16 日，使用 Python 3.12.14、QuickJS-NG 0.18.0.2、GEPA 0.1.4、GRASP Skills 0.1.0，研究目录为 `runs/optical-final`。在 `--max-calls 7` 暂停并复核，增加到 1,508 后恢复。共 6 次校准、108 次开发、324 次验证、144 次独立 pilot、450 次留出，合计 1,032 个无重复身份的 episode。全部收到有效结果。没有调用付费模型。

| 留出版本 | 达成率 | 按题重采样的 95% 区间 | 未测到 |
|---|---:|---:|---:|
| solo、team 各自原版 | 15/30 | 30% 至 70% | 0 |
| tuned 原版 | 13/30 | 30% 至 60% | 0 |
| 冻结系统 solo + retain | 21/30 | 40% 至 90% | 0 |
| repeat-system | 21/30 | 40% 至 90% | 0 |
| without-retain | 15/30 | 30% 至 70% | 0 |
| 单独登记的 tuned + retain 候选 | 27/30 | 70% 至 100% | 0 |

从 solo 到冻结系统，有 7 个题目与种子组合答对了原来答错的题，另有 1 个组合退步，净增 20 个百分点，配对区间为 0 至 40 个百分点。按预先约定的验证集相对提升与登记顺序选中了 solo + retain。tuned + retain 在留出集得分更高，保持其对照身份。10 道题不足以证明改动普遍有效。

本地完整证据为 `runs/optical-final/{analysis,pilot,frozen,results}.json`、`attempts/` 和 `report.md`。运行目录不随 Git 发布。可按页首命令重跑并核对结果。版本包含解释器和 SDK 版本，运行时差异可能改变摘要。

- 输入任务包摘要为 `689417cd357400db67026ea672b2d67283c7b1aeec9b292f0790ba2ebffcdf72`
- 运行器摘要为 `25ec112bd80a831442dc034039d43aa06e8655a719bf2e2d0b40565a30ebbb0e`
- 冻结系统版本为 `e0c3a304dfcd56c5818f3d512f374c6dbb427ffe37462909f2c5feb83464c51c`

## 可复现构建

数据来自 Alpaydin, E. 和 Kaynak, C. (1998) 的 [Optical Recognition of Handwritten Digits](https://doi.org/10.24432/C50P49)，UCI Machine Learning Repository，许可为 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。本目录分发经抽样、转为 JSON 并加上任务编号的部分数据，以及从训练集拟合的权重。保留此署名与许可链接。

程序运行无需下载。重建时使用 [UCI 原始 ZIP](https://archive.ics.uci.edu/static/public/80/optical+recognition+of+handwritten+digits.zip)，SHA-256 为 `0d7b054fea010270e9b3f06411c654c5e59547732ad626381980baffe0a23fb0`。在独立副本中执行下列命令会重写本目录的生成文件。

```bash
.venv/bin/python examples/optical/build.py /path/to/optdigits.zip
```

[构建脚本](build.py)按原始文件顺序取样，行号从 1 开始。基础模型用训练集第 1 至 512 行做三轮 softmax 回归，微调用第 513 至 1536 行继续两轮。测试文件第 1 至 23 行留给早期工程调试。第 24 至 27 行用于开发，第 28 至 39 行用于验证，第 40 至 47 行用于独立 pilot，第 48 至 57 行用于留出评测。固定样本是公开的，使用过后若要做新的研究，应重新预先抽取未接触的任务。

[上游 PocketFlow 1.0.4](https://github.com/The-Pocket/PocketFlow-Typescript/tree/633112a84dfd7f78e21e9efed88c015c9574773a) 的 [CommonJS 构建](vendor/pocketflow/index.js) 来自 [npm 发布包](https://registry.npmjs.org/pocketflow/-/pocketflow-1.0.4.tgz)。保留 [MIT 许可](vendor/pocketflow/LICENSE)，本地文件仅在末尾补一个换行。原包的 SHA-512 完整性值为 `sha512-Lr84KTLJ48MkpT2MFhy9wb3ZuHocOWxsj7/g1eKj6q4HplWI69S1WB7acrN9XwRBTN0dz3Nzy2zOAB/H2TPiFw==`。实际执行文件按 [pack.json](pack.json) 里的 SHA-256 核验。
