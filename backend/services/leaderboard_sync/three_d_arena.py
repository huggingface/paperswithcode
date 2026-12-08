"""Live board for the living 3D Arena image-to-3D leaderboard.

The 3D Arena Space publishes an Elo per model from pairwise render votes. An
exact reviewed manifest maps upstream model names to introducing papers; the
shared ``LiveLeaderboardSyncService`` publishes the rows.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

ARENA_ENDPOINT = "https://3d-arena-3d-arena.hf.space/api/leaderboard?vote_type=render"
ARENA_SOURCE_URL = "https://huggingface.co/spaces/3d-arena/3d-arena"
DATASET_SLUG = "3d-arena-iso3d-living"
TASK_SLUG = "3d-generation"
METRIC_NAME = "Elo (live, external)"
MIN_EXPECTED_ENTRIES = 15
MAX_EXPECTED_ENTRIES = 100
MIN_SELECTED_ENTRIES = 10
RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
MAX_FETCH_ATTEMPTS = 4
RETRY_BACKOFF_SECONDS = (2.0, 4.0, 8.0)
MAX_RETRY_AFTER_SECONDS = 30.0


MODEL_IDENTITIES: dict[str, ModelIdentity] = {
    "TRELLIS-3DGS": ModelIdentity("TRELLIS-3DGS", arxiv_id="2412.01506", is_open=True),
    "TRELLIS": ModelIdentity("TRELLIS", arxiv_id="2412.01506", is_open=True),
    "Hunyuan3D-2": ModelIdentity("Hunyuan3D-2", arxiv_id="2501.12202", is_open=True),
    "Hunyuan3D-2.1": ModelIdentity(
        "Hunyuan3D-2.1", arxiv_id="2506.15442", is_open=True
    ),
    "InstantMesh": ModelIdentity("InstantMesh", arxiv_id="2404.07191", is_open=True),
    "Pixal3D": ModelIdentity("Pixal3D", arxiv_id="2605.10922", is_open=True),
    "SAM-3D-Objects-3DGS": ModelIdentity(
        "SAM-3D-Objects-3DGS", arxiv_id="2511.16624", is_open=True
    ),
    "Unique3D": ModelIdentity("Unique3D", arxiv_id="2405.20343", is_open=True),
    "SF3D": ModelIdentity("SF3D", arxiv_id="2408.00653", is_open=True),
    "MeshFormer": ModelIdentity("MeshFormer", arxiv_id="2408.10198", is_open=False),
    "Real3D": ModelIdentity("Real3D", arxiv_id="2406.08479", is_open=True),
    "TRELLIS.2-4B": ModelIdentity("TRELLIS.2-4B", arxiv_id="2512.14692", is_open=True),
    "SPAR3D": ModelIdentity("SPAR3D", arxiv_id="2501.04689", is_open=True),
    "TripoSR": ModelIdentity("TripoSR", arxiv_id="2403.02151", is_open=True),
    "LGM": ModelIdentity("LGM", arxiv_id="2402.05054", is_open=True),
    "3DTopia-XL": ModelIdentity("3DTopia-XL", arxiv_id="2409.12957", is_open=True),
    "UniLat3D-3DGS": ModelIdentity(
        "UniLat3D-3DGS", arxiv_id="2509.25079", is_open=True
    ),
    "UniLat3D-Mesh": ModelIdentity(
        "UniLat3D-Mesh", arxiv_id="2509.25079", is_open=True
    ),
}


@dataclass(frozen=True)
class ArenaEntry:
    name: str
    rank: int
    score: int
    votes: int
    open_source: bool


def parse_arena_leaderboard(payload: Any) -> list[ArenaEntry]:
    """Validate the public Space response before it can affect persisted rows.

    Rows the Space lists without a rank are not yet on the leaderboard and are
    skipped; every ranked row must still be valid.
    """
    if not isinstance(payload, list):
        raise TypeError("3D Arena response must be a JSON list")

    entries: list[ArenaEntry] = []
    names: set[str] = set()
    ranks: set[int] = set()
    for raw in payload:
        if not isinstance(raw, dict):
            raise TypeError("3D Arena rows must be JSON objects")
        name = raw.get("name")
        rank = raw.get("rank")
        score = raw.get("score")
        votes = raw.get("votes")
        open_source = raw.get("open_source")
        if not isinstance(name, str) or not name.strip() or len(name) > 255:
            raise ValueError("3D Arena row has an invalid model name")
        if rank is None:
            continue
        try:
            parsed_rank = int(rank)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"3D Arena rank is invalid for {name}") from exc
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise TypeError(f"3D Arena score is invalid for {name}")
        if isinstance(votes, bool) or not isinstance(votes, int):
            raise TypeError(f"3D Arena vote count is invalid for {name}")
        if not isinstance(open_source, bool):
            raise TypeError(f"3D Arena open-source flag is invalid for {name}")
        if name in names or parsed_rank in ranks:
            raise ValueError("3D Arena response contains duplicate names or ranks")
        if parsed_rank < 1 or not 0 < score < 10_000 or votes < 0:
            raise ValueError(f"3D Arena row is outside accepted bounds for {name}")
        names.add(name)
        ranks.add(parsed_rank)
        entries.append(
            ArenaEntry(
                name=name,
                rank=parsed_rank,
                score=int(score),
                votes=votes,
                open_source=open_source,
            )
        )

    if not MIN_EXPECTED_ENTRIES <= len(entries) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"3D Arena returned {len(entries)} ranked rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )
    if ranks != set(range(1, len(entries) + 1)):
        raise ValueError("3D Arena ranks must be contiguous and start at one")
    return sorted(entries, key=lambda entry: entry.rank)


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        try:
            delay = float(retry_after)
        except ValueError:
            delay = None
        else:
            if 0 < delay <= MAX_RETRY_AFTER_SECONDS:
                return delay
    if attempt < len(RETRY_BACKOFF_SECONDS):
        return RETRY_BACKOFF_SECONDS[attempt]
    return RETRY_BACKOFF_SECONDS[-1]


def fetch_arena_leaderboard(
    client: httpx.Client | None = None,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> list[ArenaEntry]:
    """Fetch the public JSON proxy exposed by the 3D Arena Space."""
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(20, connect=5),
        follow_redirects=False,
        headers={"User-Agent": "paperswithcode-3d-arena-sync/1.0"},
    )
    try:
        response: httpx.Response | None = None
        for attempt in range(MAX_FETCH_ATTEMPTS):
            response = active_client.get(ARENA_ENDPOINT)
            if (
                response.status_code in RETRYABLE_STATUS_CODES
                and attempt + 1 < MAX_FETCH_ATTEMPTS
            ):
                sleep(_retry_delay(response, attempt))
                continue
            response.raise_for_status()
            return parse_arena_leaderboard(response.json())
        assert response is not None
        response.raise_for_status()
        raise AssertionError("unreachable")
    finally:
        if owned_client:
            active_client.close()


def leaderboard_entries(entries: list[ArenaEntry]) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            entry.name,
            entry.score,
            f"Elo {entry.score} from {entry.votes} votes",
            lab=entry.name,
        )
        for entry in entries
    ]


def fetch_3d_arena(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_arena_leaderboard(client))


def legacy_model_name(row: Evaluation) -> str | None:
    """The pre-engine 3D Arena sync keyed its rows by the upstream model name."""
    return row.model_name


BOARD = LiveLeaderboard(
    source="3D Arena",
    provider="3d-arena",
    url=ARENA_SOURCE_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=METRIC_NAME,
    identities=MODEL_IDENTITIES,
    min_selected=MIN_SELECTED_ENTRIES,
    protocol="Elo from pairwise votes on rendered image-to-3D outputs.",
    effort_in_model_name=True,
    legacy_key=legacy_model_name,
)
