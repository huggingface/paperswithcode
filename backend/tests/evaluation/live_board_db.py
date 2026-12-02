"""In-memory catalog for tests of boards on the shared live leaderboard engine."""

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.models.database import (
    Base,
    Dataset,
    Evaluation,
    HfArtifact,
    Metric,
    ModelProviderAlias,
    ModelRelease,
    ModelReleaseArtifact,
    ModelReleaseSignal,
    Paper,
    PaperHfArtifact,
    PaperTask,
    Task,
    TaskDataset,
    TaskDatasetMetric,
)
from backend.services.leaderboard_sync.engine import LiveLeaderboard

TASK_ID = 13
DATASET_ID = 1695


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
@compiles(TSVECTOR, "sqlite")
def _compile_postgres_types_sqlite(_element, _compiler, **_kw):
    return "JSON"


def board_session(
    board: LiveLeaderboard | tuple[LiveLeaderboard, ...],
    paper_keys: dict[int, str],
    *,
    extra_tables: tuple = (),
) -> Session:
    """Create the boards' task, benchmarks and metrics plus one paper per key.

    Lanes of one feed get consecutive dataset ids from ``DATASET_ID``. The
    first board's task gets ``TASK_ID``; a later board on another task gets
    the next free id. A key is an arXiv id or, when it starts with
    ``https://``, the source URL of an external paper. ``extra_tables``
    adds the tables a board's resolver reads beyond the catalog's.
    """
    boards = board if isinstance(board, tuple) else (board,)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Paper.__table__,
            Task.__table__,
            Dataset.__table__,
            Metric.__table__,
            TaskDataset.__table__,
            TaskDatasetMetric.__table__,
            Evaluation.__table__,
            PaperTask.__table__,
            HfArtifact.__table__,
            PaperHfArtifact.__table__,
            ModelRelease.__table__,
            ModelReleaseArtifact.__table__,
            ModelProviderAlias.__table__,
            ModelReleaseSignal.__table__,
            *extra_tables,
        ],
    )
    session = Session(engine)
    task_ids: dict[str, int] = {}
    for lane in boards:
        if lane.task_slug not in task_ids:
            task_ids[lane.task_slug] = TASK_ID + len(task_ids)
            session.add(
                Task(
                    id=task_ids[lane.task_slug],
                    name=lane.task_slug,
                    slug=lane.task_slug,
                )
            )
    metric_ids: dict[str, int] = {}
    for offset, lane in enumerate(boards):
        dataset_id = DATASET_ID + offset
        task_id = task_ids[lane.task_slug]
        session.add(Dataset(id=dataset_id, name=lane.source, slug=lane.dataset_slug))
        session.add(TaskDataset(task_id=task_id, dataset_id=dataset_id))
        for metric in lane.metrics:
            if metric not in metric_ids:
                metric_ids[metric] = len(metric_ids) + 1
                session.add(
                    Metric(
                        id=metric_ids[metric], name=metric, direction="higher_is_better"
                    )
                )
            session.add(
                TaskDatasetMetric(
                    task_id=task_id, dataset_id=dataset_id, metric_id=metric_ids[metric]
                )
            )
    for paper_id, key in paper_keys.items():
        external = key.startswith("https://")
        session.add(
            Paper(
                id=paper_id,
                title=key,
                arxiv_id=None if external else key,
                source="external" if external else "arxiv",
                source_url=key if external else None,
                version="v1",
                is_latest_version=True,
            )
        )
    session.commit()
    return session


def legacy_row(board: LiveLeaderboard, paper_id: int, model_name: str, **fields):
    """A row as the board's bespoke pre-engine sync wrote it."""
    return Evaluation(
        paper_id=paper_id,
        task_id=fields.pop("task_id", TASK_ID),
        dataset_id=fields.pop("dataset_id", DATASET_ID),
        model_name=model_name,
        **{"best_metric": board.metric, "source_url": board.url, **fields},
        external=True,
    )


def rows_by_name(session: Session) -> dict[str, Evaluation]:
    return {row.model_name: row for row in session.query(Evaluation).all()}
