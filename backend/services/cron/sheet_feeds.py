"""Freshness of the Grok-maintained sheet behind the trending (X) import."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from backend.config import get_settings
from backend.services.cron.timestamps import minutes_since

X_TRENDING_SHEET_RECORD = "x-trending-sheet-health.json"
UNCHANGED_ALERT_HOURS = 12
UNCHECKED_ALERT_HOURS = 3


def x_trending_sheet_issues(now: datetime) -> list[str]:
    settings = get_settings()
    if settings.environment != "production":
        return []
    path = Path(settings.cron_log_dir) / X_TRENDING_SHEET_RECORD
    try:
        record = json.loads(path.read_bytes())
    except (OSError, ValueError):
        record = None
    if not isinstance(record, dict):
        record = {}
    checked = minutes_since(record.get("checked_at"), now=now)
    changed = minutes_since(record.get("changed_at"), now=now)
    if checked is None or changed is None:
        return ["AI Papers on X sheet: no readable freshness record from the import"]
    if checked > UNCHECKED_ALERT_HOURS * 60:
        return [
            f"AI Papers on X sheet: the hourly import last read it {checked / 60:.0f}h "
            "ago; check x-trending-sheet-import.service"
        ]
    if changed > UNCHANGED_ALERT_HOURS * 60:
        return [
            f"AI Papers on X sheet: no changes for {changed / 60:.0f}h (newest day "
            f"{record.get('latest_day') or 'none'}); check the Grok Bot that fills it"
        ]
    return []
