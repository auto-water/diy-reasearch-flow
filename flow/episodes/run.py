"""Launch one disposable worker, with one observation source, per episode."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..journal import Stop
from .. import claude
from ..spec import digest
from .ledger import finish, reserve
from .metrics import score
from .spec import load_asset, sha
from . import worker


def materialize(study, pack, split):
    if split == "test" and not study.has("frozen.json"):
        raise Stop("Test environments are sealed until the final plan is frozen")
    sources = {}
    for _, task in pack.tasks(split):
        key = task.target_env.image
        if key in sources:
            continue
        path = "images/" + task.target_env.sha256 + ".json"
        if study.has(path):
            sources[key] = study.get(path)
        else:
            content = load_asset(Path(study.options["pack_root"]), key)
            if sha(content) != task.target_env.sha256:
                raise Stop(f"Image digest mismatch for {task.id}")
            data = json.loads(content)
            ids = {t.id for _, t in pack.tasks(split) if t.target_env.image == key}
            if set(data) != ids:
                raise Stop(f"Image inventory does not match {split}")
            sources[key] = study.put(path, {"raw": content})
    images = {k: json.loads(v["raw"]) for k, v in sources.items()}
    result = {}
    for _, task in pack.tasks(split):
        row = images[task.target_env.image][task.id]
        if digest(row["input"]) != task.input_digest:
            raise Stop(f"Input digest mismatch for {task.id}")
        result[task.id] = row
    return result


def invoke(job, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, path.open("xb") as output:
        environment = {"LANG": "C", "PATH": os.defpath}
        if job["provider"] == "claude_digit":
            environment["CODERELAY_2_API_KEY"] = claude.credential()
        with subprocess.Popen([sys.executable, "-IB", str(Path(worker.__file__).resolve())],
                              stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL, cwd=tmp,
                              env=environment, start_new_session=True) as proc:
            try:
                proc.communicate(json.dumps(job, allow_nan=False).encode(),
                                 timeout=job["request"]["budget"]["wall_s"])
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if isinstance(exc, KeyboardInterrupt):
                    raise
                return dict(status="budget_exhausted", reason="wall_timeout")
    if proc.returncode:
        return dict(status="agent_error", reason="worker_exit")
    try:
        last = json.loads(path.read_bytes().splitlines()[-1])
        if last["event"] == "result":
            return last["result"]
    except (IndexError, KeyError, ValueError):
        pass
    return dict(status="agent_error", reason="malformed_worker_reply")


def episode(study, pack, files, variant, phase, arm, bench, task, seed, image):
    neutral = phase == "neutral"
    identity = dict(phase=phase, arm=arm, benchmark=bench.id, task=task.id if task else "neutral",
                    seed=seed, version=variant["version"])
    logical = digest(identity)
    cached = study.state["completed"].get(logical)
    if cached:
        return study.get(cached)
    if phase == "test":
        if not study.has("frozen.json") or study.get("frozen.json")["arms"].get(arm) != variant:
            raise Stop("Test arm is not frozen")
    baseline = pack.arm(variant["agent"])
    line = reserve(study, logical, tokens=pack.episode.tokens, wall_s=pack.episode.wall_s)
    request = dict(episode_id=line["id"], task=identity["task"], seed=seed,
                   goal=task.goal if task else "neutral control", budget=pack.episode.model_dump(),
                   interventions=variant["edits"])
    changes = []
    for key in variant["edits"]:
        edit = pack.intervention(key)
        changes.append({**edit.model_dump(), "content": files[edit.content]})
    job = dict(request=request, neutral=neutral, image=image, environment=files[bench.environment],
               changes=changes, model=baseline.model.name, config=baseline.config, stages=baseline.stages,
               request_tokens=claude.REQUEST_TOKENS,
               framework=files[baseline.framework.bundle] if baseline.framework else None,
               harness=files[baseline.harness], provider=baseline.model.provider,
               weights=json.loads(files[baseline.model.weights]) if baseline.model.weights else None,
               predictor=files.get(baseline.model.predictor))
    progress = study.path / "progress" / (line["id"] + ".jsonl")
    start = time.monotonic()
    reply = invoke(job, progress)
    reply["wall_s"] = time.monotonic() - start
    if reply["status"] == "ok":
        try:
            reply["metrics"] = score(files[bench.success_check], reply["artifacts"], reply["claimed"])
        except Exception as exc:
            reply.update(status="env_unreachable", reason="grader_" + type(exc).__name__)
    return finish(study, line, {**identity, "agent": baseline.id, "request": request, **reply})


def batch(study, pack, files, variant, phase, arm, images):
    return [episode(study, pack, files, variant, phase, arm, b, task, seed, images[task.id])
            for b, task in pack.tasks(phase) for seed in pack.seeds[:task.repeats]]
