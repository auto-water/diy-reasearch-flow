"""Offline checks of a measured trajectory. No model request or agent rerun."""
import time

from .. import claude
from ..research import require
from .metrics import score
from .worker import Context


def replay(row, bench, image, pack, files, lock):
    baseline = pack.arm(row["agent"])
    edits = row["request"]["interventions"]
    require(row["model"] == baseline.model.name, "Model mismatch")
    require(row["lifecycle"] == ["provision", "healthcheck", "reset", "teardown"])
    require([p["id"] for p in row["probes"]] == edits)
    skills = {}
    for probe in row["probes"]:
        change = pack.intervention(probe["id"])
        expected = change.verify.expect
        require(probe["observed"] == expected and probe["control"] != expected, "Probe mismatch")
        if change.kind == "skill":
            skills[change.id] = lock["files"][change.content]
    steps = row["transcript"]
    require(0 < len(steps) <= pack.episode.max_turns)
    require({item["stage"] for item in steps} == set(baseline.stages))
    require(steps[-1]["skills"] == skills, "Missing skill reads")
    environment = Context(files[bench.environment], time.monotonic() + pack.episode.wall_s)
    require(environment.call("provision", image) is True and environment.call("healthcheck", None) is True)
    observation = environment.call("reset", {"seed": row["seed"]})
    tokens, triggered, reads = [], set(), {}
    for index, event in enumerate(steps):
        action = event["decision"]
        require(event["turn"] == index and event["stage"] == action["stage"])
        require(event["observation"] == observation, "Observation differs from replay")
        require(reads.items() <= event["skills"].items() <= skills.items(), "Skill digest mismatch")
        reads = event["skills"]
        triggered.update(action.get("triggered", []))
        last = index + 1 == len(steps)
        if "query" in action:
            require(not last and "action" not in action)
            reply = event["model_response"]
            require(reply["model"] == baseline.model.name)
            require(type(reply["tokens"]) is int and reply["tokens"] >= 0)
            tokens.append(reply["tokens"])
            observation = {"model_response": reply}
        else:
            transition = environment.call("advance", action["action"])
            require(transition["done"] is last, "Unexpected episode boundary")
            if last:
                require(transition["artifacts"] == row["artifacts"], "Replay artifacts differ")
                require(action["claimed"] == row["claimed"])
            else:
                observation = transition["observation"]
    require(environment.call("teardown", None) is True)
    require(triggered <= set(edits) and sorted(triggered) == row["triggered"])
    require(tokens and sum(tokens) == row["usage"]["tokens"] <= pack.episode.tokens, "Token mismatch")
    if baseline.model.provider == "local":
        require(not row["receipts"])
    else:
        require(len(tokens) * claude.REQUEST_TOKENS <= pack.episode.tokens)
        require(tokens == [claude.receipt_tokens(item) for item in row["receipts"]])
        require(max(tokens) <= claude.REQUEST_TOKENS)
    require(score(files[bench.success_check], row["artifacts"], row["claimed"]) == row["metrics"],
            f"Wrong programmatic score in {row['request']['episode_id']}")
