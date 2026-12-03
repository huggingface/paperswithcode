"""Synchronize the official FrontierCS 2 leaderboard."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
    js_literal,
)

FRONTIERCS_2_URL = "https://frontier-cs.org/#leaderboard"
FRONTIERCS_2_DATA_URL = "https://frontier-cs.org/assets/js/fcs2-data.js"
TASK_SLUG = "auto-research"
DATASET_SLUG = "frontiercs-2"
PASS_RATE = "Pass Rate"
FCI = "FCI"
LEGACY_ENTRY_PATTERN = re.compile(
    re.escape(managed_methodology_prefix("FrontierCS 2"))
    + r' Official leaderboard entry "(?P<name>[^"]+)" \((?P<harness>[^)]+)\):'
)
MIN_EXPECTED_ENTRIES = 8
MAX_EXPECTED_ENTRIES = 200
MIN_SELECTED_ENTRIES = 8


_DEEPSEEK_V4_1_FLASH = "2609.19969"

MODEL_IDENTITIES: dict[str, ModelIdentity] = {
    "Claude Opus 5.5": ModelIdentity(
        "Claude Opus 5.5", source_url="https://www.anthropic.com/claude-opus-5-5"
    ),
    "Gemini 4 Argon": ModelIdentity(
        "Gemini 4 Argon",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-4-argon/"
        ),
    ),
    "GPT-6 Astra": ModelIdentity(
        "GPT-6 Astra", source_url="https://openai.com/index/gpt-6-astra/"
    ),
    "GPT-6.1 Sol": ModelIdentity(
        "GPT-6.1 Sol", source_url="https://openai.com/index/introducing-gpt-6-1-sol/"
    ),
    "GPT-6.1 Terra": ModelIdentity(
        "GPT-6.1 Terra", source_url="https://openai.com/index/introducing-gpt-6-1-terra"
    ),
    "GLM 5.3": ModelIdentity(
        "GLM-5.3",
        source_url="https://z.ai/blog/glm-5.3",
        is_open=True,
        hf_model_url="https://huggingface.co/zai-org/GLM-5.3",
    ),
    "GLM 5.3 Flash": ModelIdentity(
        "GLM-5.3-Flash",
        source_url="https://z.ai/blog/glm-5.3-flash",
        is_open=True,
        hf_model_url="https://huggingface.co/zai-org/GLM-5.3-Flash",
    ),
    "Kimi K3": ModelIdentity(
        "Kimi K3",
        arxiv_id="2607.24653",
        is_open=True,
        hf_model_url="https://huggingface.co/moonshotai/Kimi-K3",
    ),
    "Kimi K3.1 Pro": ModelIdentity(
        "Kimi K3.1 Pro",
        source_url="https://www.kimi.com/blog/kimi-k3-1-pro",
        is_open=True,
    ),
    "DeepSeek V4.1 Flash": ModelIdentity(
        "DeepSeek-V4.1-Flash",
        arxiv_id=_DEEPSEEK_V4_1_FLASH,
        is_open=True,
        hf_model_url="https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash",
    ),
    "DeepSeek V4.1 Flash 1017": ModelIdentity(
        "DeepSeek-V4.1-Flash-1017",
        arxiv_id=_DEEPSEEK_V4_1_FLASH,
        is_open=True,
        hf_model_url="https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017",
    ),
    "Muse Spark 1.3": ModelIdentity(
        "Muse Spark 1.3",
        source_url="https://research.meta.ai/blog/introducing-muse-spark-1-3",
    ),
    "Muse Wonder 1.0": ModelIdentity(
        "Muse Wonder 1.0", source_url="https://research.meta.ai/blog/muse-wonder"
    ),
    "Qwen 3.8 Max": ModelIdentity(
        "Qwen3.8-Max", source_url="https://qwen.ai/blog?id=qwen3.8"
    ),
    "Step 5 Preview": ModelIdentity(
        "Step-5-Preview",
        source_url="https://huggingface.co/stepfun-ai/Step-5-Preview",
        is_open=True,
        hf_model_url="https://huggingface.co/stepfun-ai/Step-5-Preview",
    ),
}


@dataclass(frozen=True)
class FrontierCSEntry:
    upstream_id: str
    name: str
    harness: str
    pass_rate: float
    passes: int
    runs: int
    fci: float
    fci_low: float
    fci_high: float
    lab: str = ""

    @property
    def label(self) -> str:
        return f"{self.name} ({self.harness})"


@dataclass(frozen=True)
class FrontierCSLeaderboard:
    updated: date
    entries: list[FrontierCSEntry]


def _literal(source: str, name: str) -> Any:
    """Decode the JS object/array literal assigned to a top-level constant."""
    matches = list(re.finditer(rf"(?<![\w.$]){name}=(?=[\[{{])", source))
    if len(matches) != 1:
        raise ValueError(f"FrontierCS data has {len(matches)} {name} literals")
    return js_literal(source, matches[0].end(), f"FrontierCS {name}")


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"FrontierCS {what} is not a number: {value!r}")
    return float(value)


def parse_frontiercs_2(source: str) -> FrontierCSLeaderboard:
    """Parse the leaderboard constants, failing on any layout change."""
    if not isinstance(source, str) or not source.strip():
        raise TypeError("FrontierCS response must be non-empty JavaScript")
    updated_match = re.findall(r'(?<![\w.$])UPDATED="([^"]+)"', source)
    if len(updated_match) != 1:
        raise ValueError("FrontierCS UPDATED date layout changed")
    updated = datetime.strptime(updated_match[0], "%B %d, %Y").date()
    models = _literal(source, "MODELS")
    passes = _literal(source, "PASS")
    indices = _literal(source, "ECI")
    if not isinstance(models, list) or not isinstance(passes, dict):
        raise ValueError("FrontierCS MODELS/PASS layout changed")
    if not isinstance(indices, dict):
        raise ValueError("FrontierCS ECI layout changed")
    entries: list[FrontierCSEntry] = []
    seen: set[str] = set()
    for model in models:
        if not isinstance(model, dict):
            raise ValueError("FrontierCS model layout changed")
        upstream_id, name, harness = model.get("id"), model.get("name"), model.get("h")
        if not all(
            isinstance(v, str) and v.strip() for v in (upstream_id, name, harness)
        ):
            raise ValueError(f"FrontierCS model is malformed: {model!r}")
        if len(name) > 200 or len(harness) > 200:
            raise ValueError(f"FrontierCS model is malformed: {model!r}")
        pass_row, index_row = passes.get(upstream_id), indices.get(upstream_id)
        if not isinstance(pass_row, list) or len(pass_row) != 3:
            raise ValueError(f"FrontierCS pass rate is missing for {upstream_id}")
        if not isinstance(index_row, list) or len(index_row) != 4:
            raise ValueError(f"FrontierCS FCI is missing for {upstream_id}")
        rate, passed, runs = (_number(v, f"{upstream_id} pass") for v in pass_row)
        fci, low, high, _tasks = (_number(v, f"{upstream_id} FCI") for v in index_row)
        if not (runs > 0 and 0 <= passed <= runs and passed == int(passed)):
            raise ValueError(f"FrontierCS pass counts are invalid for {upstream_id}")
        if abs(passed / runs * 100 - rate) > 0.05 + 1e-9:
            raise ValueError(f"FrontierCS pass rate disagrees for {upstream_id}")
        if not low <= fci <= high:
            raise ValueError(f"FrontierCS FCI interval is invalid for {upstream_id}")
        lab = model.get("lab")
        if not isinstance(lab, str) or len(lab) > 200:
            raise ValueError(f"FrontierCS model is malformed: {model!r}")
        entry = FrontierCSEntry(
            upstream_id,
            name,
            harness,
            rate,
            int(passed),
            int(runs),
            fci,
            low,
            high,
            lab.strip(),
        )
        if entry.label in seen:
            raise ValueError(f"FrontierCS lists {entry.label!r} twice")
        seen.add(entry.label)
        entries.append(entry)
    if not MIN_EXPECTED_ENTRIES <= len(entries) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"FrontierCS 2 has {len(entries)} entries; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )
    return FrontierCSLeaderboard(updated, entries)


def fetch_frontiercs_2_leaderboard(
    client: httpx.Client | None = None,
) -> FrontierCSLeaderboard:
    return parse_frontiercs_2(fetch_text(FRONTIERCS_2_DATA_URL, client))


def leaderboard_entries(leaderboard: FrontierCSLeaderboard) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            name=entry.name,
            value=entry.pass_rate,
            detail=(
                f"{entry.pass_rate}% pass rate ({entry.passes}/{entry.runs} runs "
                f"beat the human reference), FCI {entry.fci} (90% interval "
                f"{entry.fci_low} to {entry.fci_high})"
            ),
            harness=entry.harness,
            lab=entry.lab,
            evaluated_on=leaderboard.updated,
            extra_metrics={FCI: entry.fci},
        )
        for entry in leaderboard.entries
    ]


def fetch_frontiercs_2(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_frontiercs_2_leaderboard(client))


def legacy_label(row: Evaluation) -> str | None:
    match = LEGACY_ENTRY_PATTERN.match(row.methodology or "")
    return f"{match['name']} ({match['harness']})" if match else None


BOARD = LiveLeaderboard(
    source="FrontierCS 2",
    provider="frontiercs-2",
    url=FRONTIERCS_2_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=PASS_RATE,
    extra_metrics=(FCI,),
    identities=MODEL_IDENTITIES,
    min_selected=MIN_SELECTED_ENTRIES,
    adopt_unmanaged=False,
    legacy_key=legacy_label,
    protocol="One run per task; FCI is refitted on every leaderboard update with Kimi K2.7 at 0.",
)
