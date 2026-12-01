"""Link reviewed decisions through the admin API, verify them, and record them in the ledger.

Usage:
  uv run --env-file backend/keys.env python handoffs/x-thread-routine/apply.py <run_dir> [--dry-run]

<run_dir>/decisions.json is a list of
  {"tweet_id", "paper_id", "post_url", "decision": "link"|"swap"|"reject"|"already_linked",
   "linked_url" (link/swap), "reason"}
"""

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "https://paperswithcode.co/api/v1"
MAX_X_THREADS = 10
HEADERS = {
    "User-Agent": "curl/8.5.0",
    "X-Admin-Token": os.environ["PWC_ADMIN_API_TOKEN"],
}


def call(path, method="GET", body=None, extra=None):
    request = urllib.request.Request(
        BASE + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={**HEADERS, "Content-Type": "application/json", **(extra or {})},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def tweet_id(url):
    return url.rstrip("/").rsplit("/", 1)[1]


run_dir = Path(sys.argv[1])
dry_run = "--dry-run" in sys.argv
decisions = json.loads((run_dir / "decisions.json").read_text())
ledger_path = HERE / "ledger.json"
ledger = json.loads(ledger_path.read_text())

to_link = {}
for decision in decisions:
    if decision["decision"] in ("link", "swap"):
        to_link.setdefault(decision["paper_id"], []).append(decision["linked_url"])

failed_papers = set()
full_urls = set()
for paper_id, urls in to_link.items():
    try:
        paper = call(f"/papers/{paper_id}?include_resources=true")
        existing = [thread["url"] for thread in paper.get("x_threads") or []]
        known = {tweet_id(url) for url in existing}
        new = [url for url in dict.fromkeys(urls) if tweet_id(url) not in known]
        room = max(MAX_X_THREADS - len(existing), 0)
        full_urls.update(new[room:])
        urls = new[:room]
        merged = existing + urls
        if dry_run or merged == existing:
            print("WOULD" if merged != existing else "SKIP", paper_id, merged)
            continue
        call(
            f"/papers/{paper['id']}/x-threads",
            "PUT",
            {"x_threads": merged},
            {"Idempotency-Key": str(uuid.uuid4())},
        )
        live = {
            tweet_id(t["url"])
            for t in call(f"/papers/{paper_id}?include_resources=true").get("x_threads")
            or []
        }
        missing = [url for url in urls if tweet_id(url) not in live]
        print("OK" if not missing else "MISSING", paper_id, missing or len(live))
        if missing:
            failed_papers.add(paper_id)
    except urllib.error.HTTPError as error:
        print("FAIL", paper_id, error.code, error.read()[:200])
        failed_papers.add(paper_id)

if dry_run:
    sys.exit(0)
today = date.today().isoformat()
for decision in decisions:
    if decision["paper_id"] in failed_papers and decision["decision"] in (
        "link",
        "swap",
    ):
        continue  # retried on the next run
    entry = {**decision, "date": today}
    if decision.get("linked_url") in full_urls:
        entry["note"] = f"not linked: paper already has {MAX_X_THREADS} threads"
    ledger[decision["tweet_id"]] = entry
ledger_path.write_text(json.dumps(ledger, indent=1, ensure_ascii=False))
print(
    f"ledger: {len(ledger)} rows; failed papers: {sorted(failed_papers)}; "
    f"not linked, paper full: {sorted(full_urls)}"
)
sys.exit(1 if failed_papers else 0)
