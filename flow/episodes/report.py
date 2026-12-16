"""Recompute scores, membership, pairing, frozen decisions and published tables."""
from collections import Counter
import json

from .. import claude
from ..research import require, subset
from ..spec import digest
from .ledger import totals
from .metrics import STATUSES, contrasts, summary
from .protocol import calibration_result, challenge, compare, control_summary, final_plan, incomplete, records
from .replay import replay
from .selection import choose
from .spec import EpisodePack, sha, variant


def interval(value):
    if value["mean"] is None:
        return "未测到"
    ci = value["ci95"]
    return f"{value['mean']:.1%}" + (f" [{ci[0]:.1%}, {ci[1]:.1%}]" if ci else " [样本不足]")


def render(study, pack, analysis, rq, result, plan, final):
    rows = final["metrics"]
    lines = [f"# {pack.domain} · 本地多轮评测", "", pack.description, "",
             "## 判据和范围", ""]
    if incomplete(study):
        lines += ["存在未测到的执行。仅汇总成功测量，证据不完整，不能把未测到当作零收益。", ""]
    for bench in pack.benchmarks:
        lines += [f"- [{bench.id}]({bench.source})，{bench.license}。{bench.protocol}"]
    lines += ["", f"按任务等权，固定种子 {pack.seeds}。方括号为按任务重采样 2,000 次的 95% 百分位区间。"
              "同题的多个 seed 共同重采样。区间不含重新搜索及模型训练的不确定性。少量任务只适合检查流程。",
              "", "## 起点与选版", ""]
    for name in analysis["initial"]:
        base = pack.arm(name)
        lines.append(f"- {name} · {base.slot} · {base.model.name} · {base.source}")
        if base.framework:
            lines.append(f"  [{base.framework.name}]({base.framework.source}/tree/{base.framework.commit})，"
                         f"框架摘要 `{base.framework.sha256}`。")
    lines += ["", "GEPA 和 GRASP 在开发集内部筛选已登记的候选。多条路径可能测试相同的干预，"
              "版本摘要相同时不能当成独立的优化成果。未通过筛选的路径仅作诊断。", ""]
    for key, data in analysis["versions"].items():
        diff = data["difference"]
        screened = {True: "通过", False: "未通过", None: "未测到"}[data["accepted"]]
        lines.append(f"- {key} · {data['variant']['agent']} · {data['method']} · "
                     f"{', '.join(data['variant']['edits'])}。开发筛选{screened}，验证集配对差 {interval(diff['effect'])}，"
                     f"缺 {len(diff['missing'])} 对。")
    lines += ["", f"验证集选版为 {analysis['winner'] or '原版'}，{plan['design']['reason']}", "",
              "## 独立检验", "", rq["rq"], "", rq["explanation"], "", rq["alternative"], "",
              rq["rule"], "", f"判定为 {result['verdict']}。"]
    for name, diff in result["evidence"].items():
        lines.append(f"- {name} · 净变化 {interval(diff['effect'])}，{diff['paired']} 个可比对，"
                     f"缺失 {len(diff['missing'])} 对。")
    lines += ["", "## 冻结留出集", "",
              "| 版本 | 目标达成率及区间 | 阶段均分 | 精确率 | 召回率 | 测到 | 未测到 |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for name, row in rows.items():
        scores = [interval(row[k]) for k in ("goal", "partial", "precision", "recall")]
        lines.append(f"| {name} | {' | '.join(scores)} | {row['measured']} | {row['missing']} |")
    reference = plan["ablation_reference"]
    reason = "系统消融" if reference == "system" else "诊断消融，保留原版时以第一个提案为参照"
    lines += ["", "## 逐题配对", "", f"差值为被比较版本减去参照。{reason}，对应 {reference}。", "",
              "| 被比较版本 | 参照 | 有效配对 | 修复 | 退步 | 未测到的配对 | 达成率差及区间 |",
              "|---|---|---:|---:|---:|---:|---|"]
    pairs = [(name, d["reference"], d) for name, d in final["paired"].items() if name != "system"]
    pairs.extend(("system", name, d) for name, d in final["against_all"].items())
    for name, ref, d in pairs:
        lines.append(f"| {name} | {ref} | {d['paired']} | {len(d['fixed'])} | {len(d['lost'])} | "
                     f"{len(d['missing'])} | {interval(d['effect'])} |")
    lines += ["", "## 执行记录", ""]
    counts = Counter(item["status"] for item in study.state["ledger"] if item["reserve"]["episodes"])
    lines += [f"- {k} · {v}" for k, v in sorted(counts.items())]
    lines += ["", "额度以启动前的最坏情况预留，失败不返还。"]
    for key, value in totals(study.state).items():
        lines.append(f"- {key} · {value} / {study.state['limits'][key]}")
    actual = usage(study)
    lines += ["", f"已有回执合计，智能体 {actual['agent_tokens']} tokens，"
              f"优化器 {actual['optimizer_tokens']} tokens，执行进程累计 {actual['worker_s']:.2f} 秒。"
              "未返回的用量可能不完整，计费以服务商为准。"]
    lines += ["", "逐次用量和评分凭证见 attempts，分阶段均值和逐组差值见 results.json，"
              "版本、种子和镜像摘要见 frozen.json。repeat 使用相同种子重跑，"
              "重复的配置和相同的样本不能当成独立试验。"]
    return "\n".join(lines)


def usage(study):
    total = dict(agent_tokens=0, optimizer_tokens=0, worker_s=0.0)
    for item in study.state["ledger"]:
        if "path" not in item:
            continue
        record = study.get(item["path"])
        tokens = record.get("usage", {}).get("tokens", 0)
        if item["reserve"]["episodes"]:
            total["agent_tokens"] += tokens
            total["worker_s"] += record["wall_s"]
        elif isinstance(tokens, dict):
            total["optimizer_tokens"] += sum(tokens.values())
    return total


def check_calibration(study, pack):
    state = study.state
    offline = study.options["engine"] == "offline"
    if not study.has("calibration.json"):
        require(not study.has("analysis.json") and state["status"] not in {"calibrated", "invalid", "complete"})
        return
    agents = [a.id for a in pack.agents]
    selected = agents if offline else subset(state["approvals"]["scope"]["decision"]["agents"], agents)
    neutral = records(study, "neutral")
    actual = {(row["agent"], row["benchmark"], tuple(row["request"]["interventions"])): row
              for group in neutral.values() for row in group}
    results = []
    for name in selected:
        for bench in pack.benchmarks:
            base = actual[name, bench.id, ()]
            for edits in [[]] + [[i.id] for i in pack.interventions]:
                row = actual[name, bench.id, tuple(edits)]
                results.append(control_summary(name, bench.id, edits, row, base))
    require(len(results) == len(actual))
    control = calibration_result(results)
    require(control == study.get("calibration.json"), "Neutral control differs")
    if state["status"] in {"calibrated", "invalid"}:
        require((state["status"] == "calibrated") == (offline and control["passed"]))
    if offline or not control["passed"]:
        require(not any(f.startswith("images/") for f in state["files"]), "Unexpected environment access")
        require(not study.has("analysis.json") and len(actual) == len(state["completed"]))


def verify(study):
    study.verify()
    pack = EpisodePack.model_validate(study.get("pack.json"))
    files = study.get("assets.json")
    state = study.state
    lock = state["lock"]
    protocol = study.get("protocol.json")
    require(lock == protocol["lock"] and digest(pack.model_dump()) == lock["pack"], "Scenario changed")
    require(lock["images"] == {t.id: t.target_env.sha256 for b in pack.benchmarks for t in b.tasks})
    require(state["initial_limits"] == protocol["limits"], "Initial budget differs")
    require({**protocol["options"], "max_calls": study.options["max_calls"]} == study.options)
    require(study.options["max_calls"] >= protocol["options"]["max_calls"])
    require(lock["files"] == {k: sha(v) for k, v in files.items()}, "Resource hash mismatch")
    require(all(state["limits"][k] >= v for k, v in protocol["limits"].items()), "Budget reduced")
    spent = totals(state)
    require(all(state["limits"][k] >= v for k, v in spent.items()), "Exceeded limits")
    require(len(state["ledger"]) <= study.options["max_calls"] and spent["episodes"] == state["evaluations"])
    by_id = {b.id: b for b in pack.benchmarks}
    completed = {}
    images = {}
    for b in pack.benchmarks:
        for t in b.tasks:
            name = "images/" + t.target_env.sha256 + ".json"
            if not study.has(name):
                continue
            if t.split == "test":
                require(study.has("frozen.json"), "Early test access")
            if name not in images:
                data = study.get(name)["raw"]
                require(sha(data) == t.target_env.sha256)
                images[name] = json.loads(data)
            require(digest(images[name][t.id]["input"]) == t.input_digest)
    for i, item in enumerate(state["ledger"], 1):
        require(item["id"] == f"e-{i:06d}", "Nonsequential attempt")
        episode = item["reserve"]["episodes"]
        require(item["reserve"] == (dict(episodes=1, agent_tokens=pack.episode.tokens, optimizer_tokens=0,
                                         wall_s=pack.episode.wall_s) if episode else
                                     dict(episodes=0, agent_tokens=0, optimizer_tokens=claude.REQUEST_TOKENS, wall_s=300)))
        if item["status"] in {"reserved", "interrupted"}:
            require("path" not in item)
            continue
        path = item["path"]
        require(path == f"attempts/{item['id']}.json")
        row = study.get(path)
        require(item["status"] == row["status"] and row["status"] in STATUSES)
        if episode:
            require(item["logical"] not in completed, "Duplicate completed episode")
            identity = {k: row[k] for k in ("phase", "arm", "benchmark", "task", "seed", "version")}
            require(digest(identity) == item["logical"] and row["request"]["episode_id"] == item["id"])
            require(row["request"]["seed"] == row["seed"] and row["request"]["task"] == row["task"])
            require(row["request"]["budget"] == pack.episode.model_dump())
            edits = row["request"]["interventions"]
            require(len(edits) == len(set(edits)))
            require(row["version"] == variant(pack, lock, row["agent"], edits)["version"])
            bench = by_id[row["benchmark"]]
            if row["phase"] == "neutral":
                require(row["task"] == "neutral" and row["seed"] == pack.seeds[0])
                require(row["arm"] == row["version"] and row["request"]["goal"] == "neutral control")
                image = bench.neutral
            else:
                task = next((t for t in bench.tasks if t.id == row["task"]), None)
                require(task and task.split == row["phase"] and row["seed"] in pack.seeds[:task.repeats])
                require(row["request"]["goal"] == task.goal)
                image = images["images/" + task.target_env.sha256 + ".json"][task.id]
            if row["status"] == "ok":
                replay(row, bench, image, pack, files, lock)
            else:
                require("metrics" not in row, "Missing observation counted as a score")
        else:
            require(study.options["engine"] == "claude" and row["model"] == claude.MODEL)
            require(row["inputs"] == item["logical"])
            if row["status"] == "ok":
                require(claude.receipt_tokens(row["usage"]) <= item["reserve"]["optimizer_tokens"])
        completed[item["logical"]] = path
    require(state["completed"] == completed)
    check_calibration(study, pack)
    if not study.has("analysis.json"):
        require(state["status"] != "complete", "Completion without analysis")
        return
    analysis = study.get("analysis.json")
    initial = analysis["initial"]
    candidates = study.get("candidates.json")
    labels = {"base-" + name: a for name, a in initial.items()}
    labels.update({k: v["variant"] for k, v in candidates.items()})
    for name, arm in initial.items():
        require(variant(pack, lock, name, []) == arm)
    paths = {}
    for number, (label, item) in enumerate(candidates.items(), 1):
        require(label == f"proposal-{number}")
        arm = item["variant"]
        key = (arm["agent"], item["method"])
        require(key[0] in initial and key[1] in pack.optimizers)
        lineage = paths.setdefault(key, [])
        proposal = study.get(f"proposals/{label}.json")
        require(item["accepted"] == study.get(f"screens/{label}.json")["accepted"])
        require(proposal["iteration"] == len(lineage) < study.options["rounds"])
        require(proposal["agent"] == key[0] and proposal["method"] == key[1])
        lineage.append(proposal["edit"])
        require(lineage == arm["edits"] and len(lineage) == len(set(lineage)), "Proposal lineage differs")
        require(variant(pack, lock, arm["agent"], arm["edits"]) == arm)
    require(set(initial) == set(state["approvals"]["scope"]["decision"]["agents"]))
    require(analysis["versions"].keys() == candidates.keys())
    require(analysis["mechanisms"] == sorted({edit for edits in paths.values() for edit in edits}))

    def check_split(part, arms):
        rows = records(study, part)
        require(rows.keys() == arms.keys(), f"Wrong {part} arms")
        expected = {(b.id, t.id, s) for b, t in pack.tasks(part) for s in pack.seeds[:t.repeats]}
        for label, arm in arms.items():
            values = rows[label]
            keys = {(r["benchmark"], r["task"], r["seed"]) for r in values}
            require(keys == expected and len(values) == len(expected), f"Incomplete {label} in {part}")
            for r in values:
                require(r["version"] == arm["version"] and r["request"]["interventions"] == arm["edits"])
                if r["status"] == "ok":
                    require(r["model"] == pack.arm(arm["agent"]).model.name)
        return rows

    check_split("dev", labels)
    val = check_split("validation", labels)
    for name in initial:
        require(summary(val["base-" + name]) == analysis["baselines"][name])
    differences = {}
    for name, c in candidates.items():
        paired = contrasts(val["base-" + c["variant"]["agent"]], val[name])
        require(analysis["versions"][name] == dict(**c, difference=paired, metrics=summary(val[name])))
        if c["accepted"]:
            differences[name] = paired
    require(choose(differences) == analysis["winner"], "Selection differs")
    if study.has("pilot.json"):
        rq = state["approvals"]["question"]["decision"]
        arms = {"base-" + a: initial[a] for a in initial}
        arms.update({"edit-" + a: variant(pack, lock, a, [rq["edit"]]) for a in initial})
        pilot = check_split("pilot", arms)
        belief = challenge({a: pilot["base-" + a] for a in initial}, {a: pilot["edit-" + a] for a in initial})
        require(belief == study.get("pilot.json"), "Pilot mismatch")
    if state["status"] == "complete":
        require(study.has("results.json") and study.has("report.md"))
    if study.has("frozen.json"):
        require(study.has("pilot.json"))
        plan = final_plan(pack, lock, analysis, state["approvals"]["design"]["decision"])
        require(plan == study.get("frozen.json"), "Frozen plan differs")
    if study.has("results.json"):
        require(study.has("frozen.json"))
        final = compare(plan, check_split("test", plan["arms"]))
        require(final == study.get("results.json"), "Paired results mismatch")
        if state["status"] in {"complete", "insufficient"}:
            require((state["status"] == "insufficient") == incomplete(study), "Incorrect completion status")
        if study.has("report.md"):
            require((study.path / "report.md").read_text().strip() ==
                    render(study, pack, analysis, rq, belief, plan, final).strip(), "Report mismatch")
