"""Live board for DeepSWE's living v1.1 leaderboard.

DeepSWE publishes Pass@1 for every model configuration run with the
mini-swe-agent harness. The board keeps each model's best configuration, named
with its reasoning effort; exact upstream model slugs map to reviewed paper
identities, and the shared ``LiveLeaderboardSyncService`` publishes the rows.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
)

DEEPSWE_ENDPOINT = "https://deepswe.datacurve.ai/artifacts/v1.1/leaderboard-live.json"
DEEPSWE_SOURCE_URL = "https://deepswe.datacurve.ai/"
DATASET_SLUG = "deepswe"
TASK_SLUG = "coding-agents"
METRIC_NAME = "Pass@1"
HARNESS_NAME = "MiniSWE-Agent"
MIN_EXPECTED_CONFIGS = 40
MAX_EXPECTED_CONFIGS = 100
MIN_EXPECTED_MODELS = 15
MAX_EXPECTED_MODELS = 50
MIN_SELECTED_ENTRIES = 10
USER_AGENT = "paperswithcode-deepswe-sync/1.0"


MODEL_PAPER_IDENTITIES: dict[str, ModelIdentity] = {
    "gpt-6-astra": ModelIdentity(
        "GPT-6 Astra", source_url="https://openai.com/index/gpt-6-astra/"
    ),
    "gemini-3-8-flash": ModelIdentity(
        "Gemini 3.8 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/3-8-flash-and-3-8-flash-cyber/"
        ),
    ),
    "glm-5-3": ModelIdentity(
        "GLM-5.3", source_url="https://z.ai/blog/glm-5.3", is_open=True
    ),
    "glm-5-3-flash": ModelIdentity(
        "GLM-5.3-Flash", source_url="https://z.ai/blog/glm-5.3-flash", is_open=True
    ),
    "grok-4-6": ModelIdentity("Grok 4.6", source_url="https://x.ai/news/grok-4-6"),
    "muse-spark-1-2": ModelIdentity(
        "Muse Spark 1.2",
        source_url="https://developer.meta.com/ai/resources/blog/build-with-muse-code/",
    ),
    "qwen3-8-max": ModelIdentity(
        "Qwen3.8 Max", source_url="https://qwen.ai/blog?id=qwen3.8"
    ),
    "gemini-3-7-flash": ModelIdentity(
        "Gemini 3.7 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/introducing-gemini-3-7-flash/"
        ),
    ),
    "claude-opus-5": ModelIdentity(
        "Claude Opus 5", source_url="https://www.anthropic.com/news/claude-opus-5"
    ),
    "gpt-5-6-sol": ModelIdentity(
        "GPT-5.6 Sol", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "claude-fable-5": ModelIdentity(
        "Claude Fable 5",
        source_url="https://www.anthropic.com/news/claude-fable-5-mythos-5",
    ),
    "gpt-5-6-terra": ModelIdentity(
        "GPT-5.6 Terra", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "kimi-k3": ModelIdentity("Kimi K3", arxiv_id="2607.24653", is_open=True),
    "gpt-5-6-luna": ModelIdentity(
        "GPT-5.6 Luna", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "gpt-5-5": ModelIdentity(
        "GPT-5.5", source_url="https://openai.com/index/introducing-gpt-5-5/"
    ),
    "deepseek-v4-pro": ModelIdentity(
        "DeepSeek-V4-Pro", arxiv_id="2606.19348", is_open=True
    ),
    "claude-opus-4-8": ModelIdentity(
        "Claude Opus 4.8", source_url="https://www.anthropic.com/news/claude-opus-4-8"
    ),
    "claude-sonnet-5": ModelIdentity(
        "Claude Sonnet 5", source_url="https://www.anthropic.com/news/claude-sonnet-5"
    ),
    "grok-4-5": ModelIdentity("Grok 4.5", source_url="https://x.ai/news/grok-4-5"),
    "deepseek-v4-flash": ModelIdentity(
        "DeepSeek-V4-Flash", arxiv_id="2606.19348", is_open=True
    ),
    "muse-spark-1-1": ModelIdentity(
        "Muse Spark 1.1",
        source_url="https://ai.meta.com/blog/introducing-muse-spark-meta-model-api/",
    ),
    "gpt-5-4": ModelIdentity(
        "GPT-5.4", source_url="https://openai.com/index/introducing-gpt-5-4/"
    ),
    "gemini-3-6-flash": ModelIdentity(
        "Gemini 3.6 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
        ),
    ),
    "glm-5-2": ModelIdentity(
        "GLM-5.2", source_url="https://z.ai/blog/glm-5.2", is_open=True
    ),
    "gemini-3-5-flash": ModelIdentity(
        "Gemini 3.5 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-3-5/"
        ),
    ),
    "kimi-k2-7-code": ModelIdentity(
        "Kimi K2.7 Code",
        source_url="https://huggingface.co/moonshotai/Kimi-K2.7-Code",
        is_open=True,
    ),
    "claude-sonnet-4-6": ModelIdentity(
        "Claude Sonnet 4.6",
        source_url="https://www.anthropic.com/news/claude-sonnet-4-6",
    ),
    "gemini-3-1-pro-preview": ModelIdentity(
        "Gemini 3.1 Pro Preview",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-3-1-pro/"
        ),
    ),
}


@dataclass(frozen=True)
class DeepSweEntry:
    model: str
    harness: str
    reasoning_effort: str | None
    config: str
    pass_at_1: float
    ci_half: float
    n_attempted: int
    n_tasks_attempted: int
    n_runs: int
    mean_cost_usd: float | None
    mean_output_tokens: float | None
    mean_agent_steps: float | None
    provider: str = ""


@dataclass(frozen=True)
class DeepSweLeaderboard:
    generated_at: datetime
    n_tasks: int
    entries: list[DeepSweEntry]


def _finite_number(value: Any, *, field_name: str, model: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"DeepSWE {field_name} is invalid for {model}")
    parsed = float(value)
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        raise ValueError(f"DeepSWE {field_name} is not finite for {model}")
    return parsed


def parse_deepswe_leaderboard(payload: Any) -> DeepSweLeaderboard:
    """Validate the upstream artifact before it can affect persisted rows."""
    if not isinstance(payload, dict):
        raise TypeError("DeepSWE response must be a JSON object")
    rows = payload.get("rows")
    if not isinstance(rows, list):
        raise TypeError("DeepSWE rows must be a JSON list")
    if not MIN_EXPECTED_CONFIGS <= len(rows) <= MAX_EXPECTED_CONFIGS:
        raise ValueError(
            f"DeepSWE returned {len(rows)} configs; expected "
            f"{MIN_EXPECTED_CONFIGS}-{MAX_EXPECTED_CONFIGS}"
        )
    n_tasks = payload.get("n_tasks_in_set")
    if (
        isinstance(n_tasks, bool)
        or not isinstance(n_tasks, int)
        or not 100 <= n_tasks <= 200
    ):
        raise ValueError("DeepSWE task count is outside accepted bounds")
    generated_raw = payload.get("generated_at")
    if not isinstance(generated_raw, str):
        raise TypeError("DeepSWE generated_at must be an ISO timestamp")
    generated_at = datetime.fromisoformat(generated_raw.replace("Z", "+00:00"))
    if generated_at.tzinfo is None:
        raise ValueError("DeepSWE generated_at must include a timezone")

    entries: list[DeepSweEntry] = []
    configs: set[str] = set()
    models: set[str] = set()
    for raw in rows:
        if not isinstance(raw, dict):
            raise TypeError("DeepSWE rows must be JSON objects")
        model = raw.get("model")
        harness = raw.get("harness")
        effort = raw.get("reasoning_effort")
        config = raw.get("config")
        if not isinstance(model, str) or not model.strip() or len(model) > 255:
            raise ValueError("DeepSWE row has an invalid model")
        if harness != "mini-swe-agent":
            raise ValueError(f"DeepSWE harness is invalid for {model}")
        if effort is not None and (
            not isinstance(effort, str) or not effort.strip() or len(effort) > 32
        ):
            raise ValueError(f"DeepSWE reasoning effort is invalid for {model}")
        if not isinstance(config, str) or not config.strip() or len(config) > 255:
            raise ValueError(f"DeepSWE config is invalid for {model}")
        provider = raw.get("provider")
        if not isinstance(provider, str) or len(provider) > 200:
            provider = ""
        if config in configs:
            raise ValueError("DeepSWE response contains duplicate configs")
        configs.add(config)
        models.add(model)

        score = _finite_number(
            raw.get("pass_at_1"), field_name="pass_at_1", model=model
        )
        ci_half = _finite_number(raw.get("ci_half"), field_name="ci_half", model=model)
        if not 0 <= score <= 1 or not 0 <= ci_half <= 1:
            raise ValueError(f"DeepSWE score is outside accepted bounds for {model}")
        integer_fields: dict[str, int] = {}
        for field_name in ("n_attempted", "n_tasks_attempted", "n_runs"):
            value = raw.get(field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"DeepSWE {field_name} is invalid for {model}")
            integer_fields[field_name] = value
        if integer_fields["n_tasks_attempted"] > n_tasks:
            raise ValueError(f"DeepSWE attempted too many tasks for {model}")

        optional_numbers: dict[str, float | None] = {}
        for field_name in (
            "mean_cost_usd",
            "mean_output_tokens",
            "mean_agent_steps",
        ):
            value = raw.get(field_name)
            optional_numbers[field_name] = (
                None
                if value is None
                else _finite_number(value, field_name=field_name, model=model)
            )
            if (
                optional_numbers[field_name] is not None
                and optional_numbers[field_name] < 0
            ):
                raise ValueError(f"DeepSWE {field_name} is negative for {model}")

        entries.append(
            DeepSweEntry(
                model=model,
                harness=harness,
                reasoning_effort=effort,
                config=config,
                pass_at_1=score,
                ci_half=ci_half,
                n_attempted=integer_fields["n_attempted"],
                n_tasks_attempted=integer_fields["n_tasks_attempted"],
                n_runs=integer_fields["n_runs"],
                mean_cost_usd=optional_numbers["mean_cost_usd"],
                mean_output_tokens=optional_numbers["mean_output_tokens"],
                mean_agent_steps=optional_numbers["mean_agent_steps"],
                provider=provider.strip(),
            )
        )

    if not MIN_EXPECTED_MODELS <= len(models) <= MAX_EXPECTED_MODELS:
        raise ValueError(
            f"DeepSWE returned {len(models)} models; expected "
            f"{MIN_EXPECTED_MODELS}-{MAX_EXPECTED_MODELS}"
        )
    return DeepSweLeaderboard(
        generated_at=generated_at.astimezone(UTC), n_tasks=n_tasks, entries=entries
    )


def select_best_entries(entries: list[DeepSweEntry]) -> list[DeepSweEntry]:
    """Select the source-defined best Pass@1 configuration for each model."""
    best: dict[str, DeepSweEntry] = {}
    for entry in entries:
        current = best.get(entry.model)
        if current is None or entry.pass_at_1 > current.pass_at_1:
            best[entry.model] = entry
    return sorted(best.values(), key=lambda entry: (-entry.pass_at_1, entry.model))


def _model_name(entry: DeepSweEntry) -> str:
    identity = MODEL_PAPER_IDENTITIES.get(entry.model)
    display = identity.model_name if identity else entry.model
    return (
        f"{display} ({entry.reasoning_effort})" if entry.reasoning_effort else display
    )


def _detail(entry: DeepSweEntry, n_tasks: int) -> str:
    details = [
        f"Pass@1 {entry.pass_at_1 * 100:.2f}% for the best configuration",
        f"reasoning effort {entry.reasoning_effort or 'not reported'}",
        f"{entry.n_tasks_attempted}/{n_tasks} tasks attempted",
        f"{entry.n_attempted} scored attempts across {entry.n_runs} runs",
        f"95% confidence interval ±{entry.ci_half * 100:.2f} percentage points",
    ]
    if entry.mean_cost_usd is not None:
        details.append(f"mean cost ${entry.mean_cost_usd:.2f} per attempt")
    return "; ".join(details)


def leaderboard_entries(leaderboard: DeepSweLeaderboard) -> list[LeaderboardEntry]:
    """One entry per model: its best configuration, named with its effort."""
    return [
        LeaderboardEntry(
            _model_name(entry),
            round(entry.pass_at_1 * 100, 2),
            _detail(entry, leaderboard.n_tasks),
            harness=HARNESS_NAME,
            lab=entry.provider,
            evaluated_on=leaderboard.generated_at.date(),
            upstream_id=entry.model,
            match_name=entry.model,
        )
        for entry in select_best_entries(leaderboard.entries)
    ]


def fetch_deepswe(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    payload = fetch_text(DEEPSWE_ENDPOINT, client, user_agent=USER_AGENT)
    return leaderboard_entries(parse_deepswe_leaderboard(json.loads(payload)))


_LEGACY_MODEL = re.compile(r" upstream_model=([^;]+);")


def legacy_upstream_model(row: Evaluation) -> str | None:
    """Read the upstream slug the pre-engine DeepSWE sync wrote in a methodology."""
    match = _LEGACY_MODEL.search(row.methodology or "")
    return match and match.group(1)


BOARD = LiveLeaderboard(
    source="DeepSWE",
    provider="deepswe",
    url=DEEPSWE_SOURCE_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=METRIC_NAME,
    identities=MODEL_PAPER_IDENTITIES,
    min_selected=MIN_SELECTED_ENTRIES,
    protocol=(
        "DeepSWE v1.1 with the mini-swe-agent harness; each model's best "
        "configuration by Pass@1."
    ),
    adopt_unmanaged=False,
    effort_in_model_name=True,
    legacy_key=legacy_upstream_model,
)
