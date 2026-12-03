from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts/check_inventory.py"
SPEC = spec_from_file_location("check_inventory", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
check_inventory = module_from_spec(SPEC)
SPEC.loader.exec_module(check_inventory)


def test_probe_reference_gaps_report_missing_and_duplicate_ids():
    result = check_inventory.probe_reference_gaps(
        ["sync_mmeb_v2", "sync_open_asr"],
        ["sync_open_asr", "sync_open_asr"],
    )

    assert result == {
        "probe_missing": ["sync_mmeb_v2"],
        "probe_extra": [],
        "probe_duplicates": ["sync_open_asr"],
    }


def test_registry_jobs_cover_every_declared_job():
    repo_root = Path(__file__).resolve().parents[4]
    jobs = check_inventory.registry_jobs(repo_root)

    assert len(jobs) == len({job["id"] for job in jobs}) == 83
    by_id = {job["id"]: job for job in jobs}
    assert by_id["extract_urls"] == {
        "id": "extract_urls",
        "scheduler": "manual",
        "systemd_timer": None,
    }
    assert by_id["sync_open_asr"]["systemd_timer"] == "pwc-cron-sync-open-asr.timer"
    assert by_id["review_submissions"]["systemd_timer"] == "submission-review.timer"
