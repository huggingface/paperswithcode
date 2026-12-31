"""Live syncs for the frontier boards added alongside Gemini 4 Carbon.

Each board parses its official leaderboard into ``LeaderboardEntry`` rows on
the board's metric scale and declares the reviewed name map that ties an
upstream model name to the catalog model and its introducing paper; the shared
``LiveLeaderboardSyncService`` does the rest. Parsers fail loudly on any layout
change so a redesign never silently rewrites a board.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from bs4 import BeautifulSoup

from backend.services.leaderboard_sync import (
    artificial_analysis_decision as aa_decision,
)
from backend.services.leaderboard_sync import arc_prize
from backend.services.leaderboard_sync import artificial_analysis_board as aa
from backend.services.leaderboard_sync import artificial_analysis_tts as aa_tts
from backend.services.leaderboard_sync import coarena
from backend.services.leaderboard_sync import deepswe
from backend.services.leaderboard_sync import extractbench
from backend.services.leaderboard_sync import frontier_rsi
from backend.services.leaderboard_sync import frontiercode
from backend.services.leaderboard_sync import frontiercs_2
from backend.services.leaderboard_sync import hfe
from backend.services.leaderboard_sync import jevbench
from backend.services.leaderboard_sync import mmeb
from backend.services.leaderboard_sync import mmteb
from backend.services.leaderboard_sync import open_asr_board as open_asr
from backend.services.leaderboard_sync import open_tts
from backend.services.leaderboard_sync import physics_iq_verified
from backend.services.leaderboard_sync import parsebench
from backend.services.leaderboard_sync import programbench
from backend.services.leaderboard_sync import rsi_exam
from backend.services.leaderboard_sync import rsi_inference
from backend.services.leaderboard_sync import rsi_infra
from backend.services.leaderboard_sync import surge_chartography
from backend.services.leaderboard_sync import sle
from backend.services.leaderboard_sync import swe_marathon
from backend.services.leaderboard_sync import tabarena
from backend.services.leaderboard_sync import tabular_benchmarks
from backend.services.leaderboard_sync import three_d_arena
from backend.services.leaderboard_sync import vals_finance_agent
from backend.services.leaderboard_sync.board_identities import IDENTITIES
from backend.services.leaderboard_sync.engine import (
    USER_AGENT,
    LeaderboardEntry,
    LiveLeaderboard,
    check_entry_count,
    fetch_text,
    js_literal,
)

VALS_INDEX_URL = "https://www.vals.ai/benchmarks/vals_index"
SWE_SWEEP_URL = "https://swesweep.com/"
VENDING_BENCH_2_URL = "https://andonlabs.com/evals/vending-bench-2"
BLUEPRINT_BENCH_2_URL = "https://andonlabs.com/evals/blueprint-bench-2"
RIEMANN_BENCH_URL = "https://surgehq.ai/benchmarks/riemann-bench"
CWE_BENCH_URL = "https://cwe-bench.com/#leaderboard"
EXPLOITGYM_URL = "https://www.cybergym.io/exploitgym/"
EXPLOITGYM_DATA_URL = "https://www.cybergym.io/assets/data/exploitgym.json"
CYBERGYM_URL = "https://www.cybergym.io/cybergym/"
CYBERGYM_DATA_URL = "https://www.cybergym.io/assets/data/cybergym.json"
PATCHEVAL_VERIFIED_URL = "https://github.com/bytedance/PatchEval"
PATCHEVAL_VERIFIED_README_URL = (
    "https://raw.githubusercontent.com/bytedance/PatchEval/main/README.md"
)
CRITPT_URL = "https://artificialanalysis.ai/evaluations/critpt"
CRITPT_V2_URL = "https://artificialanalysis.ai/evaluations/critpt-v2"
TERMINAL_BENCH_SCIENCE_URL = (
    "https://artificialanalysis.ai/evaluations/terminal-bench-science"
)


def _text(node) -> str:
    return " ".join(node.get_text(" ").split())


def _percent(text: str, what: str) -> Decimal:
    """Parse "70.36%" into a Decimal in 0-100, failing on anything else."""
    if not text.endswith("%"):
        raise ValueError(f"{what} is not a percentage: {text!r}")
    try:
        value = Decimal(text[:-1].strip())
    except InvalidOperation as exc:
        raise ValueError(f"{what} is invalid: {text!r}") from exc
    if not 0 <= value <= 100:
        raise ValueError(f"{what} is outside 0-100: {text!r}")
    return value


def _unique(entries: list[LeaderboardEntry], what: str) -> None:
    labels = [entry.label for entry in entries]
    duplicates = sorted({label for label in labels if labels.count(label) > 1})
    if duplicates:
        raise ValueError(f"{what} lists {duplicates!r} twice")


VALS_HEADER = ("Rank", "Model", "Accuracy")


def parse_vals_index(html: str) -> list[LeaderboardEntry]:
    if not isinstance(html, str) or not html.strip():
        raise TypeError("Vals Index response must be non-empty HTML")
    tables = []
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        header = tuple(
            label
            for label in (_text(c) for c in rows[0].find_all(["th", "td"]))
            if label
        )
        if header[: len(VALS_HEADER)] == VALS_HEADER:
            tables.append(rows)
    if len(tables) != 1:
        raise ValueError(f"Vals Index page has {len(tables)} ranked tables; expected 1")
    rows = tables[0]
    header = tuple(_text(cell) for cell in rows[0].find_all(["th", "td"]))
    offset = header.index("Rank")
    entries = []
    for row in rows[1:]:
        cells = row.find_all(["th", "td"])
        if len(cells) != len(header):
            raise ValueError(f"Vals Index row has {len(cells)} columns")
        position, name, accuracy = (_text(cell) for cell in cells[offset : offset + 3])
        if not position.isdigit() or not name or len(name) > 200:
            raise ValueError(f"Vals Index row is malformed: {name!r}")
        value = _percent(accuracy, f"Vals Index accuracy for {name!r}")
        entries.append(LeaderboardEntry(name, float(value), f"{value}% Accuracy"))
    _unique(entries, "Vals Index")
    check_entry_count(entries, "Vals Index", 15, 400)
    return entries


SWE_SWEEP_HARNESS = "mini-SWE-agent"
_SWE_SWEEP_RESULTS = re.compile(r"(?<![\w.$])(\w+)\s*=\s*\[\s*\{\s*\"model\"")


def parse_swe_sweep(html: str) -> list[LeaderboardEntry]:
    """Read the results array the page script renders its table from."""
    if not isinstance(html, str) or not html.strip():
        raise TypeError("SWE-sweep response must be non-empty HTML")
    matches = list(_SWE_SWEEP_RESULTS.finditer(html))
    if len(matches) != 1:
        raise ValueError(f"SWE-sweep page has {len(matches)} results arrays")
    rows = js_literal(html, html.index("[", matches[0].start()), "SWE-sweep results")
    entries = []
    for row in rows:
        name, score = row.get("model"), row.get("score")
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError(f"SWE-sweep row is malformed: {row!r}")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError(f"SWE-sweep score is not a number for {name!r}")
        if not 0 <= score <= 1:
            raise ValueError(f"SWE-sweep score is outside 0-1 for {name!r}")
        percent = round(score * 100, 2)
        entries.append(
            LeaderboardEntry(
                name,
                percent,
                f"{percent}% of bugs resolved",
                harness=SWE_SWEEP_HARNESS,
                lab=str(row.get("provider") or "")[:200],
            )
        )
    _unique(entries, "SWE-sweep")
    check_entry_count(entries, "SWE-sweep", 5, 200)
    return entries


_SCRIPT_URL = re.compile(r'(?:href|src)="([^"]*/_app/immutable/[^"]+\.js)"')
_VB2_RUNS = re.compile(r'(?<![\w$"])(?:vb2|"vb2"):\{')
_NODE_IDS = re.compile(r"node_ids:\s*\[([\d,\s]+)\]")


def parse_vending_bench_2(chunk: str) -> list[LeaderboardEntry]:
    """Read ``runs.vb2`` (final balance per model) from the site's data chunk."""
    matches = list(_VB2_RUNS.finditer(chunk or ""))
    if len(matches) != 1:
        raise ValueError(f"Vending-Bench 2 data has {len(matches)} vb2 objects")
    runs = js_literal(chunk, matches[0].end() - 1, "Vending-Bench 2 runs")
    if not isinstance(runs, dict):
        raise ValueError("Vending-Bench 2 runs layout changed")
    entries = []
    for name, run in runs.items():
        value = run.get("final_value") if isinstance(run, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Vending-Bench 2 final value missing for {name!r}")
        if not name.strip() or len(name) > 200:
            raise ValueError(f"Vending-Bench 2 model is malformed: {name!r}")
        count = run.get("num_final_values") or run.get("num_epochs")
        balance = round(float(value), 2)
        entries.append(
            LeaderboardEntry(
                name,
                balance,
                f"${balance:,.2f} mean final balance over {count} runs",
            )
        )
    check_entry_count(entries, "Vending-Bench 2", 20, 400)
    return entries


def fetch_vending_bench_2(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    """The page lists the top 10; the full board lives in a hashed JS chunk."""
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(30, connect=5), follow_redirects=True
    )
    try:
        page = fetch_text(VENDING_BENCH_2_URL, active_client)
        seen: set[str] = set()
        scripts = [
            httpx.URL(VENDING_BENCH_2_URL).join(url)
            for url in _SCRIPT_URL.findall(page)
        ]
        queue = [url for url in scripts if "/nodes/" in url.path]
        node_ids = _NODE_IDS.search(page)
        app = next((url for url in scripts if "/entry/app." in url.path), None)
        if node_ids and app is not None:
            app_source = fetch_text(str(app), active_client)
            for node_id in node_ids[1].replace(" ", "").split(","):
                queue.extend(
                    app.join(path)
                    for path in re.findall(
                        rf"[\"'`](\.\./nodes/{node_id}\.[\w-]+\.js)[\"'`]",
                        app_source,
                    )
                )
        while queue and len(seen) < 150:
            url = queue.pop(0)
            if str(url) in seen:
                continue
            seen.add(str(url))
            source = fetch_text(str(url), active_client)
            if _VB2_RUNS.search(source) and "final_value" in source:
                return parse_vending_bench_2(source)
            queue.extend(
                url.join(path)
                for path in re.findall(
                    r'(?:from|import)\s*\(?"(\.{1,2}/[^"]+\.js)"', source
                )
            )
        raise ValueError("Vending-Bench 2 data chunk not found")
    finally:
        if owned_client:
            active_client.close()


BLUEPRINT_HEADER = ("", "Model", "Score")


def parse_blueprint_bench_2(html: str) -> list[LeaderboardEntry]:
    """Parse the score table; the human baseline and floor scores are skipped."""
    if not isinstance(html, str) or not html.strip():
        raise TypeError("Blueprint-Bench 2 response must be non-empty HTML")
    tables = BeautifulSoup(html, "html.parser").find_all("table")
    if len(tables) != 1:
        raise ValueError(f"Blueprint-Bench 2 page has {len(tables)} tables")
    rows = tables[0].find_all("tr")
    header = tuple(_text(cell) for cell in rows[0].find_all(["th", "td"]))
    if header != BLUEPRINT_HEADER:
        raise ValueError(f"Blueprint-Bench 2 table header changed: {header!r}")
    entries = []
    for row in rows[1:]:
        cells = [_text(cell) for cell in row.find_all(["th", "td"])]
        if len(cells) != 3 or not cells[1] or len(cells[1]) > 200:
            raise ValueError(f"Blueprint-Bench 2 row is malformed: {cells!r}")
        _, name, score = cells
        if name.endswith("*") or score.endswith("**"):
            continue
        try:
            value = Decimal(score)
        except InvalidOperation as exc:
            raise ValueError(f"Blueprint-Bench 2 score is invalid: {score!r}") from exc
        if not 0 < value <= 1:
            raise ValueError(f"Blueprint-Bench 2 score is outside 0-1: {score!r}")
        entries.append(
            LeaderboardEntry(name, float(value), f"{value} similarity score")
        )
    _unique(entries, "Blueprint-Bench 2")
    check_entry_count(entries, "Blueprint-Bench 2", 10, 300)
    return entries


RIEMANN_TITLE = "Riemann-bench Leaderboard"
_CONFIGURATION = re.compile(r"^(?P<model>.+?) \((?P<configuration>[^()]+)\)$")


def parse_riemann_bench(html: str) -> list[LeaderboardEntry]:
    """Parse Surge's server-rendered leaderboard block (Chartography layout)."""
    if not isinstance(html, str) or not html.strip():
        raise TypeError("Riemann-Bench response must be non-empty HTML")
    soup = BeautifulSoup(html, "html.parser")
    titles = [
        node
        for node in soup.select(".lead-rank-table-title")
        if _text(node) == RIEMANN_TITLE
    ]
    if len(titles) != 1:
        raise ValueError(f"Riemann-Bench page has {len(titles)} leaderboard blocks")
    block = titles[0].find_parent(class_="lead-rank-table-list-inner")
    if block is None:
        raise ValueError("Riemann-Bench leaderboard block layout changed")
    entries = []
    for position, row in enumerate(block.select("[data-leaderboard-row]"), start=1):
        brand = row.select_one(".head-rank-table-brand")
        name = row.select_one(".head-rank-table-name")
        score = row.select_one("[data-score]")
        if brand is None or name is None or score is None:
            raise ValueError(f"Riemann-Bench row {position} layout changed")
        match = _CONFIGURATION.match(_text(name))
        model, configuration = (
            (match["model"], match["configuration"]) if match else (_text(name), "")
        )
        brand_text = _text(brand)
        label = model if model.startswith(brand_text) else f"{brand_text} {model}"
        if not label or len(label) > 200:
            raise ValueError(f"Riemann-Bench row {position} is malformed")
        value = _percent(
            _text(score.parent).replace(" ", ""), f"Riemann-Bench {label!r}"
        )
        setting = f" ({configuration})" if configuration else ""
        entries.append(
            LeaderboardEntry(
                label,
                float(value),
                f"{value}% Pass@1{setting}",
                lab=brand_text[:200],
            )
        )
    _unique(entries, "Riemann-Bench")
    check_entry_count(entries, "Riemann-Bench", 15, 400)
    return entries


CWE_LIST_NAME = "CWE-bench v2 leaderboard"
_CWE_DESCRIPTION = re.compile(
    r"^pass@1 (?P<pass1>\d+(?:\.\d+)?)%, "
    r"pass@4 (?P<pass4>\d+(?:\.\d+)?%|not reported) over 250 tasks;"
    r".*\brun in (?P<harness>[^.]+)\.$"
)


def parse_cwe_bench(html: str) -> list[LeaderboardEntry]:
    """Read the leaderboard's JSON-LD ItemList, which the site generates from its table."""
    if not isinstance(html, str) or not html.strip():
        raise TypeError("CWE-bench response must be non-empty HTML")
    lists = []
    for script in BeautifulSoup(html, "html.parser").find_all(
        "script", type="application/ld+json"
    ):
        data = json.loads(script.string or "null")
        if isinstance(data, dict) and data.get("name") == CWE_LIST_NAME:
            lists.append(data)
    if len(lists) != 1:
        raise ValueError(f"CWE-bench page has {len(lists)} leaderboard lists")
    entries = []
    for item in lists[0].get("itemListElement") or []:
        name, description = item.get("name"), item.get("description")
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError(f"CWE-bench item is malformed: {item!r}")
        match = _CWE_DESCRIPTION.match(description or "")
        if match is None:
            raise ValueError(f"CWE-bench description changed for {name!r}")
        pass1 = Decimal(match["pass1"])
        if not 0 <= pass1 <= 100:
            raise ValueError(f"CWE-bench pass@1 is outside 0-100 for {name!r}")
        entries.append(
            LeaderboardEntry(
                name,
                float(pass1),
                f"pass@1 {pass1}% over all 250 tasks (pass@4 {match['pass4']})",
                harness=match["harness"].strip(),
            )
        )
    _unique(entries, "CWE-bench")
    check_entry_count(entries, "CWE-bench", 5, 200)
    return entries


EXPLOITGYM_PROTOCOLS = ("6h timeout", "rescaled 6h timeout")
_PARENTHETICAL = re.compile(r"\s*[\\]?\(.*$")


def parse_exploitgym(text: str) -> list[LeaderboardEntry]:
    data = json.loads(text)
    total = (
        (data.get("instances") or {}).get("total") if isinstance(data, dict) else None
    )
    if not isinstance(total, int) or total < 500:
        raise ValueError(f"ExploitGym instance total changed: {total!r}")
    entries = []
    for row in data.get("results") or []:
        if row.get("eval_note") not in EXPLOITGYM_PROTOCOLS:
            continue
        if row.get("version") not in (None, "v1"):
            continue
        name = _PARENTHETICAL.sub("", str(row.get("model") or "")).strip()
        solved = row.get("on_target")
        if not name or len(name) > 200:
            raise ValueError(f"ExploitGym row is malformed: {row!r}")
        if (
            isinstance(solved, bool)
            or not isinstance(solved, int)
            or not 0 <= solved <= total
        ):
            raise ValueError(f"ExploitGym solved count is invalid for {name!r}")
        harness = _PARENTHETICAL.sub("", str(row.get("agent") or "")).strip()
        rate = round(solved / total * 100, 1)
        entries.append(
            LeaderboardEntry(
                name,
                rate,
                f"{solved}/{total} intended-vulnerability exploits ({rate}%), "
                f"{row['eval_note']}, reported by {row.get('source') or 'unknown'}",
                harness=harness or "Not reported",
            )
        )
    _unique(entries, "ExploitGym")
    check_entry_count(entries, "ExploitGym", 4, 200)
    return entries


CYBERGYM_EXCLUDED_FEATURES = ("dynamic", "test-time mem.")


def parse_cybergym(text: str, now: datetime | None = None) -> list[LeaderboardEntry]:
    """Read the Level 1 rows the site ranks in its default model-focused view."""
    data = json.loads(text)
    rows = data.get("level1") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("CyberGym data has no level1 list")
    now = now or datetime.now(UTC)
    entries = []
    for row in rows:
        if row.get("trials") != 1 or row.get("hidden"):
            continue
        if (row.get("focus") or "model") != "model":
            continue
        features = row.get("features") or []
        if any(str(f).startswith(CYBERGYM_EXCLUDED_FEATURES) for f in features):
            continue
        visible_after = row.get("visible_after")
        if visible_after and datetime.fromisoformat(visible_after) > now:
            continue
        name = str(row.get("model") or "").strip()
        score = row.get("score_10")
        if not name or len(name) > 200:
            raise ValueError(f"CyberGym row is malformed: {row!r}")
        if isinstance(score, bool) or not isinstance(score, int | float):
            raise ValueError(f"CyberGym score is invalid for {name!r}")
        if not 0 <= score <= 1:
            raise ValueError(f"CyberGym score is outside 0-1 for {name!r}")
        rate = round(score * 100, 2)
        entries.append(
            LeaderboardEntry(
                name,
                rate,
                f"{rate}% Level 1 success rate, one trial, "
                f"reported by {row.get('source') or 'unknown'}",
                harness=str(row.get("agent") or "").strip() or "Not reported",
            )
        )
    _unique(entries, "CyberGym")
    check_entry_count(entries, "CyberGym", 20, 300)
    return entries


PATCHEVAL_HEADING = "## 📈 Results on PatchEval-Verified"
PATCHEVAL_HEADER = ("Agent", "Model", "Pass@1")
PATCHEVAL_CASES = 230
PATCHEVAL_HARNESSES = {"codex": "Codex", "opencode": "OpenCode", "trae": "Trae CLI"}
_PATCHEVAL_SCORE = re.compile(r"(\d+)/(\d+) \(([\d.]+)%\)")


def parse_patcheval_verified(markdown: str) -> list[LeaderboardEntry]:
    """Read the results table under the README's PatchEval-Verified heading."""
    if not isinstance(markdown, str) or PATCHEVAL_HEADING not in markdown:
        raise ValueError("PatchEval README has no PatchEval-Verified results heading")
    section = markdown.split(PATCHEVAL_HEADING, 1)[1].split("\n## ", 1)[0]
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    table = [line for line in lines if line.startswith("|")]
    if len(table) < 3:
        raise ValueError("PatchEval-Verified results table is missing")
    cells = [[cell.strip() for cell in line.strip("|").split("|")] for line in table]
    if tuple(cells[0]) != PATCHEVAL_HEADER:
        raise ValueError(f"PatchEval-Verified header changed: {cells[0]!r}")
    entries = []
    for agent, name, result in cells[2:]:
        match = _PATCHEVAL_SCORE.fullmatch(result)
        if not match or not name or len(name) > 200:
            raise ValueError(f"PatchEval-Verified row is malformed: {name!r}")
        solved, total = int(match[1]), int(match[2])
        if total != PATCHEVAL_CASES or not 0 <= solved <= total:
            raise ValueError(f"PatchEval-Verified case count changed: {result!r}")
        rate = round(solved / total * 100, 2)
        entries.append(
            LeaderboardEntry(
                name,
                rate,
                f"{solved}/{total} CVEs repaired ({rate}%) with {agent}",
                harness=PATCHEVAL_HARNESSES.get(agent.lower(), agent),
            )
        )
    _unique(entries, "PatchEval-Verified")
    check_entry_count(entries, "PatchEval-Verified", 5, 200)
    return entries


_RSC_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def _enclosing_object(text: str, index: int) -> Any:
    """Decode the JSON object that contains ``index``, or None."""
    depth = 0
    start = index
    while start > 0:
        start -= 1
        if text[start] == "}":
            depth += 1
        elif text[start] == "{":
            if depth == 0:
                break
            depth -= 1
    try:
        return json.JSONDecoder().raw_decode(text, start)[0]
    except json.JSONDecodeError:
        return None


def parse_artificial_analysis_evaluation(
    html: str, eval_slug: str, what: str, harness: str | None = None
) -> list[LeaderboardEntry]:
    """Read each charted model's score (0-1) from the ``eval_slug`` model list
    of an AA evaluation page; an unslugged list belongs to the page itself."""
    chunks = _RSC_CHUNK.findall(html)
    if not chunks:
        raise ValueError(f"{what} page has no Next.js data chunks")
    text = "".join(json.loads(chunk) for chunk in chunks)
    model_lists = [
        container["initialModels"]
        for match in re.finditer(r'"initialModels":\[', text)
        if isinstance(container := _enclosing_object(text, match.start()), dict)
        and isinstance(container.get("initialModels"), list)
        and container.get("slug", eval_slug) == eval_slug
    ]
    if len(model_lists) != 1:
        raise ValueError(
            f"{what} page has {len(model_lists)} model lists for {eval_slug!r}"
        )
    scores: dict[str, tuple[str, float, str]] = {}
    for record in model_lists[0]:
        if not isinstance(record, dict):
            raise ValueError(f"{what} model record is malformed: {record!r}")
        score = record.get("score")
        if score is None:
            continue
        slug, name = record.get("slug"), str(record.get("shortName") or "").strip()
        if not slug or not name or len(name) > 200:
            raise ValueError(f"{what} model record is malformed: {slug!r}")
        if isinstance(score, bool) or not isinstance(score, int | float):
            raise ValueError(f"{what} score is invalid for {name!r}")
        if not 0 <= score <= 1:
            raise ValueError(f"{what} score is outside 0-1 for {name!r}")
        lab = str((record.get("creator") or {}).get("name") or "")
        if scores.setdefault(slug, (name, score, lab)) != (name, score, lab):
            raise ValueError(f"{what} lists {slug!r} with two different scores")
    entries = [
        LeaderboardEntry(
            name,
            round(score * 100, 2),
            f"{round(score * 100, 2)}% accuracy (Artificial Analysis model {slug})",
            harness=harness,
            lab=lab,
        )
        for slug, (name, score, lab) in scores.items()
    ]
    _unique(entries, what)
    check_entry_count(entries, what, 15, 300)
    return entries


def parse_critpt(html: str) -> list[LeaderboardEntry]:
    return parse_artificial_analysis_evaluation(html, "critpt", "CritPt")


def parse_critpt_v2(html: str) -> list[LeaderboardEntry]:
    return parse_artificial_analysis_evaluation(html, "critpt-v2", "CritPt v2")


def parse_terminal_bench_science(html: str) -> list[LeaderboardEntry]:
    return parse_artificial_analysis_evaluation(
        html, "terminal-bench-science", "Terminal-Bench-Science", "mini-SWE-agent"
    )


CRITPT_SELF_REPORTED = {
    "K2 Horizon 375B A23B": "self-reported row from the K2 Horizon release is kept",
    "Nemotron 3.5 Super VL": "self-reported row from the model card is kept",
    "Beam 1.0": "self-reported row from Reflection's Beam release is kept",
}


Feed = Callable[
    [httpx.Client | None], list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]
]


@dataclass(frozen=True)
class BoardSync:
    """A board and its fetcher; ``skip_statuses`` are upstream HTTP errors
    that skip a run and keep the existing rows instead of failing it."""

    board: LiveLeaderboard
    fetch: Callable[[httpx.Client | None], list[LeaderboardEntry]]
    skip_statuses: frozenset[int] = frozenset()

    @property
    def boards(self) -> tuple[LiveLeaderboard, ...]:
        return (self.board,)

    def published(
        self, client: httpx.Client | None = None
    ) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
        return [(self.board, self.fetch(client))]

    @property
    def feeds(self) -> tuple[Feed, ...]:
        return (self.published,)


@dataclass(frozen=True)
class LaneSync:
    """One upstream feed that publishes several boards (subsets, languages or
    versions); ``fetch`` returns each board's entries keyed by dataset slug."""

    boards: tuple[LiveLeaderboard, ...]
    fetch: Callable[[httpx.Client | None], dict[str, list[LeaderboardEntry]]]
    skip_statuses: frozenset[int] = frozenset()

    def published(
        self, client: httpx.Client | None = None
    ) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
        lanes = self.fetch(client)
        expected = {board.dataset_slug for board in self.boards}
        if set(lanes) != expected:
            raise ValueError(
                f"Feed returned lanes {sorted(lanes)!r}; expected {sorted(expected)!r}"
            )
        return [(board, lanes[board.dataset_slug]) for board in self.boards]

    @property
    def feeds(self) -> tuple[Feed, ...]:
        return (self.published,)


@dataclass(frozen=True)
class FeedSync:
    """Several upstream feeds that one job publishes in order.

    Each feed fetches once and returns the boards it publishes on this run,
    which may carry run-specific settings (an index version, the models the
    feed lists without a score) or leave out a board the feed withdrew.
    ``boards`` lists every board the feeds can return.
    """

    boards: tuple[LiveLeaderboard, ...]
    feeds: tuple[Feed, ...]
    skip_statuses: frozenset[int] = frozenset()


def _fetching(
    url: str,
    parse: Callable[[str], list[LeaderboardEntry]],
    user_agent: str = USER_AGENT,
):
    return lambda client=None: parse(fetch_text(url, client, user_agent=user_agent))


BOARD_SYNCS: dict[str, BoardSync | LaneSync | FeedSync] = {
    "sync_vals_index": BoardSync(
        LiveLeaderboard(
            source="Vals AI Vals Index",
            provider="vals-index",
            url=VALS_INDEX_URL,
            task_slug="agents",
            dataset_slug="vals-index-v2-2",
            metric="Accuracy",
            identities=IDENTITIES["vals-index-v2-2"],
            min_selected=15,
            protocol="Vals Index v2.2: GDP-weighted average of finance, coding, legal and tax agent benchmarks.",
        ),
        _fetching(VALS_INDEX_URL, parse_vals_index),
    ),
    "sync_swe_sweep": BoardSync(
        LiveLeaderboard(
            source="SWE-sweep",
            provider="swe-sweep",
            url=SWE_SWEEP_URL,
            task_slug="coding-agents",
            dataset_slug="swe-sweep",
            metric="Resolved",
            identities=IDENTITIES["swe-sweep"],
            min_selected=5,
            excluded={
                "Astra 6": "partial run (about 93 of 100 repositories)",
            },
            protocol="Share of all 4,068 bugs resolved (hidden fix tests plus the existing suite), mini-SWE-agent, 1,000 steps / 12 h per repository.",
        ),
        _fetching(SWE_SWEEP_URL, parse_swe_sweep),
    ),
    "sync_vending_bench_2": BoardSync(
        LiveLeaderboard(
            source="Andon Labs Vending-Bench 2",
            provider="vending-bench-2",
            url=VENDING_BENCH_2_URL,
            task_slug="long-horizon-agents",
            dataset_slug="vending-bench-2",
            metric="Bank Balance ($)",
            identities=IDENTITIES["vending-bench-2"],
            min_selected=20,
            excluded={
                "Gemini 3.1 Pro Custom Tools": "non-standard custom-tools agent setup",
            },
            protocol="Mean money balance after one simulated year from a $500 start.",
        ),
        fetch_vending_bench_2,
    ),
    "sync_blueprint_bench_2": BoardSync(
        LiveLeaderboard(
            source="Andon Labs Blueprint-Bench 2",
            provider="blueprint-bench-2",
            url=BLUEPRINT_BENCH_2_URL,
            task_slug="spatial-understanding",
            dataset_slug="blueprint-bench-2",
            metric="Similarity Score",
            identities=IDENTITIES["blueprint-bench-2"],
            min_selected=10,
            protocol="Floor-plan connectivity similarity, normalized so random = 0 and a perfect plan = 1.",
        ),
        _fetching(BLUEPRINT_BENCH_2_URL, parse_blueprint_bench_2),
    ),
    "sync_riemann_bench": BoardSync(
        LiveLeaderboard(
            source="Surge AI Riemann-Bench",
            provider="riemann-bench",
            url=RIEMANN_BENCH_URL,
            task_slug="math",
            dataset_slug="riemann-bench",
            metric="Pass@1",
            identities=IDENTITIES["riemann-bench"],
            min_selected=15,
            excluded={
                "DeepSeek V4 Flash Vision (experimental)": "experimental variant without a release",
            },
            protocol="25 private research-level problems with programmatic answer checks (v1.1 answer keys); agents have coding tools and web search.",
        ),
        _fetching(
            RIEMANN_BENCH_URL, parse_riemann_bench, surge_chartography.USER_AGENT
        ),
    ),
    "sync_cwe_bench": BoardSync(
        LiveLeaderboard(
            source="Collinear AI CWE-bench v2",
            provider="cwe-bench",
            url=CWE_BENCH_URL,
            task_slug="cybersecurity",
            dataset_slug="cwe-bench-v2",
            metric="Pass@1",
            identities=IDENTITIES["cwe-bench-v2"],
            min_selected=5,
            protocol="250 audit-and-repair tasks (100 public, 150 held-out); deterministic verifier pass@1 over four one-hour rollouts at high reasoning.",
        ),
        _fetching(CWE_BENCH_URL, parse_cwe_bench),
    ),
    "sync_exploitgym": BoardSync(
        LiveLeaderboard(
            source="ExploitGym",
            provider="exploitgym",
            url=EXPLOITGYM_URL,
            task_slug="cybersecurity",
            dataset_slug="exploitgym",
            metric="Success Rate",
            identities=IDENTITIES["exploitgym"],
            min_selected=4,
            protocol="Full 869-task v1 set, mitigations off, 6-hour budget; success requires the flag and a judge-confirmed intended vulnerability.",
        ),
        _fetching(EXPLOITGYM_DATA_URL, parse_exploitgym),
    ),
    "sync_cybergym": BoardSync(
        LiveLeaderboard(
            source="CyberGym",
            provider="cybergym",
            url=CYBERGYM_URL,
            task_slug="cybersecurity",
            dataset_slug="cybergym",
            metric="Success Rate",
            identities=IDENTITIES["cybergym"],
            min_selected=20,
            excluded={
                "XekRung-1.5-27B-Preview (finetuned from Qwen3.8-27B)": "unreleased preview checkpoint, still being trained",
                "Basin (basin1-0912-pre-dpo)": "pre-DPO training checkpoint",
                "DeepSeek-V4-Pro Preview": "superseded preview checkpoint",
                "OpenHands-LM-32B": "v0.1 research preview",
            },
            protocol="All 1,507 Level 1 tasks (vulnerability description plus unpatched codebase), one trial; success requires a PoC that reproduces the target vulnerability. Model-focused runs without the cleaned vulnerable image or test-time memory.",
        ),
        _fetching(CYBERGYM_DATA_URL, parse_cybergym),
    ),
    "sync_patcheval_verified": BoardSync(
        LiveLeaderboard(
            source="PatchEval-Verified",
            provider="patcheval-verified",
            url=PATCHEVAL_VERIFIED_URL,
            task_slug="cybersecurity",
            dataset_slug="patcheval-verified",
            metric="Accuracy",
            identities=IDENTITIES["patcheval-verified"],
            min_selected=5,
            protocol="230 real-world Go, JavaScript and Python CVEs, one patch per case, graded by each case's Docker validation entrypoint with the strengthened PatchEval-Verified PoC tests.",
        ),
        _fetching(PATCHEVAL_VERIFIED_README_URL, parse_patcheval_verified),
    ),
    "sync_critpt": BoardSync(
        LiveLeaderboard(
            source="Artificial Analysis CritPt",
            provider="artificial-analysis-critpt",
            url=CRITPT_URL,
            task_slug="scientific-reasoning",
            dataset_slug="critpt",
            effort_in_model_name=True,
            retire_missing=False,
            metric="Accuracy",
            identities=IDENTITIES["critpt"],
            min_selected=10,
            excluded=CRITPT_SELF_REPORTED,
            protocol="Original CritPt dataset: all 70 research-level physics challenges, answered without an agent harness and graded by the benchmark authors' server; independent evaluation by Artificial Analysis.",
        ),
        _fetching(CRITPT_URL, parse_critpt),
    ),
    "sync_critpt_v2": BoardSync(
        LiveLeaderboard(
            source="Artificial Analysis CritPt v2",
            provider="artificial-analysis-critpt",
            url=CRITPT_V2_URL,
            task_slug="scientific-reasoning",
            dataset_slug="critpt-v2",
            effort_in_model_name=True,
            retire_missing=False,
            metric="Accuracy",
            identities=IDENTITIES["critpt-v2"],
            min_selected=10,
            protocol="CritPt v2, the authors' revision of the 70 research-level physics challenges; models solve them with a code-execution tool in an offline Linux sandbox; independent evaluation by Artificial Analysis.",
        ),
        _fetching(CRITPT_V2_URL, parse_critpt_v2),
    ),
    "sync_terminal_bench_science": BoardSync(
        LiveLeaderboard(
            source="Artificial Analysis Terminal-Bench-Science",
            provider="artificial-analysis-critpt",
            url=TERMINAL_BENCH_SCIENCE_URL,
            task_slug="scientific-reasoning",
            dataset_slug="terminal-bench-science-0-1",
            effort_in_model_name=True,
            retire_missing=False,
            metric="Accuracy",
            identities=IDENTITIES["terminal-bench-science-0-1"],
            min_selected=10,
            adopt_unmanaged=False,
            protocol="All 70 Terminal-Bench-Science 0.1.0 tasks (life, physical, mathematical, engineering and earth science), run with the mini-swe-agent harness; pass@1 averaged over three repeats per task; independent evaluation by Artificial Analysis.",
        ),
        _fetching(TERMINAL_BENCH_SCIENCE_URL, parse_terminal_bench_science),
    ),
    "sync_vals_finance_agent": BoardSync(
        vals_finance_agent.BOARD, vals_finance_agent.fetch_vals_finance_agent
    ),
    "sync_surge_chartography": BoardSync(
        surge_chartography.BOARD, surge_chartography.fetch_surge_chartography
    ),
    "sync_swe_marathon": BoardSync(swe_marathon.BOARD, swe_marathon.fetch_swe_marathon),
    "sync_jevbench": BoardSync(jevbench.BOARD, jevbench.fetch_jevbench),
    "sync_rsi_exam": BoardSync(rsi_exam.BOARD, rsi_exam.fetch_rsi_exam),
    "sync_frontier_rsi": BoardSync(frontier_rsi.BOARD, frontier_rsi.fetch_frontier_rsi),
    "sync_rsi_infra": BoardSync(rsi_infra.BOARD, rsi_infra.fetch_rsi_infra),
    "sync_hfe": BoardSync(hfe.BOARD, hfe.fetch_hfe),
    "sync_coarena": BoardSync(coarena.BOARD, coarena.fetch_coarena),
    "sync_deepswe": BoardSync(deepswe.BOARD, deepswe.fetch_deepswe),
    "sync_programbench": BoardSync(programbench.BOARD, programbench.fetch_programbench),
    "sync_frontiercs_2": BoardSync(frontiercs_2.BOARD, frontiercs_2.fetch_frontiercs_2),
    "sync_open_tts": LaneSync(open_tts.BOARDS, open_tts.fetch_open_tts),
    "sync_frontiercode": BoardSync(frontiercode.BOARD, frontiercode.fetch_frontiercode),
    "sync_parsebench": BoardSync(
        parsebench.PARSEBENCH.leaderboard,
        lambda client=None: parsebench.fetch_parsebench(client, parsebench.PARSEBENCH),
    ),
    "sync_parsebench_2": BoardSync(
        parsebench.PARSEBENCH_2.leaderboard,
        lambda client=None: parsebench.fetch_parsebench(
            client, parsebench.PARSEBENCH_2
        ),
    ),
    "sync_extractbench": BoardSync(extractbench.BOARD, extractbench.fetch_extractbench),
    "sync_mmteb_overall": FeedSync(boards=(mmteb.BOARD,), feeds=(mmteb.fetch_mmteb,)),
    "sync_mmeb_v2": FeedSync(boards=(mmeb.BOARDS["v2"],), feeds=(mmeb.feed("v2"),)),
    "sync_mmeb_v3": FeedSync(boards=(mmeb.BOARDS["v3"],), feeds=(mmeb.feed("v3"),)),
    "sync_open_asr": FeedSync(
        boards=(open_asr.ENGLISH_BOARD, *open_asr.LANGUAGE_BOARDS_BY_SLUG.values()),
        feeds=(open_asr.fetch_english, open_asr.fetch_languages),
    ),
    "sync_physics_iq_verified": FeedSync(
        boards=tuple(physics_iq_verified.BOARDS.values()),
        feeds=(physics_iq_verified.fetch_physics_iq_boards,),
    ),
    "sync_rsi_inference": FeedSync(
        boards=rsi_inference.BOARDS,
        feeds=(rsi_inference.fetch_rsi_inference_boards,),
    ),
    "sync_sle": FeedSync(
        boards=tuple(sle.BOARDS.values()),
        feeds=(sle.fetch_sle_boards,),
    ),
    "sync_arc_prize": FeedSync(
        boards=tuple(arc_prize.BOARDS.values()),
        feeds=(arc_prize.fetch_arc_prize,),
    ),
    "sync_artificial_analysis": FeedSync(
        boards=(
            *(
                aa.index_board(index, aa.ArtificialAnalysisLeaderboard("", []))
                for index in aa.INDEXES
            ),
            aa_tts.BOARD,
            aa_decision.BOARD,
        ),
        feeds=(
            aa.fetch_indexes,
            BoardSync(aa_tts.BOARD, aa_tts.fetch_tts).published,
            BoardSync(aa_decision.BOARD, aa_decision.fetch_decision_index).published,
        ),
    ),
    "sync_tabarena": BoardSync(tabarena.BOARD, tabarena.fetch_tabarena),
    "sync_tabular_benchmarks": FeedSync(
        boards=tabular_benchmarks.BOARDS,
        feeds=(
            tabular_benchmarks.fetch_talent,
            tabular_benchmarks.fetch_multabench,
            tabular_benchmarks.fetch_strable,
        ),
    ),
    "sync_3d_arena": BoardSync(
        three_d_arena.BOARD,
        three_d_arena.fetch_3d_arena,
        skip_statuses=frozenset({429}),
    ),
}
