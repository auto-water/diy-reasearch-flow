"""Durable checkpoints. A single writer owns each study directory."""
import asyncio
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import claude
from .spec import digest


class Stop(RuntimeError):
    pass


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf8", delete=False) as f:
        f.write(content + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def locked(root):
    with (root / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("This study is already running") from None
        yield


class Study:
    def __init__(self, path, options=None):
        self.path = Path(path)
        if options is not None:
            self.path.mkdir(parents=True, exist_ok=False, mode=0o700)
            self.state = dict(options=options, created=now(), files={}, approvals={},
                              status="ready", calls=[], evaluations=0, log=[])
            self.save()
        else:
            self.state = read(self.path / "state.json")
            self.verify()
        self.options = self.state["options"]

    def save(self, action=None, **data):
        if action:
            self.state["log"].append(dict(at=now(), action=action, **data))
        write(self.path / "state.json", self.state)

    def verify(self):
        for name, checksum in self.state["files"].items():
            p = self.path / name
            if not p.is_file() or digest(p.read_text()) != checksum:
                raise Stop(f"Changed or missing frozen file: {name}")

    def has(self, name):
        return name in self.state["files"]

    def get(self, name):
        if not self.has(name):
            raise Stop(f"No completed artifact: {name}")
        return read(self.path / name)

    def put(self, name, data):
        if self.has(name):
            raise Stop(f"Artifact is frozen: {name}")
        p = self.path / name
        write(p, data)
        self.state["files"][name] = digest(p.read_text())
        self.save("saved", name=name)
        return data

    def step(self, name, work):
        if self.has(name):
            return self.get(name)
        print(f"  {name}", flush=True)
        return self.put(name, work())

    def decide(self, key, task, evidence, default, validate):
        payload = {"task": task, "data": evidence}
        signature = digest(payload)
        name = f"decisions/{key}.json"
        if self.has(name):
            record = self.get(name)
            if signature != record["inputs"]:
                raise Stop(f"Decision inputs changed for {key}")
            return record["answer"]
        if self.options["engine"] == "offline":
            answer = validate(default())
        else:
            if len(self.state["calls"]) >= self.options["max_calls"]:
                raise Stop("SDK session limit reached. Raise --max-calls on resume if intended.")
            call = dict(phase=key, at=now(), status="reserved", inputs=signature)
            self.state["calls"].append(call)
            self.save("reserved", phase=key)
            try:
                response, usage = asyncio.run(claude.complete(task, evidence))
                call.update(usage)
                answer = validate(response)
            except Exception as exc:
                call.update(status="failed", error=type(exc).__name__)
                self.save("decision_failed", phase=key)
                raise
            call.update(status="done")
        self.put(name, dict(inputs=signature, answer=answer))
        return answer

    def reserve(self, n):
        if self.state["evaluations"] + n > self.options["max_evals"]:
            raise Stop("Evaluation limit reached. Use resume with a higher --max-evals.")
        self.state["evaluations"] += n
        self.save()
