"""Strict, versioned input contract for closed-world, locally scored episodes."""
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from ..registry import resolve
from ..claude import MODEL
from ..spec import Key, Split, digest

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
SHA = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Positive = Annotated[int, Field(gt=0)]
Seed = Annotated[int, Field(ge=0, le=2147483647)]


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Image(Spec):
    image: Text
    sha256: SHA


class Task(Spec):
    id: Key
    split: Split
    goal: Text
    input_digest: SHA
    target_env: Image
    repeats: Annotated[int, Field(ge=3)] = 3


class Model(Spec):
    name: Key
    provider: Literal["local", "claude_digit"] = "local"
    weights: Text | None = None
    predictor: Text | None = None
    fine_tuned_from: SHA | None = None

    @model_validator(mode="after")
    def binding(self):
        if self.provider == "local":
            if not self.weights or not self.predictor:
                raise ValueError("A local model requires a predictor and frozen weights")
        elif self.name != MODEL or self.weights or self.predictor or self.fine_tuned_from:
            raise ValueError("Claude digit service takes only its pinned model identifier")
        return self


class Framework(Spec):
    name: Text
    source: Text
    commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    bundle: Text
    sha256: SHA


class Baseline(Spec):
    id: Key
    source: Text
    slot: Literal["B1", "B2", "B3"]
    harness: Text
    framework: Framework | None = None
    model: Model
    config: dict
    stages: list[Key] = Field(min_length=1)

    @model_validator(mode="after")
    def contract(self):
        if self.slot == "B3" and not self.model.fine_tuned_from:
            raise ValueError("B3 needs a fitted model, parent fingerprint and a harness")
        if len(set(self.stages)) != len(self.stages) or (self.slot == "B2" and len(self.stages) < 2):
            raise ValueError("Distinct stage labels required for multi-stage agents")
        return self


class Probe(Spec):
    probe: Text
    expect: Text


class Intervention(Spec):
    id: Key
    kind: Literal["prompt", "skill", "policy", "memory"]
    content: Text
    verify: Probe
    addresses: Key | None = None


class Limits(Spec):
    wall_s: Positive = 1800
    tokens: Positive = 200000
    max_turns: Positive = 128


class Budget(Spec):
    agent_tokens: Positive
    optimizer_tokens: Positive
    wall_s: Positive
    episodes: Positive


class Benchmark(Spec):
    id: Key
    source: Text
    license: Text
    license_checked: Literal[True]
    reproducible: Literal[True]
    protocol: Text
    environment: Text
    success_check: Text
    tasks: list[Task]
    neutral: dict


class EpisodePack(Spec):
    schema_version: Literal[2]
    domain: Text
    description: Text
    updater_task_family: Key
    agents: list[Baseline] = Field(min_length=1)
    benchmarks: list[Benchmark] = Field(min_length=1)
    interventions: list[Intervention] = Field(min_length=1)
    optimizers: list[Key] = Field(min_length=1)
    seeds: list[Seed] = Field(default_factory=lambda: [17, 31, 53], min_length=3)
    budget: Budget
    episode: Limits = Field(default_factory=Limits)
    min_tasks: dict[Split, Positive] = Field(default_factory=lambda: {
        "dev": 4, "validation": 3, "pilot": 3, "test": 10,
    })

    @model_validator(mode="after")
    def protocol(self):
        if set(self.min_tasks) != {"dev", "validation", "pilot", "test"}:
            raise ValueError("All four split thresholds required")
        if self.min_tasks["test"] < 10:
            raise ValueError("Episode studies require at least ten held-out tasks")
        tasks = [t for b in self.benchmarks for t in b.tasks]
        groups = (self.agents, self.benchmarks, self.interventions, tasks)
        for group in groups:
            if len({x.id.casefold() for x in group}) != len(group):
                raise ValueError("Repeated identifier, including across task splits")
        if len(set(self.seeds)) != len(self.seeds) or len(set(self.optimizers)) != len(self.optimizers):
            raise ValueError("Seeds and optimization methods must be unique")
        for method in self.optimizers:
            resolve("episode", method)
        for b in self.benchmarks:
            for part, minimum in self.min_tasks.items():
                if sum(t.split == part for t in b.tasks) < minimum:
                    raise ValueError(f"{b.id} needs {minimum} tasks in {part}")
        seen, images, digests = {}, {}, {}
        for t in tasks:
            if t.repeats > len(self.seeds):
                raise ValueError(f"Too few distinct seeds for {t.id}")
            if seen.setdefault(t.input_digest, t.split) != t.split:
                raise ValueError("Input digest crosses split boundaries")
            key, checksum = t.target_env.image, t.target_env.sha256
            if images.setdefault(key, (t.split, checksum)) != (t.split, checksum):
                raise ValueError("An image must belong to one partition and have one digest")
            if digests.setdefault(checksum, (t.split, key)) != (t.split, key):
                raise ValueError("Images cannot be aliased or reused across partitions")
        return self

    def tasks(self, split):
        return [(b, t) for b in self.benchmarks for t in b.tasks if t.split == split]

    def arm(self, name):
        return next(a for a in self.agents if a.id == name)

    def intervention(self, name):
        return next(i for i in self.interventions if i.id == name)

    def paths(self):
        for agent in self.agents:
            yield agent.harness
            if agent.framework:
                yield agent.framework.bundle
            if agent.model.provider == "local":
                yield from (agent.model.weights, agent.model.predictor)
        for change in self.interventions:
            yield change.content
        for bench in self.benchmarks:
            yield from (bench.environment, bench.success_check)


def load_asset(root, rel):
    path = (root / rel).resolve(strict=True)
    if Path(rel).is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Assets must be regular files inside the pack directory")
    if path.suffix not in {".js", ".json", ".txt", ".md"} or path.stat().st_size > 8_000_000:
        raise ValueError("Unsupported asset type or size")
    return path.read_bytes().decode("utf-8")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def snapshot(root, pack):
    images = {t.target_env.image for b in pack.benchmarks for t in b.tasks}
    paths = set(pack.paths())
    if {(root / path).resolve() for path in images} & {(root / path).resolve() for path in paths}:
        raise ValueError("Image cannot be used as a runtime asset")
    files = {f: load_asset(root, f) for f in sorted(paths)}
    if any(not val.strip() for val in files.values()):
        raise ValueError("Empty runtime asset")
    for agent in pack.agents:
        if agent.framework and sha(files[agent.framework.bundle]) != agent.framework.sha256:
            raise ValueError(f"Framework checksum mismatch for {agent.id}")
        if agent.model.provider != "local":
            continue
        body = json.loads(files[agent.model.weights])
        if not isinstance(body, dict) or body.get("model") != agent.model.name:
            raise ValueError(f"Model identity mismatch for {agent.id}")
        if agent.slot == "B3" and body.get("fine_tuned_from") != agent.model.fine_tuned_from:
            raise ValueError("Wrong B3 parent fingerprint")
    return files


def runtime_lock(pack, files):
    root = Path(__file__).parent.parent
    paths = [*sorted((root / "episodes").glob("*.py")),
             *(root / f"{m}.py" for m in ("spec", "registry", "journal", "pipeline", "research", "claude", "optim"))]
    return dict(pack=digest(pack.model_dump()), files={p: sha(v) for p, v in files.items()},
                images={t.id: t.target_env.sha256 for b in pack.benchmarks for t in b.tasks},
                runner_hash=digest({str(p.relative_to(root)): sha(p.read_text()) for p in paths}),
                python=platform.python_version(), sdk=version("claude-agent-sdk"), quickjs=version("quickjs-ng"),
                gepa=version("gepa"), grasp=version("grasp-skills"))


def variant(pack, lock, agent, edits):
    baseline = pack.arm(agent)
    payload = dict(baseline=baseline.model_dump(), seeds=pack.seeds, runner_hash=lock["runner_hash"],
                   runtime=[lock["python"], lock["sdk"], lock["quickjs"]],
                   images=lock["images"], limits=pack.episode.model_dump(),
                   repeats={t.id: t.repeats for b in pack.benchmarks for t in b.tasks},
                   interventions=[pack.intervention(i).model_dump() for i in edits],
                   protocol=[(b.id, b.protocol) for b in pack.benchmarks])
    assets = [baseline.harness]
    if baseline.framework:
        assets.append(baseline.framework.bundle)
    if baseline.model.provider == "local":
        assets.extend([baseline.model.weights, baseline.model.predictor])
    assets.extend(pack.intervention(i).content for i in edits)
    for bench in pack.benchmarks:
        assets.extend([bench.environment, bench.success_check])
    payload["files"] = {f: lock["files"][f] for f in assets}
    return {"agent": agent, "edits": edits, "version": digest(payload)}
