"""Use installed optimizers on paired, already measured development trajectories."""
import contextlib
import io

from ..optim import Trial
from ..registry import resolve
from .metrics import index
from .selection import by_coverage


class CachedTrial(Trial):
    """GEPA and GRASP can request either candidate many times without new episodes."""

    def __init__(self, family, edit, before, after):
        self.updater_task_family = family
        self.marker = f"APPLY[{edit}]"
        self.samples_by_split = {"dev": [], "val": []}
        self.events = []
        self.scores = {}
        tasks = sorted({k[:2] for k in before})
        validation = set(tasks[-max(1, len(tasks) // 4):])
        for i, key in enumerate(sorted(before)):
            label = "val" if key[:2] in validation else "dev"
            self.samples_by_split[label].append({"id": str(i), "instruction": str(i)})
            self.scores[str(i)] = (before[key]["metrics"]["goal"], after[key]["metrics"]["goal"])

    def execute(self, index, candidate):
        enabled = self.marker in candidate
        result = self.scores[index][enabled]
        self.events.append(dict(index=index, enabled=enabled, goal=result))
        return str(result)

    def evaluate(self, sample, rollout):
        return rollout.answer == "1"


class Native:
    def __init__(self, method):
        self.method = method

    def __call__(self, data):
        return by_coverage(data)

    def screen(self, family, edit, before, after):
        if len({k[:2] for k in before}) < 2:
            return dict(accepted=None, reason="insufficient_dev_tasks")
        trial = CachedTrial(family, edit, before, after)
        with contextlib.redirect_stdout(io.StringIO()):
            accepted = resolve("text", self.method)(trial)
        measured = any(e["enabled"] for e in trial.events)
        return dict(accepted=bool(accepted) if measured else None,
                    reason="native" if measured else "candidate_not_evaluated", events=trial.events)


def screen(method, family, edit, before, after):
    left, right = index(before), index(after)
    if left.keys() != right.keys() or any(r["status"] != "ok" for r in [*before, *after]):
        return dict(accepted=None, reason="incomplete_pairs")
    procedure = resolve("episode", method)
    if isinstance(procedure, Native):
        return procedure.screen(family, edit, left, right)
    return dict(accepted=True, reason="pass_to_validation")
