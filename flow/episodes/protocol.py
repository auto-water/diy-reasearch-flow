"""The single-study, multi-seed protocol. No candidate ever sees the final test set."""
import asyncio
import json
from pathlib import Path

from .. import claude
from ..journal import Stop, Study
from ..pipeline import checkpoint
from ..registry import resolve
from ..research import require, subset
from ..spec import digest
from .ledger import CLOSED, finish, interrupt, reserve
from .metrics import contrasts, summary
from .native import screen
from .run import batch, episode, materialize
from .selection import choose
from .spec import EpisodePack, runtime_lock, snapshot, variant


def create(args, raw):
    pack = EpisodePack.model_validate(raw)
    if args.runner:
        raise Stop("Episode packs declare their own isolated harnesses")
    if any(a.model.provider != "local" for a in pack.agents):
        if args.engine != "claude":
            raise Stop("Model service requires explicit --engine claude")
        if pack.episode.tokens < claude.REQUEST_TOKENS:
            raise Stop("Allow a 100000-token SDK envelope per classification request")
        claude.credential()
    root = args.pack.resolve().parent
    files = snapshot(root, pack)
    lock = runtime_lock(pack, files)
    caps = pack.budget.model_dump()
    for key, value in args.budget.items():
        caps[key] = value
    if args.max_evals:
        caps["episodes"] = min(caps["episodes"], args.max_evals)
    options = dict(schema_version=2, engine=args.engine or "local", mode=args.mode,
                   pack_root=str(root), rounds=args.rounds,
                   max_calls=args.max_calls or caps["episodes"] + 8)
    study = Study(args.study, options)
    study.state.update(ledger=[], limits=caps, initial_limits=dict(caps), completed={}, lock=lock)
    study.put("pack.json", pack.model_dump())
    study.put("assets.json", files)
    study.put("protocol.json", dict(lock=lock, options=dict(options), limits=dict(caps)))
    return study


def records(study, phase):
    rows = {}
    for line in study.state["ledger"]:
        if line.get("path") and line["reserve"]["episodes"]:
            row = study.get(line["path"])
            if row["phase"] == phase:
                rows.setdefault(row["arm"], []).append(row)
    return rows


def decision(study, key, prompt, payload, validate, fallback):
    if study.options["engine"] != "claude":
        return fallback
    logical = digest([key, prompt, payload, claude.MODEL])
    cached = study.state["completed"].get(logical)
    if cached and study.get(cached)["status"] == "ok":
        return study.get(cached)["answer"]
    # Includes cached input reported by the SDK. Preserve a failed attempt at full reservation.
    cap = claude.REQUEST_TOKENS
    if len(json.dumps(payload, ensure_ascii=False).encode()) > 64000:
        raise Stop("Optimizer evidence exceeds the 64 KB input envelope")
    line = reserve(study, logical, tokens=cap, wall_s=300, optimizer=True)
    output = {"decision": key, "model": claude.MODEL, "inputs": logical}
    try:
        response, usage = asyncio.run(claude.complete(prompt, payload))
        output.update(usage=usage)
        if claude.receipt_tokens(usage) > cap:
            raise Stop("Optimizer usage exceeded the reserved ceiling")
        answer = validate(response)
    except Exception as exc:
        finish(study, line, dict(**output, status="agent_error", error=type(exc).__name__))
        raise
    finish(study, line, dict(**output, status="ok", answer=answer))
    return answer


def calibrate(study, pack, files, selected):
    results = []
    for agent in selected:
        for b in pack.benchmarks:
            for edits in [[]] + [[item.id] for item in pack.interventions]:
                arm = variant(pack, study.state["lock"], agent, edits)
                row = episode(study, pack, files, arm, "neutral", arm["version"], b,
                              None, pack.seeds[0], b.neutral)
                if not edits:
                    original = row
                results.append(control_summary(agent, b.id, edits, row, original))
    return calibration_result(results)


def calibration_result(results):
    return dict(passed=bool(results) and all(r["status"] == "ok" and not r["triggered"] for r in results),
                rows=results)


def control_summary(agent, benchmark, edits, row, original):
    def behavior(record):
        return [turn["decision"] for turn in record.get("transcript", [])]

    triggered = row.get("triggered", [])
    if row["status"] == original["status"] == "ok" and behavior(original) != behavior(row):
        triggered = sorted(set(triggered) | set(edits))
    return dict(agent=agent, benchmark=benchmark, edits=edits, status=row["status"], triggered=triggered)


def propose(study, pack, method, agent, dev, seen, iteration):
    remaining = [i.id for i in pack.interventions if i.id not in seen]
    if not remaining:
        return None
    failures = [dict(transcript=r["transcript"], artifacts=r["artifacts"]) for r in dev
                if r["status"] == "ok" and not r["metrics"]["goal"]]
    data = dict(family=pack.updater_task_family, agent=agent, remaining=remaining, failures=failures,
                hints={i.id: i.addresses for i in pack.interventions if i.id in remaining})
    nominated = resolve("episode", method)(data)
    require(nominated in remaining, "Invalid suggestion from installed method")
    data["nomination"] = nominated
    if study.options["engine"] == "claude":
        data["failures"] = []
        for failure in failures:
            candidate = [*data["failures"], failure]
            if len(json.dumps(candidate, ensure_ascii=False).encode()) <= 48000:
                data["failures"] = candidate

    def validate(obj):
        return subset([obj.get("edit")], remaining)[0]

    return decision(study, f"propose/{agent}/{method}/{iteration}",
                    'Choose one eligible edit using only the supplied dev failures. Return {"edit":"id"}.',
                    data, validate, nominated)


def train(study, pack, files, selected):
    lock = study.state["lock"]
    initial = {agent: variant(pack, lock, agent, []) for agent in selected}
    dev = materialize(study, pack, "dev")
    proposals = {}
    for agent, base in initial.items():
        rows = batch(study, pack, files, base, "dev", "base-" + agent, dev)
        if not any(r["status"] == "ok" for r in rows):
            continue
        for method in pack.optimizers:
            used = []
            current = rows
            for n in range(study.options["rounds"]):
                name = f"proposal-{len(proposals)+1}"
                if len(used) == len(pack.interventions):
                    break
                prop = study.step(f"proposals/{name}.json", lambda:
                                  dict(edit=propose(study, pack, method, agent, current, used, n),
                                       agent=agent, method=method, iteration=n))
                used.append(prop["edit"])
                arm = variant(pack, lock, agent, list(used))
                trial = batch(study, pack, files, arm, "dev", name, dev)
                check = study.step(f"screens/{name}.json", lambda:
                                   screen(method, pack.updater_task_family, prop["edit"], current, trial))
                proposals[name] = dict(variant=arm, method=method, accepted=check["accepted"])
                if not check["accepted"]:
                    break
                current = trial
    # Freeze every proposal before any validation data is opened.
    study.step("candidates.json", lambda: proposals)
    validation = materialize(study, pack, "validation")
    base_rows = {a: batch(study, pack, files, v, "validation", f"base-{a}", validation)
                 for a, v in initial.items()}
    versions, diffs = {}, {}
    for name, item in proposals.items():
        arm = item["variant"]
        rows = batch(study, pack, files, arm, "validation", name, validation)
        diff = contrasts(base_rows[arm["agent"]], rows)
        if item["accepted"]:
            diffs[name] = diff
        versions[name] = dict(**item, difference=diff, metrics=summary(rows))
    return dict(initial=initial, versions=versions, winner=choose(diffs),
                baselines={name: summary(rows) for name, rows in base_rows.items()},
                mechanisms=sorted({i for p in proposals.values() for i in p["variant"]["edits"]}))


def challenge(before, after):
    results = {name: contrasts(before[name], after[name]) for name in before}
    if any(r["missing"] or not r["paired"] for r in results.values()):
        verdict = "inconclusive"
    elif any(row["effect"]["mean"] <= 0 for row in results.values()):
        verdict = "refuted"
    else:
        verdict = "observed"
    return dict(evidence=results, verdict=verdict)


def question(analysis):
    chosen = analysis["winner"]
    mechanism = analysis["versions"][chosen]["variant"]["edits"][-1] if chosen else analysis["mechanisms"][0]
    return dict(edit=mechanism, rq=f"单独加入 {mechanism} 后，各起点在独立任务上的配对目标达成率是否都提高？",
                explanation="已观察的候选包含这项机制。需要把单项作用和其他改动分开检验。",
                alternative="表观收益可能依赖起点、任务或其他干预。",
                rule="先检查配对完整性。任一起点按任务等权计算的提升不大于零，即构成反例。")


def pilot(study, pack, files, analysis, rq):
    images = materialize(study, pack, "pilot")
    before, after = {}, {}
    for agent, base in analysis["initial"].items():
        edit = variant(pack, study.state["lock"], agent, [rq["edit"]])
        before[agent] = batch(study, pack, files, base, "pilot", "base-" + agent, images)
        after[agent] = batch(study, pack, files, edit, "pilot", "edit-" + agent, images)
    return challenge(before, after)


def propose_design(analysis, result):
    champion = analysis["winner"]
    if champion:
        plan = analysis["versions"][champion]["variant"]
        return dict(agent=plan["agent"], append=plan["edits"],
                    reason=f"{champion} 的完整配对验证提升最大。独立检验为 {result['verdict']}，不据此重选验证赢家。")
    return dict(agent=next(iter(analysis["initial"])), append=[],
                reason="没有完整配对且净提升的候选。保留原版。")


def final_plan(pack, lock, analysis, design):
    arms = {}
    for agent, base in analysis["initial"].items():
        arms["base-" + agent] = base
        arms["repeat-" + agent] = base
    for name, record in analysis["versions"].items():
        arms[name] = record["variant"]
    agent, edits = design["agent"], design["append"]
    arms["system"] = variant(pack, lock, agent, edits)
    repeat = "repeat-system"
    while repeat in arms:
        repeat += "-system"
    arms[repeat] = arms["system"]
    reference = "system" if edits else next(iter(analysis["versions"]))
    tested = arms[reference]
    interventions = tested["edits"]
    for i, edit in enumerate(interventions):
        arms["without-" + edit] = variant(pack, lock, tested["agent"], interventions[:i] + interventions[i+1:])
    return dict(arms=arms, seeds=pack.seeds, ablation_reference=reference, system_repeat=repeat,
                images={t.id: t.target_env.sha256 for _, t in pack.tasks("test")},
                design=design, lock=digest(lock))


def compare(plan, rows):
    arms = plan["arms"]
    metrics = {name: summary(group) for name, group in rows.items()}
    paired = {}
    for name, arm in arms.items():
        if not name.startswith("base-"):
            ref = plan["ablation_reference"] if name.startswith("without-") else "base-" + arm["agent"]
            if name == plan["system_repeat"]:
                ref = "system"
            paired[name] = dict(reference=ref, **contrasts(rows[ref], rows[name]))
    return dict(metrics=metrics, paired=paired,
                against_all={name: contrasts(rows[name], rows["system"]) for name in rows if name.startswith("base-")})


def assess(study, pack, files, plan):
    images = materialize(study, pack, "test")
    rows = {}
    for name, arm in plan["arms"].items():
        print(f"  held-out · {name}", flush=True)
        rows[name] = batch(study, pack, files, arm, "test", name, images)
    return compare(plan, rows)


def incomplete(study):
    return any(row["status"] not in {"ok", "interrupted"} and row["reserve"]["episodes"]
               for row in study.state["ledger"])


def run(study):
    from .report import render

    if study.state["status"] in CLOSED or study.state["status"] == "waiting":
        return
    interrupt(study)
    pack = EpisodePack.model_validate(study.get("pack.json"))
    files = study.get("assets.json")
    lock = study.state["lock"]
    require(runtime_lock(pack, files) == lock, "Runtime changed: use the pinned code to resume")
    if any(a.model.provider != "local" for a in pack.agents):
        require(study.options["engine"] == "claude", "Live engine is disabled")
        claude.credential()
    study.state.update(status="running")
    study.save("started")
    agents = [a.id for a in pack.agents]
    if study.options["engine"] == "offline":
        control = study.step("calibration.json", lambda: calibrate(study, pack, files, agents))
        study.state["status"] = "calibrated" if control["passed"] else "invalid"
        study.save("self_check")
        if not control["passed"]:
            raise Stop("Neutral check failed. Inspect calibration.json")
        return
    scope = checkpoint(study, "scope", dict(agents=agents, reason="使用任务包中登记的可接入起点。"))
    if scope is None:
        return
    control = study.step("calibration.json", lambda: calibrate(study, pack, files, scope["agents"]))
    if not control["passed"]:
        study.state["status"] = "invalid"
        study.save("instrument_failed")
        raise Stop("Neutral check failed. Inspect calibration.json")
    analysis = study.step("analysis.json", lambda: train(study, pack, files, scope["agents"]))
    if not analysis["mechanisms"]:
        if not study.has("report.md"):
            study.put("report.md", "# 证据不足\n\n所有开发集执行都缺少有效结果。详见 attempts。")
        study.state["status"] = "insufficient"
        study.save("insufficient")
        return
    rq = checkpoint(study, "question", question(analysis))
    if rq is None:
        return
    result = study.step("pilot.json", lambda: pilot(study, pack, files, analysis, rq))
    design = checkpoint(study, "design", propose_design(analysis, result))
    if design is None:
        return
    plan = study.step("frozen.json", lambda: final_plan(pack, lock, analysis, design))
    final = study.step("results.json", lambda: assess(study, pack, files, plan))
    if not study.has("report.md"):
        study.put("report.md", render(study, pack, analysis, rq, result, plan, final))
    study.state["status"] = "insufficient" if incomplete(study) else "complete"
    study.save("finished")
