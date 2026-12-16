"""Prediction is separated from grading. No held-out data is handed to a proposer."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from vero.candidate import Candidate
from vero.evaluation.backends.command import CommandBackend, CommandBackendConfig, EvaluationContext
from vero.evaluation.models import CaseIds, EvaluationRequest, EvaluationSet
from vero.sandbox import LocalSandbox

from .spec import digest, local_predict


class Unavailable(Exception):
    pass


def predict(runner, agent, text, edits):
    if not runner:
        return local_predict(agent, text, edits)
    payload = dict(agent=agent, input=text, edits=edits)
    try:
        proc = subprocess.run([runner], input=json.dumps(payload), capture_output=True, text=True,
                              timeout=60, check=True, env={"PATH": os.environ.get("PATH", os.defpath)})
        record = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise Unavailable(f"runner failed ({type(err).__name__})") from None
    if not isinstance(record, dict) or record.get("loaded") != edits:
        raise Unavailable("runner did not confirm the requested edits")
    if not isinstance(record.get("output"), str) or not isinstance(record.get("trace"), list):
        raise Unavailable("runner must return string output and a trace array")
    return {"output": record["output"], "trace": record["trace"]}


def cases(pack, split):
    return {f"{bench.id}/{c.id}": c for bench in pack.benchmarks for c in bench.cases if c.split == split}


async def _score(rows, predictions, split, version, tmp):
    script = Path(__file__).with_name("grade.py").resolve()
    backend = CommandBackend(CommandBackendConfig(
        harness_root=str(script.parent),
        command=[sys.executable, "-IBS", str(script), "{request}", "{report}"],
    ))
    (tmp / "target").mkdir()
    workspace = SimpleNamespace(sandbox=LocalSandbox(tmp), project_path=str(tmp / "target"))
    context = EvaluationContext(workspace=workspace, session_id="score", evaluation_id=version[:12],
                                result_dir=tmp, artifact_dir=tmp / "artifacts", case_store=None)
    request = EvaluationRequest(
        candidate=Candidate(id=version, version=version),
        evaluation_set=EvaluationSet(name="exact", partition=split, selection=CaseIds(ids=list(rows))),
        parameters={"answers": {i: s.target for i, s in rows.items()}, "predictions": predictions},
    )
    report = await backend.evaluate(context=context, request=request)
    if report.status.value != "success" or [x.case_id for x in report.cases] != list(rows):
        raise RuntimeError("VeRO grading failed or returned incomplete results")
    return [dict(case=r.case_id, prediction=r.output, score=int(r.metrics["correct"]),
                 trace=r.execution_trace or []) for r in report.cases]


def evaluate(study, pack, agent, edits, split, key):
    def work():
        rows = cases(pack, split)
        version = digest([agent, edits, study.options.get("runner_hash")])
        meta = dict(agent=agent, edits=edits, split=split, version=version)
        predictions = {}
        try:
            for i, case in rows.items():
                study.reserve(1)
                predictions[i] = predict(study.options["runner"], agent, case.input, edits)
        except Unavailable as exc:
            return dict(**meta, status="unavailable", reason=str(exc), failed_case=i,
                        partial=predictions)
        with tempfile.TemporaryDirectory() as tmp:
            results = asyncio.run(_score(rows, predictions, split, version, Path(tmp).resolve()))
        return dict(**meta, status="ok", rows=results,
                    accuracy=sum(row["score"] for row in results) / len(results))
    return study.step(f"trials/{key}.json", work)
