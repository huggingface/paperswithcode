"""The admin dashboard alerts when the Grok-maintained X trending sheet goes stale."""

import importlib.util
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services.cron import sheet_feeds

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2027, 1, 1, 15, 20, tzinfo=UTC)


def _sheet_health():
    spec = importlib.util.spec_from_file_location(
        "sheet_health", ROOT / "deploy/sheet-routines/x-trending/sheet_health.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def record_path(tmp_path, monkeypatch):
    settings = SimpleNamespace(environment="production", cron_log_dir=str(tmp_path))
    monkeypatch.setattr(sheet_feeds, "get_settings", lambda: settings)
    return tmp_path / sheet_feeds.X_TRENDING_SHEET_RECORD


def _write(path, *, changed_hours, checked_hours=0):
    path.write_text(
        json.dumps(
            {
                "changed_at": (NOW - timedelta(hours=changed_hours)).isoformat(),
                "checked_at": (NOW - timedelta(hours=checked_hours)).isoformat(),
                "latest_day": "2026-12-31",
            }
        )
    )


def test_normal_overnight_pause_is_quiet(record_path):
    _write(record_path, changed_hours=10)
    assert sheet_feeds.x_trending_sheet_issues(NOW) == []


def test_stalled_sheet_names_its_age_and_newest_day(record_path):
    _write(record_path, changed_hours=27)
    (issue,) = sheet_feeds.x_trending_sheet_issues(NOW)
    assert "no changes for 27h" in issue
    assert "2026-12-31" in issue


def test_import_that_stopped_reading_is_reported_as_such(record_path):
    _write(record_path, changed_hours=27, checked_hours=5)
    (issue,) = sheet_feeds.x_trending_sheet_issues(NOW)
    assert "last read it 5h ago" in issue


@pytest.mark.parametrize("content", [None, "{", "{}"])
def test_missing_or_unreadable_record_is_reported(record_path, content):
    if content is not None:
        record_path.write_text(content)
    (issue,) = sheet_feeds.x_trending_sheet_issues(NOW)
    assert "no readable freshness record" in issue


def test_staging_has_no_import_to_watch(monkeypatch, tmp_path):
    settings = SimpleNamespace(environment="staging", cron_log_dir=str(tmp_path))
    monkeypatch.setattr(sheet_feeds, "get_settings", lambda: settings)
    assert sheet_feeds.x_trending_sheet_issues(NOW) == []


def test_record_keeps_changed_at_until_the_contents_change(tmp_path):
    record_sheet = _sheet_health().record_sheet
    path = tmp_path / "health.json"
    days = {date(2026, 12, 31): [{"rank": 1, "like_count": 50}]}

    first = record_sheet(days, [], path, NOW)
    second = record_sheet(days, [], path, NOW + timedelta(hours=1))
    assert second["changed_at"] == first["changed_at"]
    assert second["checked_at"] > first["checked_at"]

    days[date(2026, 12, 31)][0]["like_count"] = 60
    third = record_sheet(days, [], path, NOW + timedelta(hours=2))
    assert third["changed_at"] == third["checked_at"]
    assert json.loads(path.read_text()) == third
    assert path.stat().st_mode & 0o777 == 0o644
