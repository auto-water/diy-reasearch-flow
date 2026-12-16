"""Run the same study interactively or unattended. Only committed checkpoints are reused."""
import contextlib
import io
from pathlib import Path
import hashlib

from . import research
from .evaluate import evaluate
from .journal import Stop, now
from .optim import optimize
from .spec import Pack


def checkpoint(study, gate, value):
    study.step(f"{gate}.json", lambda: value)
    if gate not in study.state["approvals"]:
        if study.options["mode"] == "semi":
            study.state.update(status="waiting", gate=gate)
            study.save("waiting", gate=gate)
            return None
        study.state["approvals"][gate] = dict(actor="automatic", at=now(), decision=value)
        study.save("automatic", gate=gate)
    return study.state["approvals"][gate]["decision"]


def approve(study, gate, changes=None, feedback=""):
    state = study.state
    if state["status"] != "waiting" or state.get("gate") != gate:
        raise Stop(f"Not waiting for {gate}")
    proposal = study.get(gate + ".json")
    decision = proposal.copy()
    if changes is not None:
        allowed = {"scope": {"agents", "reason"}, "question": {"rq", "explanation", "alternative"},
                   "design": {"agent", "append", "reason"}}[gate]
        research.require(isinstance(changes, dict) and changes.keys() <= allowed,
                         f"Allowed override fields for {gate}: {sorted(allowed)}")
        decision.update(changes)
        if gate == "scope":
            options = [a["id"] for a in study.get("pack.json")["agents"] if not a.get("unavailable")]
            research.subset(decision["agents"], options)
        if gate == "design":
            analysis = study.get("analysis.json")
            base = decision["agent"]
            research.require(base in analysis["initial"])
            initial = analysis["initial"][base]
            blocked = initial["edits"] if isinstance(initial, dict) else initial
            research.subset(decision["append"], [e for e in analysis["mechanisms"] if e not in blocked], empty=True)
        for field in allowed - {"agents", "append"}:
            research.note(decision, field)
    state["approvals"][gate] = dict(actor="human", at=now(), decision=decision, feedback=feedback)
    state.update(status="ready", gate=None)
    study.save("approved", gate=gate)


def train(study, pack, selected):
    initial, failed, active, mechanisms, versions = {}, {}, {}, {}, {}
    for item in pack.agents:
        name = item.id
        if name not in selected:
            failed[name] = item.unavailable or "未入选本轮研究，见 scope.json"
            continue
        dev = evaluate(study, pack, name, item.initial, "dev", f"base-{name}-dev")
        if dev["status"] != "ok":
            failed[name] = dev["reason"]
            continue
        val = evaluate(study, pack, name, item.initial, "validation", f"base-{name}-val")
        if val["status"] != "ok":
            failed[name] = val["reason"]
            continue
        initial[name] = item.initial
        versions[f"base-{name}"] = dict(agent=name, edits=item.initial, accuracy=val["accuracy"])
        for method in pack.optimizers:
            active[f"{method}-{name}"] = dict(method=method, agent=name, edits=item.initial,
                                               dev=dev, tried=[], history=[])
    history = []
    for iteration in range(1, study.options["rounds"] + 1):
        edits = research.propose(study, pack, iteration, active)
        for key, edit in edits.items():
            t = active[key]
            agent, method = t["agent"], t["method"]
            t["tried"].append(edit)
            name = f"{key}-r{iteration}"

            def run():
                with contextlib.redirect_stdout(io.StringIO()):
                    return optimize(study, pack, method, agent, t["edits"], edit)

            result = study.step(f"search/{name}.json", run)
            if result["status"] != "ok":
                failed[name] = result["reason"]
                del active[key]
                continue
            usage = mechanisms.setdefault(edit, dict(tested_by=[], retained_by=[]))
            if agent not in usage["tested_by"]:
                usage["tested_by"].append(agent)
            accepted = result["accepted"]
            record = dict(id=name, agent=agent, edit=edit, accepted=accepted, calls=len(result["events"]))
            history.append(record)
            t["history"].append(record)
            if accepted:
                dev = evaluate(study, pack, agent, result["edits"], "dev", name + "-dev")
                val = evaluate(study, pack, agent, result["edits"], "validation", name + "-val")
                if dev["status"] != "ok" or val["status"] != "ok":
                    failed[name] = "候选复评失败，详见 trials"
                    del active[key]
                    continue
                if agent not in usage["retained_by"]:
                    usage["retained_by"].append(agent)
                record["contrast"] = research.contrasts(study.get(f"trials/base-{agent}-val.json"), val)
                t.update(edits=result["edits"], dev=dev)
                versions[name] = dict(agent=agent, edits=result["edits"], accuracy=val["accuracy"])
    return dict(initial=initial, failures=failed, history=history, mechanisms=mechanisms, versions=versions)


def pilot(study, pack, analysis, question):
    evidence, missing = {}, {}
    edit = question["edit"]
    for agent, base in analysis["initial"].items():
        if edit in base:
            continue
        old = evaluate(study, pack, agent, base, "pilot", "pilot-base-" + agent)
        new = evaluate(study, pack, agent, base + [edit], "pilot", "pilot-edit-" + agent)
        if old["status"] != "ok" or new["status"] != "ok":
            missing[agent] = old.get("reason") or new["reason"]
        else:
            evidence[agent] = research.contrasts(old, new)
    if any(v["delta"] <= 0 for v in evidence.values()):
        verdict = "refuted"
    elif missing or not evidence:
        verdict = "inconclusive"
    else:
        verdict = "observed"
    return dict(verdict=verdict, edit=edit, evidence=evidence, missing=missing)


def final_plan(analysis, design):
    agent = design["agent"]
    base = analysis["initial"][agent]
    extras = design["append"]
    plan = {k: dict(agent=v["agent"], edits=v["edits"], role="base" if k.startswith("base-") else "optimized")
            for k, v in analysis["versions"].items()}
    plan["system"] = dict(agent=agent, edits=base + extras, role="system")
    for i, edit in enumerate(extras):
        plan["without-" + edit] = dict(agent=agent, edits=base + extras[:i] + extras[i+1:], role="ablation")
    for name, edits in analysis["initial"].items():
        plan["repeat-" + name] = dict(agent=name, edits=edits, role="repeat")
    return plan


def test(study, pack, plan):
    scores, failures, successes = {}, {}, {}
    for name, conf in plan.items():
        trial = evaluate(study, pack, conf["agent"], conf["edits"], "test", "test-" + name)
        if trial["status"] != "ok":
            failures[name] = trial["reason"]
            continue
        wins = [row["case"] for row in trial["rows"] if row["score"]]
        scores[name] = dict(accuracy=trial["accuracy"], correct=len(wins), n=len(trial["rows"]),
                            version=trial["version"])
        if conf["role"] in ("base", "optimized"):
            successes[name] = wins
    oracle = sorted({case for wins in successes.values() for case in wins})
    return dict(scores=scores, failures=failures, oracle_cases=oracle, n=sum(c.split == "test" for b in pack.benchmarks for c in b.cases))


def run(study):
    from .report import make_report

    if study.state["status"] in {"complete", "insufficient", "stopped", "waiting"}:
        return
    pack = Pack.model_validate(study.get("pack.json"))
    if study.options["runner"]:
        sha = hashlib.sha256(Path(study.options["runner"]).read_bytes()).hexdigest()
        research.require(sha == study.options["runner_hash"], "The external runner changed. Start a new study.")
    study.state.update(status="running")
    study.save("started")
    proposed = research.scope(study, pack)
    scope = checkpoint(study, "scope", proposed)
    if not scope:
        return
    analysis = study.step("analysis.json", lambda: train(study, pack, scope["agents"]))
    if not analysis["mechanisms"]:
        if not study.has("report.md"):
            study.put("report.md", make_report(study, pack, analysis))
        study.state.update(status="insufficient")
        study.save("insufficient")
        return
    question = checkpoint(study, "question", research.question(study, pack, analysis))
    if not question:
        return
    result = study.step("pilot.json", lambda: pilot(study, pack, analysis, question))
    proposal = research.design(study, pack, analysis, result, question)
    design = checkpoint(study, "design", proposal)
    if not design:
        return
    plan = study.step("frozen.json", lambda: final_plan(analysis, design))
    final = study.step("results.json", lambda: test(study, pack, plan))
    if not study.has("report.md"):
        study.put("report.md", make_report(study, pack, analysis, question, result, design, final))
    complete = not final["failures"] and not result["missing"]
    study.state.update(status="complete" if complete else "insufficient")
    study.save("finished")
