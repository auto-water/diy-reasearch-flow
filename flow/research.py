"""Constrained research decisions. Development evidence can propose, never grade."""
from .evaluate import cases
from .spec import local_predict


def require(ok, message="Decision does not match the study contract"):
    if not ok:
        raise ValueError(message)


def subset(items, universe, *, empty=False):
    require(isinstance(items, list) and (items or empty))
    require(all(isinstance(i, str) and i in universe for i in items))
    require(len(items) == len(set(items)))
    return items


def note(obj, key):
    text = obj.get(key)
    require(isinstance(text, str) and 0 < len(text.strip()) <= 1600, f"Expected short text in {key}")
    return text.strip()


def scope(study, pack):
    available = [a.id for a in pack.agents if not a.unavailable]
    if not available:
        return {"agents": [], "reason": "没有可执行的基线。"}

    def validate(obj):
        return dict(agents=subset(obj.get("agents"), available), reason=note(obj, "reason"))

    return study.decide(
        "scope", 'Choose a nonempty reproducible subset of agents for this domain. No quota. '
        'Do not pick unavailable agents. Include distinct behaviors; justify omissions. '
        'Return {"agents":["id"], "reason":"brief Chinese justification"}.',
        pack.inventory(), lambda: dict(agents=available, reason="覆盖所有已声明可运行的起点。"), validate)


def propose(study, pack, number, trials):
    dev = cases(pack, "dev")
    options, records = {}, []
    for key, trial in trials.items():
        edits = trial["edits"]
        eligible = [e for e in pack.edits if e not in edits and e not in trial["tried"]]
        if not eligible:
            continue
        options[key] = eligible
        errors = [dict(input=dev[r["case"]].input, expected=dev[r["case"]].target,
                       actual=r["prediction"], trace=r["trace"]) for r in trial["dev"]["rows"] if not r["score"]]
        records.append(dict(key=key, enabled=edits, remaining=eligible, errors=errors[:6],
                            correct=len(dev)-len(errors), n=len(dev), previous=trial["history"]))

    if not options:
        return {}

    def offline():
        # The demo uses an exhaustive local rule screen on development examples only.
        def value(key, edit):
            if study.options["runner"]:
                return 0
            t = trials[key]
            return sum(local_predict(t["agent"], c.input, [*t["edits"], edit])["output"] == c.target
                       for c in dev.values())
        return {"choose": {key: max(opts, key=lambda e: value(key, e)) for key, opts in options.items()},
                "why": "按开发集修复数选取，外部执行器按声明顺序提议。"}

    def validate(obj):
        selected = obj.get("choose")
        require(isinstance(selected, dict) and set(selected) == set(options))
        require(all(selected[key] in choices for key, choices in options.items()))
        return {"choose": selected, "why": note(obj, "why")}

    answer = study.decide(
        f"propose-{number}", 'Use observed errors to propose ONE extra edit per key, only from its remaining array. '
        'Keep keys verbatim. Prefer the same intervention across methods for comparable evidence when appropriate. '
        'Return {"choose":{"key":"edit_id"},"why":"brief evidence and possible regression"}.',
        dict(goal=pack.description, edits=pack.edits, trials=records), offline, validate)
    return answer["choose"]


def contrasts(left, right):
    base = {r["case"]: r["score"] for r in left["rows"]}
    new = {r["case"]: r["score"] for r in right["rows"]}
    require(base.keys() == new.keys(), "Unpaired results")
    return dict(fixed=[i for i in base if new[i] > base[i]],
                lost=[i for i in base if new[i] < base[i]],
                delta=sum(new.values())-sum(base.values()), n=len(base))


def question(study, pack, analysis):
    candidates = analysis["mechanisms"]

    def validate(obj):
        require(obj.get("edit") in candidates)
        return {**{k: note(obj, k) for k in ["rq", "explanation", "alternative"]},
                "edit": obj["edit"], "rule": "独立 pilot 中，对每个可接入基线单独追加该改动，"
                "要求各基线净修复数均大于零。任一基线无改善即可反驳。"}

    def offline():
        e = max(candidates, key=lambda x: (len(candidates[x]["retained_by"]),
                                           len(candidates[x]["tested_by"])))
        return dict(edit=e, rq=f"将 {e} 单独追加到可接入基线后，是否在独立样本上均有净改善？",
                    explanation=f"{pack.edits[e]} 可能修复多个起点共有的失败。",
                    alternative="已有提升可能依赖其他改动的组合或仅适用于开发样本。")

    return study.decide(
        "question", 'From observed differences or failed attempts choose ONE tested edit in mechanisms. '
        'Form a falsifiable question asking whether appending only this edit to each eligible ORIGINAL agent '
        'yields strictly positive net fixes on new pilot examples for ALL eligible agents. Include an alternative '
        'explanation. Do not claim transfer or significance. Return '
        '{"edit":"id","rq":"...","explanation":"...","alternative":"..."}.',
        dict(goal=pack.description, meanings=pack.edits, observed=analysis), offline, validate)


def design(study, pack, analysis, pilot, rq):
    bases = analysis["initial"]
    eligible = list(analysis["mechanisms"])

    def validate(obj):
        agent = obj.get("agent")
        require(agent in bases)
        extra = subset(obj.get("append"), [e for e in eligible if e not in bases[agent]], empty=True)
        return dict(agent=agent, append=extra, reason=note(obj, "reason"))

    def offline():
        best = max(analysis["versions"].values(), key=lambda v: v["accuracy"])
        agent = best["agent"]
        apply = list(best["edits"])
        for e, item in analysis["mechanisms"].items():
            if item["retained_by"] and e not in apply:
                apply.append(e)
        return dict(agent=agent, append=apply[len(bases[agent]):],
                    reason="以验证集表现最好的版本为起点，尝试合并其他方法留下的改动。")

    return study.decide(
        "design", 'Design one executable candidate before the final test. Choose one initial agent and '
        'an ordered subset of measured mechanism IDs to append. Exclude edits already in its initial list. '
        'Consider complementary fixes, regressions and the pilot. Empty append is allowed. Return '
        '{"agent":"agent_id","append":["edit_id"],"reason":"Chinese explanation, under 150 characters"}.',
        dict(goal=pack.description, edits=pack.edits, evidence=analysis, question=rq, pilot=pilot),
        offline, validate)
