"""Optional local evaluation for a confirmed upstream selection."""
import argparse
import hashlib
import json
import os
import platform
import sys
from importlib.metadata import version
from pathlib import Path

from . import claude, workspace
from .evaluate import Unavailable, predict
from .journal import Stop, Study, locked, read
from .pipeline import approve, run
from .spec import Pack


def positive(item):
    if int(item) < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer")
    return int(item)


def arguments(argv=None):
    cli = argparse.ArgumentParser(description="Run one reproducible harness study.")
    cmds = cli.add_subparsers(dest="cmd", required=True)
    cmds.add_parser("doctor", help="One real Claude SDK request via CodeRelay")
    discovery = cmds.add_parser("survey", help="Find papers and shortlist candidates from abstracts")
    discovery.add_argument("folder", type=Path)
    discovery.add_argument("topic", help="English search phrase")
    discovery.add_argument("--limit", type=positive, default=12)
    discovery.add_argument("--engine", choices=["claude", "metadata"], default="metadata")
    for action in ("run", "status", "resume", "approve", "stop", "verify", "predict"):
        p = cmds.add_parser(action)
        p.add_argument("study", type=Path, help="Path to the study directory")
        if action == "run":
            p.add_argument("--pack", type=Path, required=True)
            p.add_argument("--workspace", type=Path, required=True, help="User-confirmed upstream selection")
            p.add_argument("--runner", type=Path, help="Trusted local executable receiving JSON via stdin")
            p.add_argument("--mode", choices=["semi", "auto"], default="semi")
            p.add_argument("--engine", choices=["claude", "offline", "local"])
            p.add_argument("--rounds", type=positive, default=2)
        if action in ("run", "resume"):
            p.add_argument("--max-calls", type=positive)
            p.add_argument("--max-evals", type=positive)
            for name in ("agent-tokens", "optimizer-tokens", "wall-s", "episodes"):
                p.add_argument("--max-" + name, type=positive, help="Episode pack budget")
        if action == "approve":
            p.add_argument("gate", choices=["scope", "question", "design"])
            p.add_argument("--change", type=json.loads, help="JSON object overriding gate fields")
            p.add_argument("--note", default="")
        if action == "stop":
            p.add_argument("--note", required=True)
        if action == "predict":
            p.add_argument("text")
    args = cli.parse_args(argv)
    args.budget = {k: getattr(args, "max_" + k) for k in ("agent_tokens", "optimizer_tokens", "wall_s", "episodes")
                   if getattr(args, "max_" + k, None) is not None}
    return args


def create(args):
    receipt = workspace.approved(args.workspace.resolve(strict=True))
    raw = read(args.pack)
    workspace.check_pack(receipt, raw)
    if raw.get("schema_version") == 2:
        from .episodes.protocol import create as create_episodes
        study = create_episodes(args, raw)
        study.put("upstream.json", receipt)
        return study
    if args.engine == "local" or args.budget:
        raise Stop("Local episodes and four-book budgets require a v2 pack")
    if not args.runner:
        raise Stop("Text studies require the reviewed upstream executable via --runner")
    pack = Pack.model_validate(raw)
    args.engine = args.engine or "offline"
    args.max_calls = args.max_calls or 8
    args.max_evals = args.max_evals or 2000
    options = {k: getattr(args, k) for k in ("mode", "rounds", "engine", "max_calls", "max_evals")}
    options.update(model=claude.MODEL if args.engine == "claude" else None,
                   python=platform.python_version(), packages={k: version(k) for k in
                   ["grasp-skills", "gepa", "scaleapi-vero", "claude-agent-sdk"]})
    path = args.runner.resolve(strict=True)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise Stop("Runner must be an executable file")
    options.update(runner=str(path), runner_hash=hashlib.sha256(path.read_bytes()).hexdigest())
    study = Study(args.study, options)
    study.put("pack.json", pack.model_dump())
    study.put("upstream.json", receipt)
    return study


def show(study):
    state = study.state
    print(f"{study.path}  [{state['status']}]  {study.options['engine']} · {study.options['mode']}")
    if study.options.get("schema_version") == 2:
        from .episodes.ledger import totals
        print(f"Calls {len(state['ledger'])}/{study.options['max_calls']}")
        print(" · ".join(f"{k} {n}/{state['limits'][k]}" for k, n in totals(state).items()))
    else:
        print(f"SDK sessions {len(state['calls'])}/{study.options['max_calls']} · "
              f"evaluation reservations {state['evaluations']}/{study.options['max_evals']}")
    if state["status"] == "waiting":
        gate = state["gate"]
        print(json.dumps(study.get(gate + ".json"), indent=2, ensure_ascii=False))
        print(f"Awaiting review · python -m flow approve {study.path} {gate}")
    if study.has("report.md"):
        print(study.path / "report.md")


def main(argv=None):
    args = arguments(argv)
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
        episodic = study.options.get("schema_version") == 2
        if args.cmd in {"run", "approve", "resume", "predict"}:
            workspace.check_study(study, continuing=True)
        if args.cmd == "verify":
            workspace.check_study(study)
            if episodic:
                from .episodes.report import verify
            else:
                from .report import verify
            verify(study)
            if episodic:
                print(f"Records verified · study [{study.state['status']}] · "
                      f"{study.state['evaluations']} episode reservations")
            else:
                print("OK · frozen artifacts and completed scores verified")
            return
        if args.cmd == "predict":
            if episodic:
                raise Stop("Episode systems use frozen task environments. See results.json.")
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
            if study.state["status"] in {"stopped", "complete", "insufficient", "invalid", "calibrated"}:
                raise Stop("Study is already closed")
            study.state.update(status="stopped", gate=None)
            study.save("stopped", note=args.note)
        if args.cmd == "resume" and episodic:
            from .episodes.ledger import extend
            if args.max_evals:
                args.budget["episodes"] = min(args.max_evals, args.budget.get("episodes", args.max_evals))
            extend(study, args.budget, args.max_calls)
        elif args.cmd == "resume":
            if args.budget:
                raise Stop("Four-book budgets require a v2 pack")
            for key in ("max_calls", "max_evals"):
                cap = getattr(args, key)
                if cap is not None:
                    if cap < study.options[key]:
                        raise Stop("Budget may only increase")
                    study.options[key] = cap
                    study.save("budget", key=key, value=cap)
        try:
            if episodic:
                from .episodes.protocol import run as run_episodes
                run_episodes(study)
            else:
                run(study)
        except (Exception, KeyboardInterrupt) as exc:
            if study.state["status"] != "invalid":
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
