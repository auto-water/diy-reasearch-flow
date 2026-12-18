"""Research handoff. Standard library only. Never execute a command from a proposal."""
import hashlib
import json
import os
import re
import shlex
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


class SelectionError(ValueError):
    pass


GROUPS = ("baselines", "benchmarks")
FIELDS = ("id", "name", "source", "revision", "license", "evidence", "why", "environment", "entry")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
DRAFT = "selection.json"


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    raw = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as stream:
        stream.write(raw + "\n")
    os.replace(stream.name, path)


def digest(data):
    content = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(content.encode()).hexdigest()


def directions(folder=None):
    info = dict(status="research_required", gate="selection", next="research_open_sources", guide="docs/agent.md",
                instructions="Research leading open-source baselines and benchmarks using official sources. "
                             "Show the shortlist to the user and wait for explicit confirmation before setup or runs. "
                             "Never invent tasks, labels or baselines.")
    if folder is None:
        return dict(**info, start='./ra init "DOMAIN"')
    return dict(**info, workspace=str(folder.resolve()), selection=str(folder / DRAFT),
                fields=list(FIELDS), then="./ra review " + shlex.quote(str(folder)))


def initialize(folder, domain):
    if not domain.strip():
        raise SelectionError("Supply a domain to research.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    save(folder / DRAFT, dict(domain=domain.strip(), baselines=[], benchmarks=[], comparison="", exclusions=""))
    return dict(**directions(folder), domain=domain.strip())


def require_text(value, label):
    if not isinstance(value, str) or not value.strip() or value.strip().casefold() in {
            "todo", "unknown", "tbd", "n/a", "...", "待定", "待核实", "未核实"}:
        raise SelectionError(f"Missing or unresolved {label}")
    return value.strip()


def require_link(value, label):
    url = urlsplit(value)
    if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
            or "." not in url.hostname or any(c.isspace() for c in value)):
        raise SelectionError(f"{label} needs a public upstream URL without credentials")


def validate(data):
    if not isinstance(data, dict) or data.keys() - {"domain", *GROUPS, "comparison", "exclusions"}:
        raise SelectionError("Use the selection.json created by ./ra init")
    for field in ("domain", "comparison"):
        require_text(data.get(field), field)
    if not isinstance(data.get("exclusions", ""), str):
        raise SelectionError("exclusions must be text")
    for group in GROUPS:
        rows = data.get(group)
        if not isinstance(rows, list) or not rows:
            raise SelectionError(f"Research and include at least one real upstream entry in {group}")
        ids = set()
        for i, row in enumerate(rows):
            label = f"{group}[{i}]"
            if not isinstance(row, dict) or set(row) - set(FIELDS):
                raise SelectionError(f"{label} accepts {', '.join(FIELDS)}")
            for field in FIELDS:
                require_text(row.get(field), f"{label}.{field}")
            if not KEY.fullmatch(row["id"]) or row["id"].casefold() in ids:
                raise SelectionError(f"Invalid or duplicate id in {label}")
            ids.add(row["id"].casefold())
            for field in ("source", "evidence"):
                require_link(row[field], f"{label}.{field}")
            if row["revision"].casefold().strip() in {"latest", "head", "main", "master", "最新版"}:
                raise SelectionError(f"Pin an upstream version or commit in {label}.revision")
            if row["license"].casefold().strip() in {"none", "proprietary", "closed", "无", "闭源"}:
                raise SelectionError(f"Check the open license in {label}")


def render(data, revision):
    lines = [f"# {data['domain']} · 待确认的研究范围", "",
             "仅完成资料调研。运行条件来自上游文档，复现情况尚待实测。"]
    for group, title in zip(GROUPS, ("开源基线", "开源基准")):
        lines += ["", "## " + title]
        for row in data[group]:
            lines += ["", f"### {row['name']} (`{row['id']}`)", "",
                      f"- 上游 {row['source']}", f"- 版本 {row['revision']}，许可 {row['license']}",
                      f"- 选择理由 {row['why']}", f"- 领先性或采用依据 {row['evidence']}",
                      f"- 官方入口 {row['entry']}", f"- 环境、费用和已知缺口 {row['environment']}"]
    lines += ["", "## 拟比较的组合、数据划分与指标", "", data["comparison"]]
    if data.get("exclusions"):
        lines += ["", "## 其他候选与排除原因", "", data["exclusions"]]
    lines += ["", "## 请研究者确认", "",
              f"请核实上面的基线、基准、版本和比较条件。认可本版请回复 `确认 {revision[:12]}`，"
              "需要调整可直接指出修改项。确认本身不会启动实验或产生费用。"]
    return "\n".join(lines)


def review(folder):
    data = read(folder / DRAFT)
    validate(data)
    path = folder / "review.json"
    previous = read(path) if path.is_file() else None
    if isinstance(previous, dict) and previous.get("selection") == data:
        md = folder / "review.md"
        if md.is_file() and md.read_text(encoding="utf-8") == render(data, digest(previous)) + "\n":
            return status(folder)
    review = dict(id=uuid4().hex, submitted=timestamp(), selection=data)
    save(folder / "review.md", render(data, digest(review)))
    save(path, review)
    return status(folder)


def current(folder, data=None, review=None):
    if not (folder / "review.json").is_file():
        raise SelectionError("Research upstream projects first, then use ./ra review WORKSPACE")
    if review is None:
        review = read(folder / "review.json")
    if data is None:
        data = read(folder / DRAFT)
    if review["selection"] != data:
        raise SelectionError("Selection changed. Review the updated list and obtain fresh confirmation.")
    validate(data)
    text = render(data, digest(review)) + "\n"
    md = folder / "review.md"
    if not md.is_file() or md.read_text(encoding="utf-8") != text:
        raise SelectionError("Review differs from the selection. Regenerate it before asking the user.")
    return review


def confirm(folder, reply):
    review = current(folder)
    revision = digest(review)
    if reply.strip() != "确认 " + revision[:12]:
        raise SelectionError("Require the researcher's explicit reply for this exact review.")
    if not confirmation(folder, revision):
        decision = dict(revision=revision, at=timestamp(), reply=reply.strip())
        # Keep the evidence from older selections interpretable after a revision.
        history = folder / "decisions"
        history.mkdir(mode=0o700, exist_ok=True)
        save(history / (revision + ".json"), dict(proposal=review, confirmation=decision))
        save(folder / "confirmation.json", decision)
    return status(folder)


def confirmation(folder, revision):
    path = folder / "confirmation.json"
    receipt = read(path) if path.is_file() else {}
    if (isinstance(receipt, dict) and receipt.get("revision") == revision and
            receipt.get("reply") == "确认 " + revision[:12] and receipt.get("at")):
        return receipt


def approved(folder):
    review = current(folder)
    receipt = confirmation(folder, digest(review))
    if not receipt:
        raise SelectionError("Waiting for the user to confirm the upstream shortlist.")
    return dict(workspace=str(folder.resolve()), proposal=review, confirmation=receipt)


def artifact(folder, filename):
    if Path(filename).is_absolute():
        raise SelectionError("Use a workspace-relative evidence path.")
    path = (folder / filename).resolve(strict=True)
    if not path.is_relative_to(folder.resolve()) or not path.is_file() or not path.stat().st_size:
        raise SelectionError("Provide a nonempty evidence file inside the workspace.")
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return dict(path=str(path.relative_to(folder.resolve())), sha256=checksum.hexdigest())


def check_pair(selection, baseline, benchmark):
    for group, key in zip(GROUPS, (baseline, benchmark)):
        if key not in {row["id"] for row in selection[group]}:
            raise SelectionError(f"{key} is not in the confirmed {group}.")


def record(folder, baseline, benchmark, recipe=None, log=None, blocked=None, files=()):
    receipt = approved(folder)
    revision = receipt["confirmation"]["revision"]
    check_pair(receipt["proposal"]["selection"], baseline, benchmark)
    item = dict(id=uuid4().hex, baseline=baseline, benchmark=benchmark, revision=revision, recorded=timestamp())
    if blocked is not None:
        if recipe or log or files:
            raise SelectionError("Record the blocker separately from a completed attempt.")
        item.update(status="blocked", reason=require_text(blocked, "reason"))
    elif recipe and log:
        evidence = [artifact(folder, name) for name in (recipe, log, *files)]
        if len(evidence) != len({f["path"] for f in evidence}):
            raise SelectionError("The reproduction guide, raw output and additional files must be distinct.")
        item.update(status="evidence_recorded", recipe=evidence[0], log=evidence[1], files=evidence[2:])
    else:
        raise SelectionError("Provide --recipe and --log, or give a reason with --blocked.")
    destination = folder / "records" / revision
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = destination / (digest(item) + ".json")
    save(path, item)
    return dict(record=str(path), **item)


def status(folder, *, verify=False):
    data = read(folder / DRAFT)
    if not isinstance(data, dict):
        raise SelectionError("Expected a selection.json object.")
    base = dict(workspace=str(folder.resolve()), selection=str(folder / DRAFT), domain=data.get("domain"))
    path = folder / "review.json"
    review = read(path) if path.exists() else None
    if not isinstance(review, dict) or review.get("selection") != data:
        return dict(**directions(folder), domain=data.get("domain"))
    current(folder, data, review)
    revision = digest(review)
    base.update(review=str(folder / "review.md"), revision=revision[:12])
    if not confirmation(folder, revision):
        return dict(**base, status="waiting", gate="selection", next="ask_user",
                    prompt=render(data, revision))
    attempts = []
    checked = 0
    for path in sorted((folder / "records" / revision).glob("*.json")):
        item = read(path)
        if digest(item) != path.stem or item["revision"] != revision:
            raise SelectionError("Evidence record changed or refers to another selection.")
        check_pair(data, item["baseline"], item["benchmark"])
        if verify and item["status"] == "evidence_recorded":
            for file in (item["recipe"], item["log"], *item["files"]):
                if artifact(folder, file["path"]) != file:
                    raise SelectionError(f"Evidence changed for {item['baseline']} on {item['benchmark']}.")
                checked += 1
        attempts.append(dict(record=str(path), **item))
    return dict(**base, status="confirmed", next="inspect_records" if attempts else "reproduce_upstream",
                records=sorted(attempts, key=lambda a: a["recorded"]), file_hashes_checked=bool(checked),
                files_checked=checked,
                guide="docs/reproduction.md",
                confirmation=str(folder / "confirmation.json"),
                instructions="Use the selected upstream tools and official tasks. Document the exact environment, "
                             "commands and raw evidence. Report missing resources. No pack required.")


def check_pack(receipt, raw):
    """An optional local pack can use only reviewed sources. A paper title is not a source."""
    selection = receipt["proposal"]["selection"]
    if not isinstance(raw, dict) or raw.get("synthetic") or raw.get("domain") != selection["domain"]:
        raise SelectionError("Synthetic material or a different domain cannot enter the approved comparison.")
    for group, key in zip(GROUPS, ("agents", "benchmarks")):
        sources = {r["id"]: r["source"] for r in selection[group]}
        if not isinstance(raw.get(key), list) or not raw[key]:
            raise SelectionError(f"No {key} supplied")
        for item in raw[key]:
            if (not isinstance(item, dict) or item.get("id") not in sources
                    or item.get("source") != sources[item["id"]]):
                raise SelectionError(f"Unapproved {key} id or source. Review the upstream selection first.")


def check_study(study, *, continuing=False):
    """Offline verification uses the recorded decision. Resuming also requires the current decision."""
    if not study.has("upstream.json"):
        if continuing:
            raise SelectionError("Legacy study has no upstream selection. Read or verify it, then start with ./ra init.")
        return
    receipt = study.get("upstream.json")
    revision = digest(receipt["proposal"])
    validate(receipt["proposal"]["selection"])
    if (receipt["confirmation"]["revision"] != revision
            or receipt["confirmation"]["reply"] != "确认 " + revision[:12]):
        raise SelectionError("Invalid upstream confirmation in the study snapshot.")
    check_pack(receipt, study.get("pack.json"))
    if continuing and approved(Path(receipt["workspace"])) != receipt:
        raise SelectionError("The approved selection changed. Start a new study.")
