"""Typed responses for the public benchmark discovery endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field

from backend.models.tasks import Task


class DatasetTasks(BaseModel):
    count: int = Field(..., description="Number of tasks")
    results: list[Task] = Field(
        ..., description="Tasks with a leaderboard on this dataset"
    )


class LeaderboardMetric(BaseModel):
    metric_id: str = Field(..., description="Catalog metric ID")
    metric_name: str = Field(..., description="Metric name")
    metric_direction: str | None = Field(
        ..., description="higher_is_better or lower_is_better, when known"
    )
    created_at: datetime | None = Field(
        ..., description="When the metric was added to this leaderboard"
    )


class LeaderboardMetrics(BaseModel):
    task_id: str = Field(..., description="Catalog task ID")
    dataset_id: str = Field(..., description="Catalog dataset ID")
    task_name: str = Field(..., description="Task name")
    dataset_name: str = Field(..., description="Dataset name")
    supports_harness: bool = Field(
        ...,
        description="Whether this leaderboard is marked as supporting an evaluation harness",
    )
    metrics: list[LeaderboardMetric] = Field(
        ..., description="Metrics reported on this leaderboard"
    )
