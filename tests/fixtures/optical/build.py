"""Build the local educational benchmark from the original UCI archive."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from zipfile import ZipFile

ARCHIVE = "0d7b054fea010270e9b3f06411c654c5e59547732ad626381980baffe0a23fb0"
ROOT = Path(__file__).resolve().parent
FRAMEWORK = dict(name="pocketflow@1.0.4", source="https://github.com/The-Pocket/PocketFlow-Typescript",
                 commit="633112a84dfd7f78e21e9efed88c015c9574773a", bundle="vendor/pocketflow/index.js",
                 sha256="2164162d2ba75cff77d6aec56c3640aa7f694a6177e0aed9dc71e07262f7ed01")


def fingerprint(value):
    return hashlib.sha256(value).hexdigest()


def data_hash(data):
    return fingerprint(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())


def store(name, value):
    content = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    (ROOT / name).write_bytes(content)
    return fingerprint(content)


def load(data):
    return [([int(n) for n in cols[:-1]], int(cols[-1])) for line in data.decode("ascii").splitlines()
            if (cols := line.strip().split(",")) and len(cols) == 65]


def fit(rows, weights, epochs):
    for epoch in range(epochs):
        for raw, label in rows:
            features = [x / 16 for x in raw]
            scores = [sum(w * v for w, v in zip(line, features)) for line in weights]
            probs = [math.exp(y - max(scores)) for y in scores]
            norm = sum(probs)
            for j, line in enumerate(weights):
                step = .035 / (1 + epoch) * ((j == label) - probs[j] / norm)
                for i, v in enumerate(features):
                    line[i] += step * v
    return [[round(v, 8) for v in line] for line in weights]


def generate(path):
    if fingerprint((ROOT / FRAMEWORK["bundle"]).read_bytes()) != FRAMEWORK["sha256"]:
        raise ValueError("PocketFlow bundle changed")
    if fingerprint(path.read_bytes()) != ARCHIVE:
        raise ValueError("Expected the original UCI Optical Recognition of Handwritten Digits zip")
    with ZipFile(path) as source:
        train = load(source.read("optdigits.tra"))
        test = load(source.read("optdigits.tes"))
    if len(train) != 3823 or len(test) != 1797:
        raise ValueError("Unexpected source dimensions")
    weights = fit(train[:512], [[0.] * 64 for _ in range(10)], 3)
    parent = store("base.json", dict(model="digit-linear", weights=weights))
    tuned = fit(train[512:1536], weights, 2)
    store("tuned.json", dict(model="digit-tuned", weights=tuned, fine_tuned_from=parent))
    roles = [
        ("B1", "solo", ["observe", "classify"], "base.json", "digit-linear"),
        ("B2", "team", ["reader", "reviewer", "submit"], "base.json", "digit-linear"),
        ("B3", "tuned", ["observe", "classify"], "tuned.json", "digit-tuned"),
    ]
    agents = []
    for slot, name, stages, weights_file, model_name in roles:
        model = dict(name=model_name, weights=weights_file, predictor="model.js")
        if slot == "B3":
            model["fine_tuned_from"] = parent
        agents.append(dict(id=name, slot=slot, framework=FRAMEWORK, source="Local reference adapter for " + slot,
                           harness="team.js" if slot == "B2" else "solo.js",
                           model=model, stages=stages, config={"policy": "read-then-submit"}))
    tasks = []
    # Reserve rows 1..23 for the earlier engineering smoke test.
    for split, indices in (("dev", range(23, 27)), ("validation", range(27, 39)),
                           ("pilot", range(39, 47)), ("test", range(47, 57))):
        image = {f"uci-{i+1:04d}": {"input": test[i][0], "reference": test[i][1]} for i in indices}
        file = f"{split}.json"
        sha = store(file, image)
        for name, row in image.items():
            tasks.append(dict(id=name, split=split, goal="Identify the handwritten digit in two views",
                              input_digest=data_hash(row["input"]), target_env=dict(image=file, sha256=sha)))
    pack = dict(
        schema_version=2, domain="UCI Optdigits", updater_task_family="incremental-digit-classification",
        description="Two-view 8x8 digit classification. Local PocketFlow adapters and a programmatic judge.",
        # The three residues mod 3 exercise three different view partitions.
        agents=agents, seeds=[17, 31, 54], optimizers=["gepa", "grasp"],
        interventions=[dict(id="retain", kind="memory", content="memory.json", addresses="forgot_view",
                            verify=dict(probe="capacity", expect="2"))],
        episode=dict(tokens=16, wall_s=4, max_turns=12),
        budget=dict(episodes=1500, optimizer_tokens=800000, agent_tokens=24000, wall_s=8500),
        benchmarks=[dict(id="digits", source="https://doi.org/10.24432/C50P49", license="CC BY 4.0",
                         license_checked=True, reproducible=True,
                         protocol="Two disjoint views, one submission, exact digit; stage fractions and event labels.",
                         environment="environment.js", success_check="score.js", tasks=tasks,
                         neutral={"input": [0] * 64, "reference": 0, "single": True})],
    )
    (ROOT / "pack.json").write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    generate(parser.parse_args().archive)
