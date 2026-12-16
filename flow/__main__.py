"""python -m flow run my-study --mode semi --engine claude"""
import argparse
import hashlib
import json
import os
import platform
import sys
from importlib.metadata import version
from pathlib import Path

from . import claude
from .evaluate import Unavailable, predict
from .journal import Stop, Study, locked, read
from .pipeline import approve, run
from .spec import Pack, TRANSFORMS

DEMO = Path(__file__).resolve().parent.parent / "examples" / "labels.json"


def positive(item):
    if int(item) < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer")
    return int(item)


def arguments():
    cli = argparse.ArgumentParser(description="Run one reproducible harness study.")
    cmds = cli.add_subparsers(dest="cmd", required=True)
    cmds.add_parser("doctor", help="One real Claude SDK request via CodeRelay")
    discovery = cmds.add_parser("survey", help="Find papers and shortlist candidates from abstracts")
    discovery.add_argument("folder", type=Path)
    discovery.add_argument("topic", help="English search phrase")
    discovery.add_argument("--limit", type=positive, default=12)
    discovery.add_argument("--engine", choices=["claude", "metadata"], default="claude")
    for action in ("run", "status", "resume", "approve", "stop", "verify", "predict"):
        p = cmds.add_parser(action)
        p.add_argument("study", type=Path, help="Path to the study directory")
        if action == "run":
            p.add_argument("--pack", type=Path, default=DEMO)
            p.add_argument("--runner", type=Path, help="Trusted local executable receiving JSON via stdin")
            p.add_argument("--mode", choices=["semi", "auto"], default="semi")
            p.add_argument("--engine", choices=["claude", "offline"], default="claude")
            p.add_argument("--rounds", type=positive, default=2)
        if action in ("run", "resume"):
            p.add_argument("--max-calls", type=positive, default=8 if action == "run" else None)
            p.add_argument("--max-evals", type=positive, default=2000 if action == "run" else None)
        if action == "approve":
            p.add_argument("gate", choices=["scope", "question", "design"])
            p.add_argument("--change", type=json.loads, help="JSON object overriding gate fields")
            p.add_argument("--note", default="")
        if action == "stop":
            p.add_argument("--note", required=True)
        if action == "predict":
            p.add_argument("text")
    return cli.parse_args()


def create(args):
    pack = Pack.model_validate(read(args.pack))
    options = {k: getattr(args, k) for k in ("mode", "rounds", "engine", "max_calls", "max_evals")}
    options.update(runner=None, model=claude.MODEL if args.engine == "claude" else None,
                   python=platform.python_version(), packages={k: version(k) for k in
                   ["grasp-skills", "gepa", "scaleapi-vero", "claude-agent-sdk"]})
    if args.runner:
        path = args.runner.resolve(strict=True)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise Stop("Runner must be an executable file")
        options.update(runner=str(path), runner_hash=hashlib.sha256(path.read_bytes()).hexdigest())
    elif set(pack.edits) - TRANSFORMS.keys():
        raise Stop("Custom edits require a trusted --runner")
    study = Study(args.study, options)
    study.put("pack.json", pack.model_dump())
    return study


def show(study):
    state = study.state
    print(f"{study.path}  [{state['status']}]  {study.options['engine']} · {study.options['mode']}")
    print(f"SDK sessions {len(state['calls'])}/{study.options['max_calls']} · "
          f"evaluation reservations {state['evaluations']}/{study.options['max_evals']}")
    if state["status"] == "waiting":
        gate = state["gate"]
        print(json.dumps(study.get(gate + ".json"), indent=2, ensure_ascii=False))
        print(f"Awaiting review · python -m flow approve {study.path} {gate}")
    if study.has("report.md"):
        print(study.path / "report.md")


def main():
    args = arguments()
    if args.cmd == "doctor":
        print(json.dumps(claude.doctor(), indent=2))
        return
    if args.cmd == "survey":
        from .survey import survey
        survey(args.folder, args.topic, args.limit, args.engine)
        return
    if args.cmd == "run":
        study = create(args)
    if not (args.study / "state.json").is_file():
        raise Stop("No state.json for this study")
    if args.cmd == "status":
        show(Study(args.study))
        return
    with locked(args.study):
        study = Study(args.study)
        if args.cmd == "verify":
            from .report import verify
            verify(study)
            print("OK · frozen artifacts and completed scores verified")
            return
        if args.cmd == "predict":
            candidate = study.get("frozen.json")["system"]
            if study.options["runner"]:
                sha = hashlib.sha256(Path(study.options["runner"]).read_bytes()).hexdigest()
                if sha != study.options["runner_hash"]:
                    raise Stop("Runner has changed since the frozen experiment")
            result = predict(study.options["runner"], candidate["agent"], args.text, candidate["edits"])
            print(json.dumps(result, ensure_ascii=False))
            return
        if args.cmd == "approve":
            approve(study, args.gate, args.change, args.note)
        if args.cmd == "stop":
            if study.state["status"] in {"stopped", "complete", "insufficient"}:
                raise Stop("Study is already closed")
            study.state.update(status="stopped", gate=None)
            study.save("stopped", note=args.note)
        if args.cmd == "resume":
            for key in ("max_calls", "max_evals"):
                cap = getattr(args, key)
                if cap is not None:
                    if cap < study.options[key]:
                        raise Stop("Budget may only increase")
                    study.options[key] = cap
                    study.save("budget", key=key, value=cap)
        try:
            run(study)
        except (Exception, KeyboardInterrupt) as exc:
            study.state["status"] = "paused"
            study.save("paused", error=type(exc).__name__)
            raise
        show(study)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, Stop, Unavailable, claude.ModelError, KeyError) as exc:
        sys.exit(f"flow · {exc}")
    except KeyboardInterrupt:
        sys.exit(130)
