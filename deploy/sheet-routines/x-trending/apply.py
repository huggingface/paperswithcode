"""Store the "AI Papers on X" sheet's recent days through the admin API.

Usage:
  uv run --env-file backend/keys.env python handoffs/x-trending-routine/apply.py \
      <workbook.xlsx> <run_dir> [--days 14] [--dry-run | --check]

Reads every tab of the Drive xlsx export, groups rows by "Date shared" (else
the tab's latest date, else the tab name when it is a date), and replaces each day within --days of today via
PUT /api/v1/papers/x-trending/{day}. Re-sending a day is idempotent. When those
days and aliases.json match the last clean run of the same UTC day
(last-applied.sha256), it writes {"unchanged": true} and sends nothing. A run
with an unresolved arXiv row or a failed thread link is not recorded, so the
next hour retries it; other unresolved rows are retried once a day.
--check also records when the sheet's contents last changed (sheet_health.py), which
the admin CRON dashboard reads. Otherwise it only does the unchanged test: it records an unchanged sheet like a
normal run and exits 0, or exits 3 without sending anything when it changed.

Each row's top post is then appended to the paper's X threads (PUT
/api/v1/papers/{id}/x-threads) unless the paper already lists it or is full.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from sheet_health import record_sheet

BASE = "https://paperswithcode.co/api/v1"
NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/package/2006/relationships",
}
ARXIV_ID = re.compile(r"^\d{4}\.\d{4,5}$")
POST_ID = re.compile(r"/status(?:es)?/(\d+)")
MAX_X_THREADS = 10
sys.path.insert(
    0, str(Path(__file__).resolve().parents[2])
)  # repo root, for backend imports
ALIASES_PATH = Path(__file__).resolve().parent / "aliases.json"
APPLIED_PATH = Path(__file__).resolve().parent / "last-applied.sha256"
ALIASES = json.loads(ALIASES_PATH.read_text()) if ALIASES_PATH.exists() else {}


def column_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    index = 0
    for letter in letters:
        index = index * 26 + ord(letter) - 64
    return index - 1


def open_export(path):
    """Accept an .xlsx, or the Drive tool's export saved as text: base64 or JSON with "content"."""
    path = Path(path)
    if zipfile.is_zipfile(path):
        return path
    text = path.read_text().strip()
    if text.startswith("{"):
        text = json.loads(text)["content"]
    return io.BytesIO(base64.b64decode(text))


def read_workbook(path):
    """Yield (tab name, rows as lists of strings) for every sheet."""
    with zipfile.ZipFile(open_export(path)) as book:
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", NS):
                shared.append(
                    "".join(t.text or "" for t in item.iter(f"{{{NS['m']}}}t"))
                )
        rels = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        targets = {
            rel.get("Id"): rel.get("Target")
            for rel in rels.findall("p:Relationship", NS)
        }
        workbook = ET.fromstring(book.read("xl/workbook.xml"))
        for sheet in workbook.find("m:sheets", NS):
            target = targets[sheet.get(f"{{{NS['r']}}}id")].lstrip("/")
            target = target if target.startswith("xl/") else f"xl/{target}"
            data = ET.fromstring(book.read(target))
            rows = []
            for row in data.iter(f"{{{NS['m']}}}row"):
                cells = {}
                for cell in row.findall("m:c", NS):
                    kind = cell.get("t")
                    if kind == "inlineStr":
                        value = "".join(
                            t.text or "" for t in cell.iter(f"{{{NS['m']}}}t")
                        )
                    else:
                        raw = cell.findtext("m:v", default="", namespaces=NS)
                        value = shared[int(raw)] if kind == "s" and raw else raw
                    cells[column_index(cell.get("r"))] = value.strip()
                if cells:
                    rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
            yield sheet.get("name"), rows


def number(value):
    digits = re.sub(r"[^\d.]", "", value or "")
    return int(float(digits)) if digits else None


def parse_day(value):
    value = (value or "").strip()
    if re.fullmatch(r"\d{5}(\.\d+)?", value):  # spreadsheet date serial
        return date(1899, 12, 30) + timedelta(days=int(float(value)))
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def sheet_days(path):
    days = defaultdict(list)
    skipped = []
    for tab, rows in read_workbook(path):
        if not rows or "Rank" not in rows[0]:
            skipped.append({"tab": tab, "reason": "no header row"})
            continue
        header = {name.strip().lower(): i for i, name in enumerate(rows[0])}

        def cell(row, *names):
            for name in names:
                i = header.get(name)
                if i is not None and i < len(row):
                    return row[i]
            return ""

        # Undated rows (the weekly tab's tail) take the tab's latest date.
        dated = [parse_day(cell(row, "date shared")) for row in rows[1:]]
        fallback = max(filter(None, dated), default=None) or parse_day(tab)
        for row in rows[1:]:
            rank = number(cell(row, "rank"))
            day = parse_day(cell(row, "date shared")) or fallback
            arxiv_id = re.sub(r"v\d+$", "", cell(row, "arxiv id"))
            link = cell(row, "arxiv url")
            # aliases.json maps a sheet link to the paper it was indexed as (arXiv id or canonical source_url).
            alias = ALIASES.get(link.strip(), {})
            arxiv_id = alias.get("arxiv_id") or arxiv_id
            link = alias.get("source_url") or link
            if (
                rank is None
                or day is None
                or not (ARXIV_ID.match(arxiv_id) or link.startswith("http"))
            ):
                if any(row):
                    skipped.append(
                        {
                            "tab": tab,
                            "row": row[:4],
                            "reason": "missing rank, date or link",
                        }
                    )
                continue
            handle = cell(row, "top post author").lstrip("@") or None
            days[day].append(
                {
                    "rank": rank,
                    "arxiv_id": arxiv_id if ARXIV_ID.match(arxiv_id) else None,
                    "source_url": None if ARXIV_ID.match(arxiv_id) else link,
                    "title": cell(row, "title") or None,
                    "post_url": cell(row, "top post url") or None,
                    "author_posts": re.findall(
                        r"https?://[^\s,;]+", cell(row, "author/lab post urls")
                    ),
                    "post_author": handle,
                    "like_count": number(cell(row, "likes")),
                    "repost_count": number(cell(row, "reposts")),
                    "view_count": number(cell(row, "views")),
                }
            )
    return days, skipped


def call(path, method="GET", body=None, extra=None):
    request = urllib.request.Request(
        BASE + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "User-Agent": "curl/8.5.0",
            "Content-Type": "application/json",
            "X-Admin-Token": os.environ["PWC_ADMIN_API_TOKEN"],
            **(extra or {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return {
            "error": f"HTTP {error.code}: {error.read()[:500].decode(errors='replace')}"
        }


def put_day(day, papers):
    rows = [{k: v for k, v in paper.items() if k != "author_posts"} for paper in papers]
    return call(f"/papers/x-trending/{day.isoformat()}", "PUT", {"papers": rows})


def paper_id_for(row):
    """The catalog paper the row resolves to, matched like XTrendingService does."""
    from sqlalchemy import text

    from backend.database.connection import db_manager

    if row["arxiv_id"]:
        query = "SELECT id FROM papers WHERE arxiv_id = :key AND is_latest_version"
        key = row["arxiv_id"]
    else:
        query = "SELECT id FROM papers WHERE source = 'external' AND source_url = :key AND is_latest_version"
        key = row["source_url"]
    with db_manager.session_local() as db:
        return db.execute(text(query), {"key": key}).scalar()


def linked_thread_urls(paper_id):
    """The paper's X thread URLs in display order, read from the database to spare the rate-limited API."""
    from sqlalchemy import text

    from backend.database.connection import db_manager

    query = (
        "SELECT url FROM paper_x_threads WHERE paper_id = :paper_id ORDER BY position"
    )
    with db_manager.session_local() as db:
        return list(db.execute(text(query), {"paper_id": paper_id}).scalars())


def link_posts(row, dry_run):
    """Append the row's author/lab posts, then its top post, to its paper's X threads.

    Returns {post_url: outcome}.
    """
    posts = {}
    for url in row["author_posts"] + [row["post_url"] or ""]:
        match = POST_ID.search(url)
        if match:
            posts.setdefault(match.group(1), url)
    if not posts:
        return {}
    paper_id = paper_id_for(row)
    if paper_id is None:
        return dict.fromkeys(posts.values(), "paper not in catalog yet")
    existing = linked_thread_urls(paper_id)
    linked_ids = {m.group(1) for m in map(POST_ID.search, existing) if m}
    outcomes, new = {}, []
    for post_id, url in posts.items():
        if post_id in linked_ids:
            outcomes[url] = "already linked"
        elif len(existing) + len(new) >= MAX_X_THREADS:
            outcomes[url] = "paper already has 10 threads"
        else:
            new.append(url)
    if new and not dry_run:
        updated = call(
            f"/papers/{paper_id}/x-threads",
            "PUT",
            {"x_threads": existing + new},
            {"Idempotency-Key": str(uuid.uuid4())},
        )
        if "error" in updated:
            return {**outcomes, **dict.fromkeys(new, updated["error"])}
    return {**outcomes, **dict.fromkeys(new, "would link" if dry_run else "linked")}


parser = argparse.ArgumentParser()
parser.add_argument("workbook", type=Path)
parser.add_argument("run_dir", type=Path)
parser.add_argument("--days", type=int, default=14)
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--dry-run", action="store_true")
mode.add_argument("--check", action="store_true")
args = parser.parse_args()

days, skipped = sheet_days(args.workbook)
if args.check:
    record_sheet(days, skipped)
since = date.today() - timedelta(days=args.days)
window = {day.isoformat(): days[day] for day in sorted(days) if day >= since}
fingerprint = hashlib.sha256(
    json.dumps(
        [date.today().isoformat(), window, sorted(ALIASES.items())], sort_keys=True
    ).encode()
).hexdigest()
args.run_dir.mkdir(parents=True, exist_ok=True)
if APPLIED_PATH.exists() and APPLIED_PATH.read_text().strip() == fingerprint:
    summary = {"dry_run": args.dry_run, "unchanged": True, "skipped": skipped}
    (args.run_dir / ("dry-run.json" if args.dry_run else "result.json")).write_text(
        json.dumps(summary, indent=2)
    )
    print(json.dumps(summary, indent=2))
    raise SystemExit(0)
if args.check:
    print(json.dumps({"unchanged": False, "skipped": skipped}, indent=2))
    raise SystemExit(3)
results = {}
for day in sorted(day for day in days if day >= since):
    papers = days[day]
    results[day.isoformat()] = (
        {"rows": len(papers)} if args.dry_run else put_day(day, papers)
    )
threads = {}
for day in sorted(day for day in days if day >= since):
    for row in days[day]:
        for url, outcome in link_posts(row, args.dry_run).items():
            threads.setdefault(
                url,
                {
                    "arxiv_id": row["arxiv_id"],
                    "source_url": row["source_url"],
                    "outcome": outcome,
                },
            )
summary = {
    "dry_run": args.dry_run,
    "days": results,
    "threads": threads,
    "skipped": skipped,
}
(args.run_dir / ("dry-run.json" if args.dry_run else "result.json")).write_text(
    json.dumps(summary, indent=2)
)
print(json.dumps(summary, indent=2))
if any("error" in result for result in results.values()):
    raise SystemExit(1)
retry = any(
    entry["arxiv_id"]
    for result in results.values()
    for entry in result.get("unresolved", [])
) or any(thread["outcome"].startswith("HTTP ") for thread in threads.values())
if not args.dry_run and not retry:
    APPLIED_PATH.write_text(fingerprint + "\n")
