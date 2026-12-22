"""A proposal may replace a stored row by removing it and resubmitting its lane.

Regression: on 2026-12-21 the protocol-match re-run for QVAC TranscribePsy2
(paper 136506) removed the stored 4.48 WER Monsoon row 54170 and resubmitted
TranscribePsy2-0.6B there at 4.34. The resubmission updated row 54170 and the
removal then deleted it, so the job failed post-write verification with no row
left. Such a removal is now a correction of the row in place.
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


def _matches(row, condition):
    column = getattr(condition.left, "key", None)
    value = getattr(condition.right, "value", None)
    if column is None or value is None:
        return True
    if condition.operator.__name__ == "in_op":
        return getattr(row, column) in value
    return getattr(row, column) == value


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *conditions):
        return _Query(
            {
                key: row
                for key, row in self.rows.items()
                if all(_matches(row, condition) for condition in conditions)
            }
        )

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


def _service(rows):
    catalog = _Catalog(rows)
    service = CodexCurationCallbackService(
        catalog,
        evaluation_service=_EvaluationService(catalog),
        association_service=SimpleNamespace(),
    )
    service._removed_leaderboards = lambda _paper_id: {}
    return catalog, service


def _body(**identity):
    return ApplyMutationRequest(
        evaluations=[
            {
                **IDENTITY,
                **identity,
                "metrics": {"WER": 4.34},
                "is_open": True,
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


def test_removed_row_resubmitted_on_its_lane_is_corrected_in_place():
    catalog, service = _service([_stored()])

    created, updated, removed, duplicates, skipped, replaced = service._apply_add_evals(
        SimpleNamespace(paper_id=PAPER_ID), _body()
    )

    assert (created, updated, removed, duplicates, skipped) == (0, 1, 0, [], [])
    assert replaced == {54170}
    (row,) = catalog.rows.values()
    assert (row.id, row.metrics) == (54170, {"WER": 4.34})
    assert row.methodology == "Open ASR Leaderboard NeMo runner."


def test_removed_row_is_still_deleted_when_another_lane_is_submitted():
    catalog, service = _service([_stored()])

    created, updated, removed, _duplicates, _skipped, replaced = (
        service._apply_add_evals(
            SimpleNamespace(paper_id=PAPER_ID), _body(model_name="TranscribePsy2-1B")
        )
    )

    assert (created, updated, removed, replaced) == (1, 0, 1, set())
    assert list(catalog.rows) == [90001]
