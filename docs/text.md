# 可选的 v1 文本评测器

适合已确认的真实文本项目，要求上游已有可接入的执行器、真实输入和目标，且官方任务可按精确匹配评估。其他任务使用[上游原生流程](reproduction.md)。先完成[调研和确认](agent.md)。不能用内置的测试变换充当上游实现。

```bash
./ra setup
.venv/bin/python -m flow run runs/text-study --workspace runs/selection --pack runs/selection/text.json --runner /path/to/approved-runner --mode semi --engine offline
.venv/bin/python -m flow status runs/text-study
.venv/bin/python -m flow verify runs/text-study
```

路径替换为实际文件。任务包字段见 [Pack](../flow/spec.py)，其中 `domain` 和每个起点与基准的 `id`、`source` 要与确认版一致。每个基准至少 4 个 dev，validation、pilot、test 各至少 1 个官方任务，同一原始输入不可跨分区。数据不足时如实说明。多个基准合并后按题数加权。该下限只说明评测器能运行。

上游执行器或经过核实的薄适配器在标准输入接收一行 JSON，含 `agent`、`input` 和 `edits`，在标准输出返回含 `output`、`loaded` 和 `trace` 的记录。必须根据实际加载情况填写 `loaded`。程序只传递 PATH，单次等待 60 秒，外部程序以当前用户身份运行。适配器负责隔离、资源和外部账单。执行失败、不可用和答错分别记录。

默认 `offline` 不使用 SDK 决策。显式选择 `claude` 时可能产生费用。默认搜索两轮，最多预留 8 个 SDK 决策会话和 2000 次执行器调用。调用前记账，中断不回退。使用已获授权的额度恢复，例如 `.venv/bin/python -m flow resume runs/text-study --max-calls 10 --max-evals 3000`。更换执行器需另建研究。保留 `upstream.json`、`pack.json`、`state.json` 和 `search/`、`trials/`、`question.json`、`pilot.json`、`frozen.json`、`results.json`。复核能检查记录的一致性，实际重跑请按原版环境说明执行。

`semi` 的 scope、question、design 分别审核候选、假设和设计。研究者可运行 `.venv/bin/python -m flow approve runs/text-study scope`，将关口改为当前名称。可使用 `--note` 备注或 `--change` 调整关口允许的字段。停止使用 `.venv/bin/python -m flow stop runs/text-study --note "停止原因"`。这些操作不替代上游选型确认。
