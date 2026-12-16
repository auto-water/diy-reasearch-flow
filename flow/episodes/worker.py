"""Local JSON worker. Guest contexts have no filesystem, shell, network or host callbacks."""
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

import quickjs


def encode(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


class Context:
    def __init__(self, source, deadline, framework=None):
        self.vm = quickjs.Context()
        self.vm.set_memory_limit(32 * 1024 * 1024)
        self.vm.set_max_stack_size(512 * 1024)
        self.deadline = deadline
        self.set_limit()
        if framework:
            self.vm.eval('const framework = (() => { const module = {exports: {}};\n'
                         + framework + '\nreturn module.exports; })();')
        self.vm.eval('"use strict";\n' + source)

    def set_limit(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        self.vm.set_time_limit(remaining)

    def call(self, name, data):
        self.set_limit()
        # Resolve pure JavaScript promises without giving guests an event loop or host APIs.
        text = self.vm.eval("""
        (() => {
            const result = %s(JSON.parse(%s));
            if (typeof result?.then !== "function") return JSON.stringify(result);
            let output;
            result.then(value => { output = JSON.stringify(value); });
            return () => output;
        })()
        """ % (name, encode(encode(data))))
        if callable(text):
            while self.vm.execute_pending_job():
                self.set_limit()
            text = text()
        if not isinstance(text, str) or len(text) > 300_000:
            raise ValueError("Invalid adapter output")
        return json.loads(text)

    def mount(self, resources):
        # Guest file access is limited to this read-only map, never a host pathname.
        assets = {}
        with tempfile.TemporaryDirectory() as directory:
            for key, entry in resources.items():
                if entry["kind"] == "skill":
                    path = Path(directory) / (key + ".md")
                    path.write_bytes(entry["content"].encode())
                    assets[key] = path.read_bytes().decode()
        self.vm.eval("""
        (() => {
            const files = JSON.parse(%s);
            const reads = new Set();
            Object.defineProperty(globalThis, "readSkill", {value: name => {
                if (!Object.hasOwn(files, name)) throw Error("unknown skill");
                reads.add(name);
                return files[name];
            }});
            Object.defineProperty(globalThis, "_flowReads", {value: () => Array.from(reads)});
        })();
        """ % encode(encode(assets)))


class Failure(Exception):
    pass


def classify(query, timeout):
    pixels = query["pixels"]
    if not isinstance(pixels, list) or len(pixels) != 64 or not all(
            type(p) is int and 0 <= p <= 16 for p in pixels):
        raise Failure("agent_error")
    if __name__ == "__main__":
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from flow import claude
    answer, receipt = asyncio.run(claude.complete(
        'Recognize one handwritten digit. Row-major 8x8 grayscale pixels, 0 to 16. '
        'Return {"digit":0} with your actual digit.', {"pixels": pixels}, timeout=min(timeout, 300)))
    digit = answer["digit"]
    if type(digit) is not int or not 0 <= digit <= 9 or receipt["model"] != claude.MODEL:
        raise Failure("agent_error")
    return {"model": receipt["model"], "digit": digit, "tokens": claude.receipt_tokens(receipt)}, receipt


class Counters:
    def __init__(self, budget):
        self.budget = budget
        self.total = 0

    def add(self, value):
        if type(value) is not int or value < 0:
            raise Failure("agent_error")
        self.total += value
        if self.total > self.budget:
            raise Failure("budget_exhausted")


def execute(job, progress):
    request = job["request"]
    limits = request["budget"]
    deadline = time.monotonic() + limits["wall_s"]
    usage = Counters(limits["tokens"])
    steps, lifecycle, probes = [], [], []
    result = dict(status="agent_error", lifecycle=lifecycle, transcript=steps, probes=probes,
                  artifacts={}, claimed={}, usage={}, triggered=[])
    env = None
    phase = "env_unreachable"

    def mark(name):
        lifecycle.append(name)
        progress(dict(event=name))

    def setup():
        nonlocal env
        env = Context(job["environment"], deadline)
        if env.call("provision", job["image"]) is not True:
            raise Failure("env_unreachable")
        mark("provision")
        if env.call("healthcheck", None) is not True:
            raise Failure("env_unreachable")
        mark("healthcheck")
        initial = env.call("reset", {"seed": request["seed"]})
        if not isinstance(initial, dict):
            raise Failure("env_unreachable")
        mark("reset")
        return initial

    try:
        observation = setup()
        phase = "agent_error"
        model = None
        if job["provider"] == "local":
            model = Context(job["predictor"], deadline)
            if model.call("loadModel", job["weights"]) != job["model"]:
                raise Failure("agent_error")
            result["model"] = job["model"]
        result["receipts"] = []
        model_allowance = limits["tokens"]
        harness = Context(job["harness"], deadline, job.get("framework"))
        public = {**request, "config": job["config"]}
        contents = {i["id"]: {"kind": i["kind"], "content": i["content"]} for i in job["changes"]}
        harness.mount(contents)
        public_contents = {k: ({"kind": "skill"} if v["kind"] == "skill" else v)
                           for k, v in contents.items()}
        if harness.call("start", {**public, "resources": public_contents}) is not True:
            raise Failure("agent_error")
        for change in job["changes"]:
            key = change["id"]
            probe = {"id": key, "question": change["verify"]["probe"]}
            control = Context(job["harness"], deadline, job.get("framework"))
            control.mount({k: v for k, v in contents.items() if k != key})
            without = {k: v for k, v in public_contents.items() if k != key}
            if control.call("start", {**public, "resources": without, "interventions": list(without)}) is not True:
                raise Failure("agent_error")
            off = control.call("probe", probe)
            reply = harness.call("probe", probe)
            probes.append({"id": key, "observed": reply, "control": off})
            if reply != change["verify"]["expect"] or reply == off:
                result["reason"] = "probe_failed"
                raise Failure("agent_error")

        seen = set()
        queries = 0
        for turn in range(limits["max_turns"]):
            decision = harness.call("step", observation)
            if not isinstance(decision, dict):
                raise Failure("agent_error")
            if ("query" in decision) == ("action" in decision):
                raise Failure("agent_error")
            stage = decision.get("stage")
            if stage not in job["stages"]:
                raise Failure("agent_error")
            seen.add(stage)
            triggered = decision.get("triggered", [])
            if not isinstance(triggered, list) or not set(triggered) <= contents.keys():
                raise Failure("agent_error")
            result["triggered"] = sorted(set(result["triggered"]) | set(triggered))
            event = {"turn": turn, "stage": stage, "observation": observation, "decision": decision}
            event["skills"] = {k: hashlib.sha256(contents[k]["content"].encode()).hexdigest()
                               for k in harness.call("_flowReads", None)}
            steps.append(event)
            progress({"event": "turn", "turn": turn, "stage": stage})
            if "query" in decision:
                if model:
                    reply = model.call("predict", decision["query"])
                else:
                    if model_allowance < job["request_tokens"]:
                        raise Failure("budget_exhausted")
                    model_allowance -= job["request_tokens"]
                    reply, receipt = classify(decision["query"], deadline - time.monotonic())
                    result["receipts"].append(receipt)
                    result["model"] = reply["model"]
                    if reply["tokens"] > job["request_tokens"]:
                        usage.total += reply["tokens"]
                        raise Failure("budget_exhausted")
                if reply["model"] != job["model"]:
                    raise Failure("agent_error")
                usage.add(reply["tokens"])
                queries += 1
                event["model_response"] = reply
                observation = {"model_response": reply}
                continue
            phase = "env_unreachable"
            response = env.call("advance", decision["action"])
            phase = "agent_error"
            if not response.get("done"):
                observation = response["observation"]
                continue
            if seen != set(job["stages"]) or not queries or not result.get("model"):
                result["reason"] = "incomplete_stages"
                raise Failure("agent_error")
            claimed = decision.get("claimed", {})
            if (not isinstance(claimed, dict) or not isinstance(claimed.get("labels"), list)
                    or not all(isinstance(label, str) for label in claimed["labels"])):
                raise Failure("agent_error")
            if not isinstance(response.get("artifacts"), dict):
                raise Failure("env_unreachable")
            for change in job["changes"]:
                if change["kind"] == "skill" and change["id"] not in event["skills"]:
                    result["reason"] = "no_skill_trace"
                    raise Failure("agent_error")
            result.update(status="ok", artifacts=response["artifacts"], claimed=claimed)
            break
        else:
            raise Failure("budget_exhausted")
    except Failure as error:
        result["status"] = str(error)
    except TimeoutError:
        result["status"] = "budget_exhausted"
    except Exception as error:
        result.update(status="budget_exhausted" if "interrupted" in str(error) else phase,
                      reason=type(error).__name__)
    finally:
        if env is not None:
            try:
                if env.call("teardown", None) is not True:
                    raise ValueError
                mark("teardown")
            except Exception:
                if result["status"] == "ok":
                    result.update(status="env_unreachable", reason="teardown_failed")
        result["usage"]["tokens"] = usage.total
    return result


def emit(data):
    print(encode(data), flush=True)


if __name__ == "__main__":
    emit({"event": "result", "result": execute(json.load(sys.stdin), emit)})
