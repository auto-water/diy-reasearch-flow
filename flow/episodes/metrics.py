"""Aggregate only measured episodes, keeping all task/seed identities."""
import random
import time
from collections import Counter, defaultdict
from statistics import fmean

from .worker import Context

STATUSES = {"ok", "env_unreachable", "budget_exhausted", "agent_error"}


def score(checker, artifacts, claimed):
    verdict = Context(checker, time.monotonic() + 2).call("success_check", artifacts)
    if not isinstance(verdict, dict) or type(verdict.get("goal")) is not bool:
        raise ValueError("success_check must return a boolean goal")
    stages = verdict.get("stages")
    if not isinstance(stages, dict) or not stages or not all(
            type(x) in (int, float) and 0 <= x <= 1 for x in stages.values()):
        raise ValueError("Expected non-empty stage fractions in [0, 1]")
    truth, predicted = verdict["labels"], claimed["labels"]
    for items in (truth, predicted):
        if not isinstance(items, list) or not all(isinstance(s, str) for s in items):
            raise ValueError("Expected arrays of label strings")
    truth, predicted = set(truth), set(predicted)
    hits = len(truth & predicted)
    return {"goal": int(verdict["goal"]), "stages": stages, "partial": fmean(stages.values()),
            "precision": hits / len(predicted) if predicted else float(not truth),
            "recall": hits / len(truth) if truth else 1.0}


def key(row):
    return row["benchmark"], row["task"], row["seed"]


def index(records):
    indexed = {key(r): r for r in records}
    if len(indexed) != len(records):
        raise ValueError("Duplicate task and seed in a single arm")
    return indexed


def estimate(items):
    # Resample whole tasks, keeping their replicates together. Each task gets equal weight.
    by_task = defaultdict(list)
    for identity, value in items:
        by_task[identity[:2]].append(value)
    means = [fmean(by_task[k]) for k in sorted(by_task)]
    if not means:
        return {"mean": None, "ci95": None, "tasks": 0}
    interval = None
    if len(means) > 1:
        rng = random.Random(20261216)
        draws = sorted(fmean(rng.choices(means, k=len(means))) for _ in range(2000))
        interval = [draws[49], draws[1949]]
    return {"mean": fmean(means), "ci95": interval, "tasks": len(means)}


def summary(rows):
    measured = {k: row["metrics"] for k, row in index(rows).items() if row["status"] == "ok"}
    breakdown = dict(Counter(row["status"] for row in rows))
    stages = defaultdict(list)
    for k, metrics in measured.items():
        for label, value in metrics["stages"].items():
            stages[(k[0], label)].append((k, value))
    stats = {name: estimate([(k, m[name]) for k, m in measured.items()])
             for name in ("goal", "partial", "precision", "recall")}
    return dict(status=breakdown, measured=len(measured), missing=len(rows)-len(measured), **stats,
                stages={f"{b}/{s}": estimate(values) for (b, s), values in sorted(stages.items())})


def contrasts(before, after):
    left, right = index(before), index(after)
    fixed, lost, missing, diffs = [], [], [], []
    for identity in sorted(left.keys() | right.keys()):
        a, b = left.get(identity), right.get(identity)
        if not a or not b or a["status"] != "ok" or b["status"] != "ok":
            missing.append(list(identity))
            continue
        delta = b["metrics"]["goal"] - a["metrics"]["goal"]
        diffs.append((identity, delta))
        if delta:
            (fixed if delta > 0 else lost).append(list(identity))
    return dict(fixed=fixed, lost=lost, missing=missing, paired=len(diffs), effect=estimate(diffs),
                net=len(fixed)-len(lost) if diffs else None)
