"""One bounded proposal per optimizer and round. Actual optimizer selection stays native."""
import json
import re
import tempfile
from pathlib import Path

from gepa.optimize_anything import EngineConfig, GEPAConfig, ReflectionConfig, optimize_anything
from grasp import Rollout, Task, run_grasp

from .evaluate import Unavailable, cases, predict
from .journal import Stop
from .registry import resolve


class Trial(Task):
    def __init__(self, study, pack, agent, current, edit):
        self.updater_task_family = pack.updater_task_family
        self.study, self.agent = study, agent
        self.current, self.edit = current, edit
        self.marker = f"APPLY[{edit}]"
        self.items = {}
        self.samples_by_split = {}
        self.events = []
        self.failure = None
        for split, label in [("dev", "dev"), ("validation", "val")]:
            samples = []
            for key, case in cases(pack, split).items():
                ix = str(len(self.items))
                self.items[ix] = key, case
                samples.append(dict(id=ix, instruction=ix))
            self.samples_by_split[label] = samples

    def samples(self, split):
        return self.samples_by_split[split]

    def execute(self, index, candidate):
        key, item = self.items[index]
        enabled = self.marker in candidate
        edits = [*self.current, self.edit] if enabled else self.current
        if self.failure:
            raise self.failure
        try:
            self.study.reserve(1)
            result = predict(self.study.options["runner"], self.agent, item.input, edits)
        except (Unavailable, Stop) as exc:
            self.failure = exc
            raise
        self.events.append(dict(case=key, edits=edits, candidate=enabled, **result,
                                score=int(result["output"] == item.target)))
        return result["output"]

    def rollout(self, sample, agent):
        history = [dict(role="user", content="FLOW_INPUT " + sample["id"])]
        pred = agent.inference(history)
        return Rollout(history=history, agent_actions=[pred], answer=pred)

    def evaluate(self, sample, rollout):
        return rollout.answer == self.items[sample["id"]][1].target


def gepa(trial):
    def evaluate(candidate, example):
        pred = trial.execute(example["id"], candidate)
        return float(trial.evaluate(example, Rollout(answer=pred))), {"prediction": pred}

    def propose(*args, **kwargs):
        return chr(96) * 3 + "\n" + trial.marker + "\n" + chr(96) * 3

    dev, val = trial.samples("dev"), trial.samples("val")
    result = optimize_anything(
        seed_candidate="BASE", evaluator=evaluate, dataset=dev, valset=val,
        config=GEPAConfig(
            engine=EngineConfig(parallel=False, max_candidate_proposals=1,
                                use_cloudpickle=False, max_metric_calls=2 * (len(dev) + len(val)) + 2),
            reflection=ReflectionConfig(reflection_lm=propose, reflection_minibatch_size=len(dev))))
    return trial.marker in result.best_candidate


class GraspBackend:
    # GRASP constructs the provider by module path. A process runs one trial at a time.
    active = None

    def inference(self, history, tools=None):
        text = history[-1]["content"]
        last = text.splitlines()[-1]
        if last.startswith("FLOW_INPUT "):
            return self.active.execute(last.split()[-1], text)
        if text.startswith("Classify each"):
            ids = re.findall(r'"(\d+)": instruction', text)
            return json.dumps(dict(labels={i: "missing_postprocessing_step" for i in ids}, new_labels={}))
        if text.startswith("You are diagnosing"):
            return json.dumps({i: "missing postprocessing step" for i in re.findall(r'"(\d+)": label', text)})
        return json.dumps([dict(action="ADD", name="postprocess", description="Transform input",
                                content=self.active.marker)])


def grasp(trial):
    with tempfile.TemporaryDirectory() as root:
        config = Path(root) / "config.yaml"
        size = len(trial.samples("dev"))
        settings = dict(agent={"module": __name__ + ".GraspBackend"}, skills={"base_dir": root + "/base"},
                        cycle=dict(epochs=1, update_every=size, grpo_k=1, grpo_eval_n=size,
                                   batch_concurrency=1, run_baseline=True, seed=0))
        config.write_text(json.dumps(settings))
        GraspBackend.active = trial
        try:
            run = run_grasp(trial, config, run_name="round", overrides=[f"output_dir={root}"])
            return any(trial.marker in p.read_text() for p in (run / "skills/learned").glob("*.md"))
        finally:
            GraspBackend.active = None


def optimize(study, pack, method, agent, current, edit):
    trial = Trial(study, pack, agent, current, edit)
    try:
        accepted = resolve("text", method)(trial)
    except Exception:
        if not trial.failure:
            raise
    if isinstance(trial.failure, Stop):
        raise trial.failure
    tested = any(row["candidate"] for row in trial.events)
    if trial.failure or not tested:
        return dict(status="unavailable", reason=str(trial.failure or "no candidate execution"),
                    agent=agent, method=method, edit=edit, events=trial.events)
    return dict(status="ok", agent=agent, method=method, edit=edit, accepted=bool(accepted),
                edits=[*current, edit] if accepted else current, events=trial.events)
