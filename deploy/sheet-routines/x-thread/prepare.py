"""Turn a sheet export into review candidates for rows the ledger has not handled.

Usage: python3 -I prepare.py <run_dir> [saved_export.xlsx|.csv ...]
Reads every tab with paper_id and post_url columns from the .xlsx workbook exports
(a CSV export only holds the first tab), plus any <run_dir>/sheet-*.b64 or saved CSV
exports, and writes at most MAX_CANDIDATES new rows to <run_dir>/candidates.json,
the "Grok hourly" tab first, then dated tabs newest first,
then undated tabs such as "All threads"; the rest wait for the next run.
"""

import base64
import csv
import io
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_CANDIDATES = 150
XLSX = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def get(url, user_agent="curl/8.5.0"):
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except (
        Exception
    ) as error:  # report unreachable posts/papers instead of stopping the run
        return {"_error": str(error)}


def oembed_not_found(tweet_id):
    data = get(f"https://publish.x.com/oembed?url=https://x.com/i/status/{tweet_id}")
    return "404" in data.get("_error", "")


def fxtwitter_post(tweet_id):
    data = get(
        f"https://api.fxtwitter.com/status/{tweet_id}",
        "paperswithcode-x-thread-import/1.0",
    )
    tweet = data.get("tweet")
    if not tweet and "404" in data.get("_error", "") and oembed_not_found(tweet_id):
        tweet = {}
    if tweet is None:
        return None
    author = tweet.get("author") or {}
    quoted = tweet.get("quote") or {}
    return {
        "fetch_failed": False,
        "handle": author.get("screen_name"),
        "name": author.get("name"),
        "text": tweet.get("text") or data.get("_error"),
        "reply_to_handle": tweet.get("replying_to"),
        "reply_to_id": tweet.get("replying_to_status"),
        "quoted_handle": (quoted.get("author") or {}).get("screen_name"),
        "quoted_id": quoted.get("id"),
    }


def post(tweet_id):
    data = get(f"https://cdn.syndication.twimg.com/tweet-result?id={tweet_id}&token=a")
    fetch_failed = "_error" in data and "404" not in data["_error"]
    if fetch_failed:
        fallback = fxtwitter_post(tweet_id)
        if fallback:
            return fallback
    user = data.get("user") or {}
    quoted = data.get("quoted_tweet") or {}
    return {
        "fetch_failed": fetch_failed,
        "handle": user.get("screen_name"),
        "name": user.get("name"),
        "text": data.get("text") or data.get("_error") or data.get("__typename"),
        "reply_to_handle": data.get("in_reply_to_screen_name"),
        "reply_to_id": data.get("in_reply_to_status_id_str"),
        "quoted_handle": (quoted.get("user") or {}).get("screen_name"),
        "quoted_id": quoted.get("id_str"),
    }


def cell_text(node):
    return "".join(t.text or "" for t in node.iter(XLSX + "t"))


def column(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def workbook_tabs(path):
    with zipfile.ZipFile(path) as book:
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = [
                cell_text(si)
                for si in ET.fromstring(book.read("xl/sharedStrings.xml")).iter(
                    XLSX + "si"
                )
            ]
        targets = {
            rel.get("Id"): rel.get("Target")
            for rel in ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        }
        for sheet in ET.fromstring(book.read("xl/workbook.xml")).iter(XLSX + "sheet"):
            target = targets[sheet.get(REL_ID)].lstrip("/")
            rows = []
            for row in ET.fromstring(
                book.read(target if target.startswith("xl/") else "xl/" + target)
            ).iter(XLSX + "row"):
                cells = {}
                for cell in row.iter(XLSX + "c"):
                    value = cell.find(XLSX + "v")
                    if cell.get("t") == "s":
                        cells[column(cell.get("r"))] = shared[int(value.text)]
                    elif cell.get("t") == "inlineStr":
                        cells[column(cell.get("r"))] = cell_text(cell)
                    elif value is not None:
                        cells[column(cell.get("r"))] = value.text or ""
                if cells:
                    rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
            yield sheet.get("name"), rows


FIRST_TABS = ("Grok hourly",)


def tab_date(name):
    match = re.search(r"\d{4}-\d{2}-\d{2}", name)
    return match.group() if match else ""


def tab_group(name):
    if name in FIRST_TABS:
        return 0
    return 1 if tab_date(name) else 2


def xlsx_rows(paths):
    tabs = [tab for path in paths for tab in workbook_tabs(path)]
    for name, rows in sorted(
        sorted(tabs, key=lambda tab: tab_date(tab[0]), reverse=True),
        key=lambda tab: tab_group(tab[0]),
    ):
        if rows and "paper_id" in rows[0] and "post_url" in rows[0]:
            header = rows[0]
            for row in rows[1:]:
                yield {**dict(zip(header, row)), "_tab": name}


def sheet_rows(run_dir, saved_exports):
    yield from xlsx_rows([path for path in saved_exports if path.endswith(".xlsx")])
    saved_exports = [path for path in saved_exports if not path.endswith(".xlsx")]
    texts = [
        base64.b64decode(path.read_text().strip()).decode("utf-8-sig")
        for path in sorted(run_dir.glob("sheet-*.b64"))
    ]
    # Drive sometimes saves a large export to a local file instead of returning base64.
    texts += [Path(path).read_text(encoding="utf-8-sig") for path in saved_exports]
    for n, text in enumerate(texts, 1):
        (run_dir / f"sheet-{n}.csv").write_text(text)
        yield from csv.DictReader(io.StringIO(text, newline=""))


run_dir = Path(sys.argv[1])
saved_exports = sys.argv[2:]
ledger = json.loads((HERE / "ledger.json").read_text())
papers = {}
candidates = []
invalid = []
seen = set()
deferred = 0
for row in sheet_rows(run_dir, saved_exports):
    match = re.search(
        r"(?:x|twitter)\.com/([A-Za-z0-9_]+)/(?:status/)?(\d{10,})",
        row.get("post_url") or "",
    )
    if match and (match.group(2) in ledger or match.group(2) in seen):
        continue
    row["paper_id"] = re.sub(r"\.0+$", "", (row.get("paper_id") or "").strip())
    if not match or not row["paper_id"].isdigit():
        invalid.append(row)
        continue
    tweet_id = match.group(2)
    row["post_url"] = f"https://x.com/{match.group(1)}/status/{tweet_id}"
    seen.add(tweet_id)
    if len(candidates) >= MAX_CANDIDATES:
        deferred += 1
        continue
    paper_id = int(row["paper_id"])
    if paper_id not in papers:
        papers[paper_id] = get(
            f"https://paperswithcode.co/api/v1/papers/{paper_id}?include_resources=true"
        )
    paper = papers[paper_id]
    existing = [thread["url"] for thread in paper.get("x_threads") or []]
    candidate = {
        "tweet_id": tweet_id,
        "paper_id": paper_id,
        "post_url": row["post_url"],
        "sheet_confidence": row.get("confidence"),
        "sheet_reason": row.get("match_reason"),
        "sheet_tab": row.get("_tab"),
        "sheet_source": row.get("source"),
        "paper_title": paper.get("title") or paper.get("_error"),
        "paper_authors": [
            a.get("name") if isinstance(a, dict) else a
            for a in paper.get("authors") or []
        ][:20],
        "existing_threads": existing,
        "already_linked": any(url.rstrip("/").endswith(tweet_id) for url in existing),
        "post": post(tweet_id),
    }
    quoted_id = candidate["post"]["quoted_id"]
    if quoted_id:
        candidate["quoted_post"] = post(quoted_id)
    candidates.append(candidate)

(run_dir / "candidates.json").write_text(
    json.dumps(candidates, indent=1, ensure_ascii=False)
)
(run_dir / "invalid.json").write_text(json.dumps(invalid, indent=1, ensure_ascii=False))
print(
    f"{len(candidates)} new rows -> {run_dir / 'candidates.json'}; "
    f"{len(invalid)} invalid rows -> {run_dir / 'invalid.json'}; {deferred} more wait for the next run"
)
