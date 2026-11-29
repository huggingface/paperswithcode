"""The CRON job keeps its reversible merge log in the cron log directory."""

import logging

from backend.scripts import merge_duplicate_authors


def test_merge_log_is_written_to_the_cron_log_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("PWC_CRON_LOG_DIR", str(tmp_path))
    logger = merge_duplicate_authors.logger
    handlers = list(logger.handlers)
    logger.setLevel(logging.INFO)
    try:
        merge_duplicate_authors.add_cron_log_file()
        logger.info('merge {"author_id": 2, "into_author_id": 1}')
    finally:
        for handler in logger.handlers[len(handlers) :]:
            handler.close()
            logger.removeHandler(handler)
    [log] = tmp_path.glob("merge_duplicate_authors_*.log")
    assert '"into_author_id": 1' in log.read_text()


def test_no_log_file_outside_cron(tmp_path, monkeypatch):
    monkeypatch.delenv("PWC_CRON_LOG_DIR", raising=False)
    handlers = list(merge_duplicate_authors.logger.handlers)
    merge_duplicate_authors.add_cron_log_file()
    assert merge_duplicate_authors.logger.handlers == handlers
