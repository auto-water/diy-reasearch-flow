"""Pure proposals receive a list of remaining IDs and development failures only."""


def ordered(data):
    return data["remaining"][0]


def by_coverage(data):
    failures = data["failures"]

    def priority(name):
        needle = data["hints"][name]
        return sum(needle in r.get("artifacts", {}).get("gaps", []) for r in failures)
    return max(data["remaining"], key=priority)


def choose(comparisons):
    """Require full pairing. Never pick the best observed subset of a missing arm."""
    viable = {name: diff for name, diff in comparisons.items()
              if diff["paired"] and not diff["missing"] and diff["effect"]["mean"] > 0}
    return max(viable, key=lambda k: viable[k]["effect"]["mean"]) if viable else None
