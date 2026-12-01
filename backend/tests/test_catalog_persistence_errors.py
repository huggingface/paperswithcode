from unittest.mock import Mock

import pytest
from sqlalchemy.exc import OperationalError

from backend.services.catalog_errors import CatalogPersistenceError
from backend.services.dataset_service import DatasetService
from backend.services.evaluation_service import EvaluationService
from backend.services.leaderboard_metric_service import LeaderboardMetricService
from backend.services.paper_citation_refresh_service import (
    PaperCitationRefreshService,
)
from backend.services.paper_service import PaperService
from backend.utils.exceptions import DatabaseError


def _failing_db(error: Exception) -> Mock:
    db = Mock()
    db.query.side_effect = error
    return db


def _operational_error() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("connection lost"))


@pytest.mark.parametrize(
    "call",
    [
        lambda db: LeaderboardMetricService(db).get_allowed_metrics_for_leaderboard(
            1, 2
        ),
        lambda db: LeaderboardMetricService(db).get_leaderboard_metrics(1, 2),
        lambda db: DatasetService(db).resolve_dataset_id_by_slug("imagenet"),
        lambda db: DatasetService(db).get_dataset_tasks(1),
    ],
)
def test_catalog_reads_wrap_sqlalchemy_failures(call):
    with pytest.raises(CatalogPersistenceError):
        call(_failing_db(_operational_error()))


@pytest.mark.parametrize(
    "call",
    [
        lambda db: LeaderboardMetricService(db).get_allowed_metrics_for_leaderboard(
            1, 2
        ),
        lambda db: LeaderboardMetricService(db).get_leaderboard_metrics(1, 2),
        lambda db: DatasetService(db).resolve_dataset_id_by_slug("imagenet"),
        lambda db: DatasetService(db).get_dataset_tasks(1),
        lambda db: EvaluationService(db).delete_evaluation(1),
    ],
)
def test_catalog_programming_errors_propagate(call):
    with pytest.raises(TypeError):
        call(_failing_db(TypeError("bug")))


def test_evaluation_delete_wraps_sqlalchemy_failures():
    db = _failing_db(_operational_error())

    with pytest.raises(DatabaseError):
        EvaluationService(db).delete_evaluation(1)
    db.rollback.assert_called_once()


def test_paper_lookup_wraps_sqlalchemy_failures():
    with pytest.raises(DatabaseError):
        PaperService(_failing_db(_operational_error())).get_paper_by_id(1)


def test_paper_lookup_hydration_bugs_propagate():
    db = Mock()
    service = PaperService(db)
    service.presenter = Mock()
    service.presenter.hydrate_details.side_effect = TypeError("bug")

    with pytest.raises(TypeError):
        service.get_paper_by_id(1)


def test_citation_batch_rejects_malformed_updates():
    with pytest.raises(KeyError):
        PaperCitationRefreshService(Mock()).update_batch([{"citation_count": 1}])
