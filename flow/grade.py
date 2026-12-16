"""The trusted VeRO command. The editable target does not receive labels."""
import json
import sys
from pathlib import Path


def grade(request, output):
    request = request["request"]
    rows = []
    values = request["parameters"]
    for key in request["evaluation_set"]["selection"]["ids"]:
        record = values["predictions"][key]
        correct = record["output"] == values["answers"][key]
        rows.append(dict(case_id=key, status="success", output=record["output"],
                         metrics={"correct": int(correct)}, execution_trace=record["trace"]))
    mean = sum(x["metrics"]["correct"] for x in rows) / len(rows)
    output.write_text(json.dumps(dict(schema_version=1, status="success", cases=rows,
                                      metrics={"accuracy": mean}), allow_nan=False))


if __name__ == "__main__":
    grade(json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2]))
