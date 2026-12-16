"""Generate quantitative claims directly from study records."""
from .evaluate import cases
from .research import require, contrasts
from .spec import Pack, digest


def make_report(study, pack, analysis, question=None, pilot=None, design=None, final=None):
    calls = study.state["calls"]
    cost = sum(r.get("usd_estimate") or 0 for r in calls)
    notes = study.state["approvals"]
    lines = [f"# {pack.domain} · 单轮研究记录", "",
             "合成数据，仅检验流程，不能外推到真实任务。" if pack.synthetic else "研究性试验，结果限于所选数据和运行条件。",
             "", pack.description, "",
             f"研究引擎 {study.options['model'] or '离线规则'}，每条路径最多 {study.options['rounds']} 轮。"
             f"SDK 会话预留 {len(calls)} 次，SDK 估价合计 {cost:.4f} 美元，以中转账单为准。"
             f"执行器调用预留 {study.state['evaluations']} 次。", "",
             "## 纳入与排除", "", notes["scope"]["decision"]["reason"], ""]
    for b in pack.benchmarks:
        lines.append(f"- 基准 {b.id}，{b.source}")
    for a in pack.agents:
        lines.append(f"- 起点 {a.id}，{a.source}")
    for key, reason in analysis["failures"].items():
        lines.append(f"- 未纳入或复现失败 {key}，{reason}")
    if not final:
        lines += ["", "## 证据不足", "", "没有成功执行的候选干预。保留失败记录，停止提出实验结论。"]
        return "\n".join(lines)
    lines += ["", "## 搜索与开发证据", "",
              "| 路径 | 改动 | 保留 | 内部调用 | 相对原版的验证集修复 / 退步 |",
              "|---|---|---|---:|---|"]
    for row in analysis["history"]:
        change = row.get("contrast")
        pair = f"{len(change['fixed'])} / {len(change['lost'])}" if change else "未复评"
        lines.append(f"| {row['id']} | {row['edit']} | {'是' if row['accepted'] else '否'} | {row['calls']} | {pair} |")
    lines += ["", "GEPA 和 GRASP 使用受约束的外部提案。二者的内部调用量可能不同，本表不作算法优劣排名。",
              "", "## 研究问题与反例", "", question["rq"], "", question["explanation"],
              "", "竞争解释为" + question["alternative"], "", question["rule"], "",
              "Pilot 判定为" + {"observed": "在这些样本上符合预测", "inconclusive": "证据不足",
                               "refuted": "存在反例"}[pilot["verdict"]] + "。"]
    for key, row in pilot["evidence"].items():
        lines.append(f"- {key} 在 {row['n']} 题净修复 {row['delta']:+d}，"
                     f"修复 {', '.join(row['fixed']) or '无'}，退步 {', '.join(row['lost']) or '无'}")
    for key, reason in pilot["missing"].items():
        lines.append(f"- {key} 无法复评，{reason}")
    lines += ["", "## 冻结系统与独立测试", "", design["reason"], "",
              f"以 {design['agent']} 为起点，追加 {', '.join(design['append']) or '无'}。", "",
              "| 版本 | 正确数 | 准确率 |", "|---|---:|---:|"]
    for name, score in final["scores"].items():
        lines.append(f"| {name} | {score['correct']}/{score['n']} | {score['accuracy']:.1%} |")
    for name, reason in final["failures"].items():
        lines.append(f"| {name} | 无结果 | {reason} |")
    distinct = len({row["version"] for row in final["scores"].values()})
    lines += ["", f"测试表包含 {len(final['scores'])} 条有效记录，对应 {distinct} 个不同的执行配置。"
              "同一版本在同一题上的重复结果不能当成独立样本。",
              "", f"事后按真值选择可用原版及优化版的覆盖上界为 {len(final['oracle_cases'])}/{final['n']}，"
              "无法直接部署。repeat 是原版的独立再执行，without 是移除一项追加改动。",
              "", "每个冻结版本每题执行一次。未匹配模型推理成本，也未重复整个搜索，不能据此声称统计显著或刷新榜单。",
              "", "## 复核路径", "",
              "研究决策见 decisions 和 state.json，搜索过程见 search，样本与各次执行见 pack.json 和 trials，"
              "冻结配置见 frozen.json。结果由本地评分器生成。"]
    for gate, row in notes.items():
        if row.get("feedback"):
            lines.append(f"- {gate} 人工意见，{row['feedback']}")
    return "\n".join(lines)


def verify(study):
    study.verify()
    pack = Pack.model_validate(study.get("pack.json"))
    if study.state["status"] == "complete":
        for key in ("analysis.json", "pilot.json", "frozen.json", "results.json", "report.md"):
            require(study.has(key), f"Incomplete study: no {key}")
    for file in study.state["files"]:
        if not file.startswith("trials/"):
            continue
        t = study.get(file)
        if t["status"] != "ok":
            continue
        data = cases(pack, t["split"])
        require(digest([t["agent"], t["edits"], study.options.get("runner_hash")]) == t["version"])
        require(list(data) == [r["case"] for r in t["rows"]], "Case order mismatch")
        hits = []
        for row in t["rows"]:
            actual = int(row["prediction"] == data[row["case"]].target)
            require(row["score"] == actual, f"Score mismatch: {file}")
            hits.append(actual)
        require(sum(hits)/len(hits) == t["accuracy"], "Incorrect aggregate")
    if study.has("pilot.json"):
        pilot = study.get("pilot.json")
        edit = study.state["approvals"]["question"]["decision"]["edit"]
        expected = {k for k, edits in study.get("analysis.json")["initial"].items() if edit not in edits}
        require(expected == pilot["evidence"].keys() | pilot["missing"].keys())
        for agent, outcome in pilot["evidence"].items():
            before = study.get(f"trials/pilot-base-{agent}.json")
            after = study.get(f"trials/pilot-edit-{agent}.json")
            require(before["edits"] + [edit] == after["edits"], "Pilot intervention mismatch")
            require(contrasts(before, after) == outcome, "Pilot result mismatch")
        observed = any(row["delta"] <= 0 for row in pilot["evidence"].values())
        verdict = "refuted" if observed else "inconclusive" if pilot["missing"] or not expected else "observed"
        require(verdict == pilot["verdict"], "Pilot verdict mismatch")
    if study.has("results.json"):
        final = study.get("results.json")
        plan = study.get("frozen.json")
        covered = set()
        require(set(plan) == final["scores"].keys() | final["failures"].keys(), "Incomplete test coverage")
        for name, conf in plan.items():
            trial = study.get(f"trials/test-{name}.json")
            require(all(trial[k] == conf[k] for k in ["agent", "edits"]), "Frozen variant mismatch")
            if name in final["scores"]:
                if conf["role"] in ("base", "optimized"):
                    covered.update(r["case"] for r in trial["rows"] if r["score"])
                rec = final["scores"][name]
                require(trial["accuracy"] == rec["accuracy"] and trial["version"] == rec["version"])
                require(len(trial["rows"]) == rec["n"] and sum(r["score"] for r in trial["rows"]) == rec["correct"])
        require(sorted(covered) == final["oracle_cases"], "Oracle mismatch")
        require(final["n"] == len(cases(pack, "test")), "Test size mismatch")
