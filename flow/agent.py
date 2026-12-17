"""Portable, machine-readable handoff to the existing CLI. Never run an implicit live demo."""
import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from . import claude
from .__main__ import main as flow
from .episodes.ledger import totals
from .episodes.spec import EpisodePack, snapshot
from .journal import Stop, Study, read
from .spec import Key

ROOT = Path(__file__).resolve().parents[1]
DEMO = "examples/optical/pack.json"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: Key | None = None


class Survey(Request):
    task: Literal["survey"]
    topic: Text
    engine: Literal["metadata", "claude"] = "metadata"
    limit: int = Field(default=12, ge=1, le=30)


class Experiment(Request):
    task: Literal["study"]
    pack: Text
    mode: Literal["semi", "auto"] = "semi"
    engine: Literal["local", "offline", "claude"] = "local"
    rounds: int = Field(default=2, ge=1)
    max_calls: int | None = Field(default=None, ge=1)


REQUEST = TypeAdapter(Annotated[Survey | Experiment, Field(discriminator="task")])


def parse_request(path):
    if path is None:
        return Experiment(task="study", pack=DEMO, engine="offline")
    return REQUEST.validate_python(read(path))


def api_check(engine):
    if engine != "claude":
        return {"required": False}
    try:
        present = bool(claude.credential().strip())
    except (OSError, ValueError, claude.ModelError):
        present = False
    return {"required": True, "variable": "CODERELAY_2_API_KEY", "configured": present,
            "endpoint": claude.BASE, "model": claude.MODEL, "connection_tested": False}


def check(request):
    """Only validate metadata and runtime assets. Each split stays sealed until the protocol opens it."""
    info = {"task": request.task, "engine": request.engine, "api": api_check(request.engine)}
    if request.name:
        output = ROOT / "runs" / request.name
        if output.exists() or output.is_symlink():
            raise Stop("Output name exists. Select a fresh name or use status on the existing study.")
        info["output"] = str(output)
    if isinstance(request, Survey):
        info.update(topic=request.topic, limit=request.limit, network=["arxiv"])
    else:
        path = (ROOT / request.pack).resolve(strict=True)
        raw = read(path)
        if not isinstance(raw, dict) or raw.get("schema_version") != 2:
            raise Stop("Expected a v2 pack. Use python -m flow for v1 text packs.")
        pack = EpisodePack.model_validate(raw)
        external = any(agent.model.provider != "local" for agent in pack.agents)
        if external and request.engine != "claude":
            raise Stop("This pack requires the Claude engine for digit classification.")
        if external and pack.episode.tokens < claude.REQUEST_TOKENS:
            raise Stop("Insufficient episode tokens for digit classification.")
        snapshot(path.parent, pack)
        for ref in {t.target_env.image for b in pack.benchmarks for t in b.tasks}:
            image = (path.parent / ref).resolve()
            if Path(ref).is_absolute() or not image.is_relative_to(path.parent) or not image.is_file():
                raise Stop("Image path missing or outside the pack directory.")
        info.update(domain=pack.domain, mode=request.mode, rounds=request.rounds, pack=str(path),
                    agents=[a.id for a in pack.agents], benchmarks=[b.id for b in pack.benchmarks],
                    optimizers=pack.optimizers, interventions=[i.id for i in pack.interventions],
                    tasks={s: len(pack.tasks(s)) for s in ("dev", "validation", "pilot", "test")},
                    budget=pack.budget.model_dump(), max_calls=request.max_calls or pack.budget.episodes + 8,
                    calibration_only=request.engine == "offline", network=[])
    if info["api"]["required"]:
        info["network"].append("coderelay")
    info["status"] = "ready" if info["api"].get("configured", True) else "missing_api"
    info["next"] = "run" if info["status"] == "ready" else "configure_api"
    return info


def describe(path, verified=False):
    study = Study(path)
    state = study.state
    status = state["status"]
    stage = state.get("gate") if status == "waiting" else None
    artifacts = {key: str(path / key) for key in (
        "calibration.json", "scope.json", "analysis.json", "question.json", "pilot.json",
        "design.json", "frozen.json", "results.json", "report.md") if study.has(key)}
    next_step = {"waiting": "human_review", "ready": "resume", "paused": "inspect_pause",
                 "running": "check_writer", "complete": "read_report", "invalid": "inspect_calibration",
                 "insufficient": "inspect_missing", "calibrated": "read_calibration",
                 "stopped": "closed"}.get(status, "inspect_state")
    result = dict(task="study", study=str(path), status=status, verified=verified,
                  gate=stage, next=next_step, engine=study.options["engine"], mode=study.options["mode"],
                  artifacts=artifacts, state=str(path / "state.json"))
    if not verified and status in {"complete", "calibrated", "insufficient", "ready", "paused"}:
        result["next"] = "verify"
    if study.options.get("schema_version") == 2:
        result.update(reserved=totals(state), limits=state["limits"], calls=len(state["ledger"]),
                      max_calls=study.options["max_calls"])
    if study.has("pilot.json"):
        result["pilot_verdict"] = study.get("pilot.json")["verdict"]
    return result


def invoke(*argv):
    # The standard CLI owns locking, accounting and checkpoints. Keep stdout exclusively for JSON.
    with contextlib.redirect_stdout(sys.stderr):
        flow(list(map(str, argv)))


def start(request, info, output):
    if isinstance(request, Survey):
        output.mkdir(mode=0o700, parents=True, exist_ok=False)
        invoke("survey", "--limit", request.limit, "--engine", request.engine, "--", output, request.topic)
        papers = read(output / "literature.json")["papers"]
        return dict(task="survey", status="surveyed", folder=str(output), papers=len(papers),
                    artifacts={k: str(output / k) for k in ("literature.json", "survey.md", "candidates.json")
                    if (output / k).is_file()}, next="prepare_pack" if papers else "revise_topic")
    extra = ["--max-calls", request.max_calls] if request.max_calls else []
    invoke("run", output, "--pack", info["pack"], "--mode", request.mode,
           "--engine", request.engine, "--rounds", request.rounds, *extra)
    invoke("verify", output)
    return describe(output, verified=True)


def cli():
    parser = argparse.ArgumentParser(prog="./ra", description="Agent entry for DIY Research Flow. First use: ./ra setup")
    commands = parser.add_subparsers(dest="action")
    commands.add_parser("schema", help="Print the JSON request schema")
    commands.add_parser("pack-schema", help="Print the v2 pack schema")
    commands.add_parser("check", help="Local validation only, no API request").add_argument(
        "request", type=Path, nargs="?")
    commands.add_parser("demo", help="Run and verify local calibration only")
    commands.add_parser("run", help="Start a new study or survey from a request JSON").add_argument(
        "request", type=Path)
    survey = commands.add_parser("survey", help="Fetch arXiv metadata, no paid model")
    survey.add_argument("topic", help="English search phrase")
    for name, label in (("status", "Inspect"), ("verify", "Verify"), ("resume", "Resume")):
        commands.add_parser(name, help=f"{label} an existing study directory").add_argument(
            "study", type=Path)
    return parser.parse_args()


def execute(args):
    action = args.action or "check"
    if action in {"schema", "pack-schema"}:
        return REQUEST.json_schema() if action == "schema" else EpisodePack.model_json_schema()
    if action in {"status", "verify", "resume"}:
        path = args.study.resolve(strict=True)
        if action == "status":
            return describe(path)
        invoke("verify", path)
        if action == "resume":
            current = describe(path, verified=True)
            if current["status"] in {"ready", "running", "paused"}:
                api = api_check(current["engine"])
                if not api.get("configured", True):
                    return {**current, "status": "missing_api", "api": api, "next": "configure_api"}
                try:
                    invoke("resume", path)
                except (Stop, claude.ModelError) as exc:
                    return failure(path, exc)
                invoke("verify", path)
        return describe(path, verified=True)
    request = (Survey(task="survey", topic=args.topic) if action == "survey"
               else parse_request(getattr(args, "request", None)))
    info = check(request)
    if action == "check" or info["status"] != "ready":
        return info
    path = ROOT / "runs" / (request.name or f"{request.task}-{uuid4().hex[:12]}")
    print(f"Output: {path}", file=sys.stderr, flush=True)
    try:
        return start(request, info, path)
    except (Stop, OSError, claude.ModelError) as exc:
        return failure(path, exc)


def failure(path, exc):
    """Retain the directory in machine-readable output when a run pauses before verification."""
    error = str(exc) if isinstance(exc, (Stop, claude.ModelError)) else type(exc).__name__
    if (path / "state.json").is_file():
        data = describe(path)
        if data["status"] in {"paused", "invalid"}:
            return {**data, "error": error}
    return dict(status="error", error=error, output=str(path))


def main():
    try:
        result = execute(cli())
    except ValidationError as exc:
        # Pydantic normally renders the supplied inputs. Requests can contain private data.
        result = dict(status="error", issues=[dict(field=list(e["loc"]), code=e["type"])
                          for e in exc.errors(include_input=False, include_context=False)])
    except (Stop, claude.ModelError) as exc:
        result = dict(status="error", error=str(exc))
    except json.JSONDecodeError as exc:
        result = dict(status="error", error="Invalid JSON", line=exc.lineno, column=exc.colno)
    except OSError as exc:
        result = dict(status="error", error=type(exc).__name__, detail=exc.strerror)
    except (ValueError, KeyError, TypeError) as exc:
        result = dict(status="error", error=type(exc).__name__, detail="Check the input files and study records.")
    except KeyboardInterrupt:
        return 130
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 1 if "error" in result or result.get("status") in {"error", "missing_api", "invalid"} else 0


if __name__ == "__main__":
    sys.exit(main())
