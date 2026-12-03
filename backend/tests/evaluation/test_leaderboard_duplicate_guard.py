"""One leaderboard entry per model, whichever paper the row is filed on."""

import pytest
from sqlalchemy import BigInteger, CheckConstraint, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.models.database import (
    Base,
    Dataset,
    Metric,
    Paper,
    Task,
    TaskDataset,
    TaskDatasetMetric,
)
from backend.models.evaluations import EvaluationUpdateRequest
from backend.services.catalog_errors import (
    CatalogConflictError,
    CatalogValidationError,
)
from backend.services.evaluation_entry_identity import leaderboard_model_key
from backend.services.evaluation_service import EvaluationService


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_element, _compiler, **_kw):
    return "TEXT"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_element, _compiler, **_kw):
    return "TEXT"


@pytest.fixture
def service():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        bind=engine,
        tables=[
            table
            for table in Base.metadata.sorted_tables
            if not any(
                isinstance(constraint, CheckConstraint)
                and "jsonb" in str(constraint.sqltext)
                for constraint in table.constraints
            )
        ],
    )
    db = sessionmaker(autoflush=False, bind=engine)()
    db.add_all(
        [
            Paper(
                id=1,
                title="Model card",
                source="external",
                source_url="https://huggingface.co/infly/Infinity-Parser2-Pro",
            ),
            Paper(id=2, title="Technical report", arxiv_id="2607.07836"),
            Task(id=1, name="OCR", slug="ocr", level=0),
            Dataset(id=1, name="olmOCR-Bench", slug="olmocr-bench"),
            Metric(id=1, name="Accuracy", direction="higher_is_better"),
            Metric(id=2, name="Edit distance", direction="lower_is_better"),
            TaskDataset(task_id=1, dataset_id=1, supports_harness=True),
            TaskDatasetMetric(task_id=1, dataset_id=1, metric_id=1),
            TaskDatasetMetric(task_id=1, dataset_id=1, metric_id=2),
        ]
    )
    db.commit()
    yield EvaluationService(db)
    db.close()


def _create(service, paper_id, model_name, harness=None, score="87.6"):
    return service.create_evaluation(
        paper_id=paper_id,
        task_id=1,
        dataset_id=1,
        model_name=model_name,
        harness=harness,
        metrics={"Accuracy": score},
        best_metric="Accuracy",
    )


def test_model_key_ignores_case_and_separators_but_not_symbols():
    assert leaderboard_model_key("I-DLM-32B", None) == leaderboard_model_key(
        "I-DLM (32B)", ""
    )
    assert leaderboard_model_key("Kimi K3 Max", None) == leaderboard_model_key(
        "Kimi K3 (max)", None
    )
    assert leaderboard_model_key("DAT", None) != leaderboard_model_key("DAT+", None)
    assert leaderboard_model_key("VGAE", None) != leaderboard_model_key("VGAE*", None)


def test_same_model_from_a_twin_paper_is_rejected(service):
    first = _create(service, 1, "Infinity-Parser2-Pro")

    with pytest.raises(CatalogConflictError, match=f"evaluation {first.id}"):
        _create(service, 2, "infinity parser2 pro")


def test_another_harness_or_model_is_a_separate_entry(service):
    _create(service, 1, "GLM-5.1", harness="Terminus-2")
    _create(service, 1, "GLM-5.1", harness="Claude Code")
    _create(service, 2, "GLM-5.1+")


def test_renaming_onto_another_entry_is_rejected(service):
    _create(service, 1, "Chandra")
    other = _create(service, 2, "Chandra 2", score="85.8")

    with pytest.raises(CatalogConflictError):
        service.update_evaluation(
            other.id, EvaluationUpdateRequest(model_name="chandra")
        )
    assert service.update_evaluation(
        other.id, EvaluationUpdateRequest(metrics={"Accuracy": "85.9"})
    )


def test_update_clears_only_explicitly_null_clearable_fields(service):
    evaluation = service.create_evaluation(
        paper_id=2,
        task_id=1,
        dataset_id=1,
        model_name="GLM-5.1",
        harness="Terminus-2",
        metrics={"Accuracy": "56.1"},
        best_metric="Accuracy",
        num_parameters=7,
        hf_model_url="https://huggingface.co/org/model",
    )

    kept = service.update_evaluation(
        int(evaluation.id), EvaluationUpdateRequest(methodology=None)
    )
    assert kept.harness == "Terminus-2"
    assert kept.num_parameters == 7
    assert kept.hf_model_url == "https://huggingface.co/org/model"

    cleared = service.update_evaluation(
        int(evaluation.id),
        EvaluationUpdateRequest(num_parameters=None, hf_model_url=None),
    )
    assert cleared.harness == "Terminus-2"
    assert cleared.num_parameters is None
    assert cleared.hf_model_url is None


def test_create_without_best_metric_uses_the_only_metric(service):
    evaluation = service.create_evaluation(
        paper_id=1,
        task_id=1,
        dataset_id=1,
        model_name="aViT-B",
        metrics={"Accuracy": "46.1"},
    )

    assert evaluation.best_metric == "Accuracy"
    assert evaluation.best_rank == 1


def test_create_with_several_metrics_requires_best_metric(service):
    with pytest.raises(CatalogValidationError, match="best_metric is required"):
        service.create_evaluation(
            paper_id=1,
            task_id=1,
            dataset_id=1,
            model_name="aViT-B",
            metrics={"Accuracy": "46.1", "Edit distance": "0.1"},
        )


def test_create_rejects_best_metric_missing_from_metrics(service):
    with pytest.raises(CatalogValidationError, match="must be one of"):
        service.create_evaluation(
            paper_id=1,
            task_id=1,
            dataset_id=1,
            model_name="aViT-B",
            metrics={"Accuracy": "46.1"},
            best_metric="Edit distance",
        )


def test_update_replacing_the_only_metric_moves_best_metric(service):
    evaluation = _create(service, 1, "Chandra")

    updated = service.update_evaluation(
        int(evaluation.id), EvaluationUpdateRequest(metrics={"Edit distance": "0.1"})
    )

    assert updated.best_metric == "Edit distance"


def test_update_dropping_best_metric_from_several_metrics_is_rejected(service):
    evaluation = _create(service, 1, "Chandra")

    with pytest.raises(CatalogValidationError, match="best_metric is required"):
        service.update_evaluation(
            int(evaluation.id),
            EvaluationUpdateRequest(metrics={"Edit distance": "0.1", "F1": "0.2"}),
        )
