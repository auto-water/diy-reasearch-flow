"""Bounded arXiv discovery. Bibliographic candidates never become measured runs implicitly."""
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .workspace import SelectionError, read, save as write
from . import claude


def parse(xml):
    result = {}
    for entry in ET.fromstring(xml).findall("{*}entry"):
        def field(key):
            return " ".join(entry.findtext("{*}" + key, "").split())

        ref = field("id").split("/abs/")[-1]
        if re.fullmatch(r"\d{4}\.\d{4,5}v\d+", ref) and field("title"):
            result[ref] = dict(title=field("title"), summary=field("summary")[:1400],
                               published=field("published")[:10], source="https://arxiv.org/abs/" + ref)
    return result


def search(topic, limit):
    if not 1 <= limit <= 30:
        raise SelectionError("Use 1 to 30 records per arXiv query")
    terms = re.sub(r'["\n\r]', " ", topic).strip()
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "search_query": f'all:"{terms}"', "sortBy": "relevance", "max_results": limit})
    with urllib.request.urlopen(url, timeout=30) as response:
        try:
            return parse(response.read(2500000))
        except ET.ParseError as exc:
            raise SelectionError("arXiv returned invalid XML. Check primary sources directly.") from exc


def validate(answer, papers):
    from .research import require, note

    result = []
    for row in answer.get("candidates", []):
        require(row.get("paper") in papers, "A candidate must cite a retrieved paper ID")
        require(row.get("role") in {"baseline", "benchmark", "optimizer", "method"})
        result.append(dict(paper=row["paper"], role=row["role"], name=note(row, "name"),
                           evidence=note(row, "evidence")))
    return dict(candidates=result, gaps=note(answer, "gaps"))


def survey(folder, topic, limit, engine):
    import asyncio

    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    dest = folder / "literature.json"
    if dest.exists():
        inventory = read(dest)
        if inventory["topic"] != topic:
            raise SelectionError("Use another folder for a different query")
    else:
        inventory = dict(topic=topic, papers=search(topic, limit))
        write(dest, inventory)
    papers = inventory["papers"]
    selected = folder / "candidates.json"
    if engine == "claude" and papers and not selected.exists():
        raw, usage = asyncio.run(claude.complete(
            'Identify leads on leading open-source baselines and official benchmarks. State the evidence '
            'and the checks still needed on official sources. Never invent software, '
            'repositories, results or names. Use only supplied paper IDs including version. '
            'Return {"candidates":[{"paper":"id","role":"baseline|benchmark|optimizer|method",'
            '"name":"short exact name","evidence":"brief relevance and missing implementation checks"}],'
            '"gaps":"uncovered needs"}. No quotas. Use one role per record.',
            inventory))
        write(selected, {**validate(raw, papers), "usage": usage})
    lines = [f"# {topic} · arXiv 初筛", "",
             "仅按标题和摘要检索。请核实官方仓库、开源许可、榜单与评测入口，向用户展示选型并等待确认。", ""]
    if selected.exists():
        result = validate(read(selected), papers)
        for row in result["candidates"]:
            lines.append(f"- {row['role']} · [{row['name']}]({papers[row['paper']]['source']})，{row['evidence']}")
        lines += ["", result["gaps"], ""]
    lines += ["## 来源", ""]
    lines.extend(f"- [{p['title']}]({p['source']})" for p in papers.values())
    if not papers:
        lines.append("本次精确短语检索无可用记录，换用英文短语或更宽泛的关键词重试。")
    write(folder / "survey.md", "\n".join(lines))
    print(f"{len(papers)} papers · {folder / 'survey.md'}")
    return len(papers)
