"""Explicit optimizer names. Never import a path supplied by a pack."""
from functools import lru_cache
from importlib.metadata import entry_points


@lru_cache
def installed(kind):
    if kind == "text":
        from .optim import gepa, grasp
        methods = {"gepa": gepa, "grasp": grasp}
    elif kind == "episode":
        from .episodes.native import Native
        from .episodes.selection import by_coverage, ordered
        methods = {"coverage": by_coverage, "ordered": ordered, "gepa": Native("gepa"), "grasp": Native("grasp")}
    else:
        raise ValueError("Unknown optimizer protocol")
    for entry in entry_points(group="diy_flow." + kind):
        if entry.name in methods:
            raise ValueError(f"Duplicate optimizer {entry.name}")
        methods[entry.name] = entry.load()
    return methods


def resolve(kind, key):
    if key not in installed(kind):
        raise ValueError(f"Unregistered {kind} optimizer: {key}")
    return installed(kind)[key]
