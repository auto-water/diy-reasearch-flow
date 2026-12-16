"""Reserve before launch, never refund. One append-only attempt per launch."""
from collections import Counter

from ..journal import Stop, now, write
from ..spec import digest

BOOKS = ("agent_tokens", "optimizer_tokens", "wall_s", "episodes")
CLOSED = {"complete", "calibrated", "insufficient", "stopped", "invalid"}


def totals(state):
    spent = Counter(dict.fromkeys(BOOKS, 0))
    for line in state["ledger"]:
        spent.update(line["reserve"])
    return dict(spent)


def interrupt(study):
    changed = False
    for item in study.state["ledger"]:
        if item["status"] == "reserved":
            item.update(status="interrupted", ended=now())
            changed = True
    if changed:
        study.save("invalidated_interrupted")


def reserve(study, logical, *, tokens, wall_s, optimizer=False):
    reserves = dict(agent_tokens=0 if optimizer else tokens, optimizer_tokens=tokens if optimizer else 0,
                    wall_s=wall_s, episodes=int(not optimizer))
    state = study.state
    index = len(state["ledger"])
    if index >= study.options["max_calls"]:
        raise Stop("Reached combined --max-calls limit")
    for k, v in totals(state).items():
        if v + reserves[k] > state["limits"][k]:
            raise Stop(f"Cannot reserve {k}. Raise the limit on resume.")
    line = dict(id=f"e-{index+1:06d}", logical=logical, started=now(), status="reserved", reserve=reserves)
    state["ledger"].append(line)
    state["evaluations"] += reserves["episodes"]
    study.save()
    return line


def finish(study, line, data):
    path = "attempts/" + line["id"] + ".json"
    output = study.path / path
    write(output, data)
    study.state["files"][path] = digest(output.read_text())
    line.update(status=data["status"], ended=now(), path=path)
    study.state["completed"][line["logical"]] = path
    study.save()
    return data


def extend(study, new_limits, calls):
    if study.state["status"] in CLOSED and (new_limits or calls is not None):
        raise Stop("Cannot change a closed study's budget")
    limits = study.state["limits"]
    for key, cap in new_limits.items():
        if key not in BOOKS or type(cap) is not int or cap < limits[key]:
            raise Stop(f"Invalid or decreasing budget for {key}")
    if calls is not None and calls < study.options["max_calls"]:
        raise Stop("Cannot reduce --max-calls")
    if new_limits or calls:
        limits.update(new_limits)
        if calls:
            study.options["max_calls"] = calls
        study.save("budget", limits=dict(limits), max_calls=study.options["max_calls"])
