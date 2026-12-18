"""Agent entry. Discovery and confirmation need only Python's standard library."""
import argparse
import contextlib
import json
import sys
from pathlib import Path
from uuid import uuid4

from . import claude, workspace
from .workspace import SelectionError

ROOT = Path(__file__).resolve().parents[1]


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
    from .episodes.spec import EpisodePack, snapshot
    from .job import Survey
    from .journal import Stop, read

    info = {"task": request.task, "engine": request.engine}
    if request.name:
        output = ROOT / "runs" / request.name
        if output.exists() or output.is_symlink():
            raise Stop("Output name exists. Select a fresh name or use status on the existing study.")
        info["output"] = str(output)
    if isinstance(request, Survey):
        info.update(topic=request.topic, limit=request.limit, network=["arxiv"])
    else:
        folder = (ROOT / request.workspace).resolve(strict=True)
        receipt = workspace.approved(folder)
        info.update(workspace=str(folder), revision=receipt["confirmation"]["revision"][:12])
        path = (ROOT / request.pack).resolve()
        if not path.is_file():
            raise Stop("Optional v2 pack missing. For native reproduction, follow docs/reproduction.md. "
                       "Do not synthesize a pack.")
        raw = read(path)
        if not isinstance(raw, dict) or raw.get("schema_version") != 2:
            raise Stop("Expected a v2 pack. Use python -m flow for v1 text packs.")
        workspace.check_pack(receipt, raw)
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
    info["api"] = api_check(request.engine)
    if info["api"]["required"]:
        info["network"].append("coderelay")
    info["status"] = "ready" if info["api"].get("configured", True) else "missing_api"
    info["next"] = "run" if info["status"] == "ready" else "configure_api"
    return info


def describe(path, verified=False):
    from .episodes.ledger import totals
    from .journal import Study

    study = Study(path)
    state = study.state
    status = state["status"]
    stage = state.get("gate") if status == "waiting" else None
    artifacts = {key: str(path / key) for key in (
        "upstream.json", "calibration.json", "scope.json", "analysis.json", "question.json", "pilot.json",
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
    if not study.has("upstream.json") and status in {"ready", "running", "paused", "waiting"}:
        result.update(next="research_open_sources", gate="selection")
    if study.options.get("schema_version") == 2:
        result.update(reserved=totals(state), limits=state["limits"], calls=len(state["ledger"]),
                      max_calls=study.options["max_calls"])
    if study.has("pilot.json"):
        result["pilot_verdict"] = study.get("pilot.json")["verdict"]
    return result


def invoke(*argv):
    # The standard CLI owns locking, accounting and checkpoints. Keep stdout exclusively for JSON.
    from .__main__ import main as flow

    with contextlib.redirect_stdout(sys.stderr):
        flow(list(map(str, argv)))


def discover(output, topic, limit, engine, folder=None):
    from .survey import survey

    if folder is None:
        folder = output
        workspace.initialize(folder, topic)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            count = survey(output, topic, limit, engine)
    except OSError as exc:
        return dict(status="error", error=type(exc).__name__, workspace=str(folder),
                    next="research_open_sources", detail="arXiv unavailable. Check official sources directly.")
    return {**workspace.directions(folder), "task": "survey", "status": "surveyed",
            "folder": str(output), "papers": count,
            "artifacts": {k: str(output / k) for k in ("literature.json", "survey.md", "candidates.json")
                          if (output / k).is_file()}}


def start(request, info, output):
    from .job import Survey

    if isinstance(request, Survey):
        return discover(output, request.topic, request.limit, request.engine)
    extra = ["--max-calls", request.max_calls] if request.max_calls else []
    invoke("run", output, "--workspace", info["workspace"], "--pack", info["pack"], "--mode", request.mode,
           "--engine", request.engine, "--rounds", request.rounds, *extra)
    invoke("verify", output)
    return describe(output, verified=True)


def cli():
    parser = argparse.ArgumentParser(prog="./ra", description="Research open-source candidates, then get user confirmation.")
    commands = parser.add_subparsers(dest="action")
    init = commands.add_parser("init", help="Create an empty research workspace. No API or SDK required")
    init.add_argument("domain")
    init.add_argument("--name", help="Directory name under runs/")
    commands.add_parser("review", help="Present the sourced shortlist and wait for the user").add_argument(
        "workspace", type=Path)
    confirm = commands.add_parser("confirm", help="Record an explicit researcher decision. No experiment starts")
    confirm.add_argument("workspace", type=Path)
    confirm.add_argument("--reply", help="Exact confirmation message received from the researcher")
    record = commands.add_parser("record", help="Index existing upstream evidence or document a blocker")
    record.add_argument("workspace", type=Path)
    record.add_argument("baseline", help="Approved upstream baseline id")
    record.add_argument("benchmark", help="Approved benchmark id")
    record.add_argument("--recipe", help="Environment and reproduction instructions, relative to workspace")
    record.add_argument("--log", help="Raw output, relative to workspace")
    record.add_argument("--file", action="append", default=[], help="Also fingerprint this lock, script or result (repeatable)")
    record.add_argument("--blocked", help="Specific reason the project could not be reproduced")
    transfer = commands.add_parser("handoff", help="Preview verified files for a new machine, or save a local ZIP")
    transfer.add_argument("workspace", type=Path)
    transfer.add_argument("--output", type=Path, help="New ZIP path. No archive is created by default")
    commands.add_parser("schema", help="Print the optional job schema")
    commands.add_parser("pack-schema", help="Print the optional v2 pack schema")
    commands.add_parser("check", help="Local checks only, no API request").add_argument(
        "request", type=Path, nargs="?")
    commands.add_parser("run", help="Run a survey or a confirmed v2 study").add_argument("request", type=Path)
    survey = commands.add_parser("survey", help="Optional arXiv metadata search, no paid model")
    survey.add_argument("topic", help="English search phrase")
    survey.add_argument("--workspace", type=Path, help="Add this search to the existing research workspace")
    survey.add_argument("--limit", type=int, default=12)
    for name, label in (("status", "Inspect"), ("verify", "Verify"), ("resume", "Resume")):
        commands.add_parser(name, help=f"{label} a workspace or study").add_argument("study", type=Path)
    return parser.parse_args()


def execute(args):
    action = args.action or "check"
    if action == "check" and not getattr(args, "request", None):
        return workspace.directions()
    if action == "init":
        name = args.name if args.name is not None else "research-" + uuid4().hex[:12]
        if not workspace.KEY.fullmatch(name):
            raise SelectionError("Use a short directory name with letters, digits, dots, underscores or hyphens.")
        return workspace.initialize(ROOT / "runs" / name, args.domain)
    if action == "survey":
        if not args.topic.strip() or not 1 <= args.limit <= 30:
            raise SelectionError("Use a topic and a limit between 1 and 30.")
        folder = args.workspace.resolve(strict=True) if args.workspace else None
        if folder and not (folder / workspace.DRAFT).is_file():
            raise SelectionError("Use a research workspace created with ./ra init.")
        output = (folder / "sources" if folder else ROOT / "runs") / ("survey-" + uuid4().hex[:12])
        return discover(output, args.topic, args.limit, "metadata", folder)
    if action == "review":
        return workspace.review(args.workspace.resolve(strict=True))
    if action == "confirm":
        folder = args.workspace.resolve(strict=True)
        pending = workspace.status(folder)
        if pending["status"] != "waiting":
            raise SelectionError("No selection is waiting for confirmation.")
        reply = args.reply
        if reply is None:
            if not sys.stdin.isatty():
                raise SelectionError("Show the review to the researcher. An explicit reply is required.")
            print(pending["prompt"], file=sys.stderr)
            reply = input()
        return workspace.confirm(folder, reply)
    if action == "record":
        return workspace.record(args.workspace.resolve(strict=True), args.baseline, args.benchmark,
                                args.recipe, args.log, args.blocked, args.file)
    if action == "handoff":
        from .handoff import handoff
        return handoff(args.workspace, args.output)
    if action in {"status", "verify", "resume"} and (args.study / workspace.DRAFT).is_file():
        return workspace.status(args.study.resolve(strict=True), verify=action in {"verify", "resume"})
    if action in {"check", "run"}:
        # A fresh checkout must stop at selection even when the optional SDK is absent.
        args.payload = workspace.read(args.request)
        if isinstance(args.payload, dict) and args.payload.get("task") == "study":
            value = args.payload.get("workspace")
            if not isinstance(value, str) or not value.strip() or not (ROOT / value.strip() / workspace.DRAFT).is_file():
                return {**workspace.directions(), "detail": "Create a workspace first, then set workspace in the job."}
            decision = workspace.status((ROOT / value.strip()).resolve(strict=True))
            if decision["status"] != "confirmed":
                return decision
    return with_dependencies(args)


def with_dependencies(args):
    from pydantic import ValidationError
    from .journal import Stop

    try:
        return optional_command(args)
    except ValidationError as exc:
        # Never echo values from a rejected job or pack.
        return dict(status="error", issues=[dict(field=list(e["loc"]), code=e["type"])
                                            for e in exc.errors(include_input=False, include_context=False)])
    except (Stop, claude.ModelError) as exc:
        return dict(status="error", error=str(exc))


def optional_command(args):
    from .job import REQUEST
    from .episodes.spec import EpisodePack
    from .journal import Stop

    action = args.action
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
                from .journal import Study
                workspace.check_study(Study(path), continuing=True)
                api = api_check(current["engine"])
                if not api.get("configured", True):
                    return {**current, "status": "missing_api", "api": api, "next": "configure_api"}
                try:
                    invoke("resume", path)
                except (Stop, claude.ModelError) as exc:
                    return failure(path, exc)
                invoke("verify", path)
        return describe(path, verified=True)
    request = REQUEST.validate_python(args.payload)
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
    from .journal import Stop

    error = str(exc) if isinstance(exc, (Stop, claude.ModelError)) else type(exc).__name__
    if (path / "state.json").is_file():
        data = describe(path)
        if data["status"] in {"paused", "invalid"}:
            return {**data, "error": error}
    return dict(status="error", error=error, output=str(path))


def main():
    try:
        result = execute(cli())
    except SelectionError as exc:
        result = dict(status="error", gate="selection", error=str(exc))
    except ModuleNotFoundError:
        result = dict(status="error", error="Optional dependencies missing. Use ./ra setup for this command.")
    except json.JSONDecodeError as exc:
        result = dict(status="error", error="Invalid JSON", line=exc.lineno, column=exc.colno)
    except OSError as exc:
        result = dict(status="error", error=type(exc).__name__, detail=exc.strerror)
    except (ValueError, KeyError, TypeError) as exc:
        result = dict(status="error", error=type(exc).__name__, detail="Check the input files and study records.")
    except (KeyboardInterrupt, EOFError):
        return 130
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 1 if "error" in result or result.get("status") in {"error", "missing_api", "invalid"} else 0


if __name__ == "__main__":
    sys.exit(main())
