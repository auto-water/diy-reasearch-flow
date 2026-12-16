"""A small domain contract. A pack describes candidates, never executable paths."""
import hashlib
import json
import re
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
Split = Literal["dev", "validation", "pilot", "test"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class Case(Record):
    id: Key
    split: Split
    input: str
    target: str


class Benchmark(Record):
    id: Key
    source: str
    cases: list[Case]


class Agent(Record):
    id: Key
    source: str
    initial: list[Key] = Field(default_factory=list)
    unavailable: str | None = None


class Pack(Record):
    domain: str = Field(min_length=2)
    description: str
    synthetic: bool = False
    agents: list[Agent] = Field(min_length=1)
    benchmarks: list[Benchmark] = Field(min_length=1)
    edits: dict[Key, str] = Field(min_length=1)
    optimizers: list[Key] = Field(default_factory=lambda: ["gepa", "grasp"], min_length=1)
    updater_task_family: Key = "normalization"

    @model_validator(mode="after")
    def valid(self):
        from .registry import resolve
        for method in self.optimizers:
            resolve("text", method)
        for names in ([a.id for a in self.agents], [b.id for b in self.benchmarks], self.optimizers):
            if len(set(names)) != len(names):
                raise ValueError("Duplicate agent, benchmark or optimizer identifier")
        for agent in self.agents:
            if set(agent.initial) - self.edits.keys():
                raise ValueError(f"Unknown initial edits on {agent.id}")
        observed = {}
        for bench in self.benchmarks:
            if len({c.id for c in bench.cases}) != len(bench.cases):
                raise ValueError(f"Duplicate case id in {bench.id}")
            for part in ("dev", "validation", "pilot", "test"):
                n = sum(c.split == part for c in bench.cases)
                if n < (4 if part == "dev" else 1):
                    raise ValueError(f"{bench.id} needs more cases in {part}")
            for case in bench.cases:
                if observed.setdefault(case.input, case.split) != case.split:
                    raise ValueError(f"Exact input crosses splits in {bench.id}/{case.id}")
        return self

    def inventory(self):
        return dict(domain=self.domain, description=self.description, synthetic=self.synthetic,
                    agents=[a.model_dump() for a in self.agents],
                    benchmarks=[dict(id=b.id, source=b.source) for b in self.benchmarks],
                    edits=self.edits, optimizers=self.optimizers)


def digest(value):
    data = json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


TRANSFORMS = {
    "trim": str.strip,
    "squeeze": lambda x: re.sub(r"\s+", " ", x),
    "upper": str.upper,
    "lower": str.lower,
    "nfkc": lambda x: unicodedata.normalize("NFKC", x),
    "dash": lambda x: re.sub(r"[‐‑–−]", "-", x),
    "drop_label": lambda x: re.sub(r"^\s*(?:id|ref)\s*[:：]\s*", "", x, flags=re.I),
}


def local_predict(agent, text, edits):
    trace = []
    for edit in edits:
        before = text
        text = TRANSFORMS[edit](text)
        trace.append(dict(edit=edit, changed=before != text))
    return dict(output=text, trace=trace)
