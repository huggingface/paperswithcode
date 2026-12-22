"""A proposal may replace a stored row by removing it and resubmitting its lane.

Regression: on 2026-12-21 the protocol-match re-run for QVAC TranscribePsy2
(paper 136506) removed the stored 4.48 WER Monsoon row 54170 and resubmitted
TranscribePsy2-0.6B there at 4.34. Evaluations were applied before removals,
so the resubmission updated row 54170 and the removal then deleted it, and the
job failed post-write verification with no row left.
"""

from __future__ import annotations

from types import SimpleNamespace

from backend.models.curation import ApplyMutationRequest
from backend.services.curation.callback_service import (
    CodexCurationCallbackService,
)

PAPER_ID = 136506
IDENTITY = {
    "paper_id": PAPER_ID,
    "task_id": 12,
    "dataset_id": 3613,
    "model_name": "TranscribePsy2-0.6B",
    "harness": None,
    "best_metric": "WER",
}


def _stored():
    return SimpleNamespace(
        id=54170,
        **IDENTITY,
        methodology="Open ASR Leaderboard NeMo runner.",
        metrics={"WER": 4.48},
        uses_additional_data=False,
        is_open=True,
        best_rank=7,
        evaluated_on=None,
        source_url="https://paperswithcode.co/paper/136506",
        external_source_url="https://paperswithcode.co/paper/136506",
        num_parameters=None,
        hf_model_url=None,
    )


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *_args):
        return self

    def with_for_update(self):
        return self

    def all(self):
        return list(self.rows.values())

    def one(self):
        (row,) = self.rows.values()
        return row


class _Catalog:
    def __init__(self, rows):
        self.rows = {row.id: row for row in rows}

    def query(self, _model):
        return _Query(self.rows)


class _EvaluationService:
    def __init__(self, catalog):
        self.catalog = catalog
        self.refreshed = []

    def create_evaluation(self, **values):
        values.pop("commit")
        values.pop("rank_scopes")
        self.catalog.rows[90001] = SimpleNamespace(id=90001, **values)

    def update_evaluation(self, evaluation_id, update, **_options):
        self.catalog.rows[evaluation_id].metrics = update.metrics

    def delete_evaluation(self, evaluation_id, **_options):
        del self.catalog.rows[evaluation_id]

    def find_leaderboard_duplicate(self, **_identity):
        return None

    def refresh_rank_scopes(self, rank_scopes):
        self.refreshed.append(rank_scopes)


def test_removed_row_resubmitted_on_its_lane_is_replaced_not_lost(monkeypatch):
    catalog = _Catalog([_stored()])
    service = CodexCurationCallbackService(
        catalog,
        evaluation_service=_EvaluationService(catalog),
        association_service=SimpleNamespace(),
    )
    monkeypatch.setattr(service, "_removed_leaderboards", lambda _paper_id: {})
    body = ApplyMutationRequest(
        evaluations=[
            {
                **IDENTITY,
                "metrics": {"WER": 4.34},
                "is_open": True,
                "source_url": "https://huggingface.co/blog/qvac/transcribepsy2",
            }
        ],
        evaluation_removals=[
            {
                "evaluation_id": 54170,
                "reason": "Replace with the paper's later, lower result.",
                "before_state": {"id": 54170},
                "evidence": [
                    {"url": "https://huggingface.co/blog/qvac/transcribepsy2"}
                ],
            }
        ],
    )

    created, updated, removed, duplicates, skipped = service._apply_add_evals(
        SimpleNamespace(paper_id=PAPER_ID), body
    )

    assert (created, updated, removed, duplicates, skipped) == (1, 0, 1, [], [])
    (row,) = catalog.rows.values()
    assert (row.id, row.metrics) == (90001, {"WER": 4.34})
