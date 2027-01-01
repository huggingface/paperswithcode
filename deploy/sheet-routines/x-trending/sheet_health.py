"""Record when the "AI Papers on X" sheet last changed, for the admin CRON dashboard."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

HEALTH_PATH = Path(
    "/var/lib/paperswithcode/production/cron-logs/x-trending-sheet-health.json"
)


def content_fingerprint(days, skipped):
    content = [{day.isoformat(): days[day] for day in days}, skipped]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def record_sheet(days, skipped, path=HEALTH_PATH, now=None):
    """Write the sheet's fingerprint, keeping changed_at while the contents stay the same."""
    now = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    fingerprint = content_fingerprint(days, skipped)
    previous = json.loads(path.read_text()) if path.exists() else {}
    unchanged = previous.get("fingerprint") == fingerprint
    record = {
        "fingerprint": fingerprint,
        "changed_at": previous["changed_at"] if unchanged else now,
        "checked_at": now,
        "latest_day": max(days).isoformat() if days else None,
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record) + "\n")
    temporary.chmod(0o644)
    os.replace(temporary, path)
    return record
