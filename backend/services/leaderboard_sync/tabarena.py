"""Live board for the living TabArena model leaderboard.

TabArena's Space publishes its canonical default model view as a CSV: one row
per model and variant (default, tuned, tuned + ensembled) with its Elo. A
reviewed manifest maps each model to its introducing paper; every variant of a
model shares that paper. The shared ``LiveLeaderboardSyncService`` publishes
the rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from io import StringIO
from math import isfinite
from typing import Any

import httpx
import pandas as pd

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.model_matching import link_owner
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
)

TABARENA_SOURCE_URL = "https://huggingface.co/spaces/TabArena/leaderboard"
TABARENA_CSV_URL = (
    f"{TABARENA_SOURCE_URL}/resolve/main/data/entrants_models/"
    "imputation_yes/splits_all/tasks_all/datasets_all/website_leaderboard.csv"
)
DATASET_SLUG = "tabarena-v0-1"
TASK_SLUG = "tabular-learning"
METRIC_NAME = "Elo"
MIN_EXPECTED_ENTRIES = 50
MAX_EXPECTED_ENTRIES = 200
MIN_SELECTED_ENTRIES = 40
VARIANTS = ("default", "tuned", "tuned + ensembled")
USER_AGENT = "paperswithcode-tabarena-sync/1.0"

EXPECTED_COLUMNS = (
    "#",
    "Type",
    "TypeName",
    "Model",
    "Elo [⬆️]",
    "Elo 95% CI",
    "Score [⬆️]",
    "Rank [⬇️]",
    "Harmonic Rank [⬇️]",
    "Improvability (%) [⬇️]",
    "Median Train Time (s/1K) [⬇️]",
    "Median Predict Time (s/1K) [⬇️]",
    "Verified",
    "Imputed (%) [⬇️]",
    "Imputed",
    "Hardware",
    "MethodClass",
    "Tags",
    "Commercial",
    "License",
)
MODEL_CELL_RE = re.compile(
    r"^\[(?P<name>.+?) \((?P<variant>default|tuned|tuned \+ ensembled)\)\]"
    r"\((?P<url>https://[^)]+)\)"
    r"(?: \[(?P<imputed>[0-9]+(?:\.[0-9]+)?)% IMPUTED\])?$"
)
CI_RE = re.compile(r"^\+[0-9]+(?:\.[0-9]+)?/-[0-9]+(?:\.[0-9]+)?$")


@dataclass(frozen=True)
class TabArenaEntry:
    model_name: str
    model_url: str
    position: int
    elo: float
    elo_ci: str
    score: float
    average_rank: float
    harmonic_rank: float
    improvability_pct: float
    median_train_time: float
    median_predict_time: float
    verified: bool
    imputed_pct: float
    hardware: str
    tags: tuple[str, ...]


_MODELS: dict[str, ModelIdentity] = {
    "LimiX-2-1016": ModelIdentity("LimiX-2-1016", arxiv_id="2609.17488", is_open=True),
    "TabPFN-3.5": ModelIdentity("TabPFN-3.5", arxiv_id="2609.17895", is_open=True),
    "Inpriora": ModelIdentity(
        "Inpriora",
        source_url="https://github.com/ai-for-data/inpriora/blob/main/README.md",
        is_open=True,
    ),
    "Lattice": ModelIdentity(
        "Lattice", source_url="https://github.com/hachure-ai/Lattice", is_open=True
    ),
    "TabPOINT": ModelIdentity(
        "TabPOINT", source_url="https://github.com/rgklab/tabpoint", is_open=True
    ),
    "TabFM": ModelIdentity("TabFM", arxiv_id="2609.37959", is_open=True),
    "TabPFN-3.5-Fast": ModelIdentity(
        "TabPFN-3.5-Fast", arxiv_id="2609.17895", is_open=True
    ),
    "Mitra-v2": ModelIdentity("Mitra-v2", arxiv_id="2609.04540", is_open=True),
    "EXAONE-Tabular": ModelIdentity(
        "EXAONE-Tabular",
        source_url="https://github.com/LGAI-Research/EXAONE-Tabular",
        is_open=True,
    ),
    "Lattice-tiny": ModelIdentity(
        "Lattice-tiny", source_url="https://github.com/hachure-ai/Lattice", is_open=True
    ),
    "TabAbax": ModelIdentity("TabAbax", arxiv_id="2611.00562", is_open=True),
    "TabPFN-3": ModelIdentity("TabPFN-3", arxiv_id="2605.13986", is_open=True),
    "Xiaomi-TabLDM": ModelIdentity(
        "Xiaomi-TabLDM",
        arxiv_id="2609.03880",
        is_open=True,
        hf_model_url="https://huggingface.co/occams/Xiaomi-TabLDM",
    ),
    "TabPFN-2.6": ModelIdentity("TabPFN-2.6", arxiv_id="2511.08667", is_open=True),
    "TabICLv2": ModelIdentity("TabICLv2", arxiv_id="2602.11139", is_open=True),
    "RealTabPFN-2.5": ModelIdentity(
        "RealTabPFN-2.5", arxiv_id="2511.08667", is_open=True
    ),
    "TabM-A": ModelIdentity("TabM-A", arxiv_id="2609.16309", is_open=True),
    "RealMLP": ModelIdentity("RealMLP", arxiv_id="2407.04491", is_open=True),
    "TabDPT-Turbo": ModelIdentity("TabDPT-Turbo", arxiv_id="2608.01400", is_open=True),
    "TabDPT": ModelIdentity("TabDPT", arxiv_id="2410.18164", is_open=True),
    "MLP-A": ModelIdentity("MLP-A", arxiv_id="2609.16309", is_open=True),
    "LightPFN": ModelIdentity(
        "LightPFN",
        source_url="https://github.com/GioOtto/LightPFN/blob/main/paper/LightPFN15_report.pdf",
        is_open=True,
    ),
    "TabM": ModelIdentity("TabM", arxiv_id="2410.24210", is_open=True),
    "LightGBM": ModelIdentity(
        "LightGBM",
        source_url="https://papers.nips.cc/paper_files/paper/2017/hash/6449f44a102fde848669bdd9eb6b76fa-Abstract.html",
        is_open=True,
    ),
    "CatBoost": ModelIdentity("CatBoost", arxiv_id="1706.09516", is_open=True),
    "iLTM": ModelIdentity("iLTM", arxiv_id="2511.15941", is_open=True),
    "ModernNCA": ModelIdentity("ModernNCA", arxiv_id="2407.03257", is_open=True),
    "ChimeraBoost": ModelIdentity(
        "ChimeraBoost",
        source_url="https://github.com/bbstats/chimeraboost",
        is_open=True,
    ),
    "TabPack": ModelIdentity("TabPack", arxiv_id="2607.05380", is_open=True),
    "XGBoost": ModelIdentity("XGBoost", arxiv_id="1603.02754", is_open=True),
    "LimiX": ModelIdentity("LimiX", arxiv_id="2509.03505", is_open=True),
    "xRFM": ModelIdentity("xRFM", arxiv_id="2508.10053", is_open=True),
    "TabSwift": ModelIdentity("TabSwift", arxiv_id="2606.07345", is_open=True),
    "TabPFNv2": ModelIdentity("TabPFNv2", arxiv_id="2207.01848", is_open=True),
    "Mitra": ModelIdentity("Mitra", arxiv_id="2510.21204", is_open=True),
    "TabICL": ModelIdentity("TabICL", arxiv_id="2502.05564", is_open=True),
    "BetaTabPFN": ModelIdentity("BetaTabPFN", arxiv_id="2502.02527", is_open=True),
    "SAP-RPT-OSS": ModelIdentity("SAP-RPT-OSS", arxiv_id="2506.10707", is_open=True),
    "TorchMLP": ModelIdentity("TorchMLP", arxiv_id="2003.06505", is_open=True),
    "EBM": ModelIdentity(
        "EBM",
        source_url="https://www.cs.cornell.edu/~yinlou/papers/lou-kdd13.pdf",
        is_open=True,
    ),
    "PrismBoost": ModelIdentity(
        "PrismBoost",
        source_url="https://github.com/PrismBoost/PrismBoost/blob/main/README.md",
        is_open=True,
    ),
    "ExtraTrees": ModelIdentity(
        "ExtraTrees",
        source_url="https://link.springer.com/article/10.1007/s10994-006-6226-1",
        is_open=True,
    ),
    "FastaiMLP": ModelIdentity("FastaiMLP", arxiv_id="2003.06505", is_open=True),
    "APLR": ModelIdentity(
        "APLR",
        source_url="https://github.com/ottenbreit-data-science/aplr",
        is_open=True,
    ),
    "TabSTAR-v1.1": ModelIdentity("TabSTAR-v1.1", arxiv_id="2505.18125", is_open=True),
    "RandomForest": ModelIdentity(
        "RandomForest",
        source_url="https://link.springer.com/article/10.1023/A:1010933404324",
        is_open=True,
    ),
    "Nori-30M": ModelIdentity(
        "Nori-30M",
        source_url="https://doi.org/10.5281/zenodo.20710462",
        is_open=True,
        hf_model_url="https://huggingface.co/Synthefy/Nori-30M",
    ),
    "Nori": ModelIdentity(
        "Nori", source_url="https://doi.org/10.5281/zenodo.20710462", is_open=True
    ),
    "PerpetualBooster": ModelIdentity(
        "PerpetualBooster", source_url="https://perpetual-ml.com/", is_open=True
    ),
    "OrionMSP": ModelIdentity("OrionMSP", arxiv_id="2511.02818", is_open=True),
    "TabFlex": ModelIdentity("TabFlex", arxiv_id="2506.05584", is_open=True),
}

MODEL_IDENTITIES: dict[str, ModelIdentity] = {
    f"{name} ({variant})": replace(identity, model_name=f"{name} ({variant})")
    for name, identity in _MODELS.items()
    for variant in VARIANTS
}


def _number(raw: Any, *, field_name: str, model_name: str) -> float:
    if isinstance(raw, bool):
        raise TypeError(f"TabArena {field_name} is invalid for {model_name}")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"TabArena {field_name} is invalid for {model_name}") from exc
    if not isfinite(value):
        raise ValueError(f"TabArena {field_name} is not finite for {model_name}")
    return value


def parse_tabarena_leaderboard(csv_text: str) -> list[TabArenaEntry]:
    """Parse and strictly validate the Space's canonical default leaderboard."""
    frame = pd.read_csv(StringIO(csv_text))
    if not set(EXPECTED_COLUMNS).issubset(frame.columns):
        raise ValueError("TabArena CSV columns do not match the published contract")
    if not MIN_EXPECTED_ENTRIES <= len(frame) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"TabArena returned {len(frame)} rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )

    entries: list[TabArenaEntry] = []
    names: set[str] = set()
    positions: set[int] = set()
    for raw in frame.to_dict("records"):
        model_cell = raw["Model"]
        if not isinstance(model_cell, str):
            raise TypeError("TabArena model cells must be strings")
        match = MODEL_CELL_RE.fullmatch(model_cell)
        if match is None:
            raise ValueError(f"TabArena model cell is invalid: {model_cell!r}")

        model_name = f"{match.group('name')} ({match.group('variant')})"
        model_url = match.group("url")
        if len(model_name) > 255 or model_name in names:
            raise ValueError(
                "TabArena model names must be unique and at most 255 chars"
            )
        if raw["MethodClass"] != "model":
            raise ValueError(
                f"TabArena default model view contains a non-model: {model_name}"
            )

        try:
            position = int(raw["#"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"TabArena position is invalid for {model_name}") from exc
        if position < 0 or position in positions:
            raise ValueError("TabArena positions must be unique and non-negative")

        elo = _number(raw["Elo [⬆️]"], field_name="Elo", model_name=model_name)
        score = _number(raw["Score [⬆️]"], field_name="score", model_name=model_name)
        average_rank = _number(
            raw["Rank [⬇️]"], field_name="rank", model_name=model_name
        )
        harmonic_rank = _number(
            raw["Harmonic Rank [⬇️]"],
            field_name="harmonic rank",
            model_name=model_name,
        )
        improvability_pct = _number(
            raw["Improvability (%) [⬇️]"],
            field_name="improvability",
            model_name=model_name,
        )
        train_time = _number(
            raw["Median Train Time (s/1K) [⬇️]"],
            field_name="train time",
            model_name=model_name,
        )
        predict_time = _number(
            raw["Median Predict Time (s/1K) [⬇️]"],
            field_name="predict time",
            model_name=model_name,
        )
        imputed_pct = _number(
            raw["Imputed (%) [⬇️]"],
            field_name="imputed percentage",
            model_name=model_name,
        )
        if not 0 < elo < 10_000 or not 0 <= score <= 2:
            raise ValueError(
                f"TabArena quality values are out of bounds for {model_name}"
            )
        if (
            min(
                average_rank, harmonic_rank, improvability_pct, train_time, predict_time
            )
            < 0
        ):
            raise ValueError(f"TabArena values are out of bounds for {model_name}")
        if not 0 <= imputed_pct <= 100:
            raise ValueError(f"TabArena imputation is out of bounds for {model_name}")

        elo_ci = raw["Elo 95% CI"]
        if not isinstance(elo_ci, str) or CI_RE.fullmatch(elo_ci) is None:
            raise ValueError(
                f"TabArena Elo confidence interval is invalid for {model_name}"
            )
        verified_raw = str(raw["Verified"]).strip()
        if verified_raw not in {"✔️", "➖"}:
            raise ValueError(f"TabArena verification flag is invalid for {model_name}")
        hardware = raw["Hardware"]
        if not isinstance(hardware, str) or not hardware.strip():
            raise ValueError(f"TabArena hardware is invalid for {model_name}")

        suffix_pct = float(match.group("imputed") or 0)
        if abs(suffix_pct - imputed_pct) > 0.01:
            raise ValueError(f"TabArena imputation label disagrees for {model_name}")
        imputed_flag = bool(raw["Imputed"])
        if imputed_flag != (imputed_pct > 0):
            raise ValueError(f"TabArena imputation flag disagrees for {model_name}")

        tags_raw = raw["Tags"]
        tags = (
            ()
            if pd.isna(tags_raw)
            else tuple(tag for tag in str(tags_raw).split(";") if tag)
        )
        names.add(model_name)
        positions.add(position)
        entries.append(
            TabArenaEntry(
                model_name=model_name,
                model_url=model_url,
                position=position,
                elo=elo,
                elo_ci=elo_ci,
                score=score,
                average_rank=average_rank,
                harmonic_rank=harmonic_rank,
                improvability_pct=improvability_pct,
                median_train_time=train_time,
                median_predict_time=predict_time,
                verified=verified_raw == "✔️",
                imputed_pct=imputed_pct,
                hardware=hardware.strip(),
                tags=tags,
            )
        )

    if positions != set(range(len(entries))):
        raise ValueError("TabArena positions must be contiguous and start at zero")
    return sorted(entries, key=lambda entry: entry.position)


def leaderboard_entries(entries: list[TabArenaEntry]) -> list[LeaderboardEntry]:
    """Name each entry with its variant; match it by its bare model name.

    The CSV has no organization column, so the lab is the GitHub or Hugging
    Face account (or blog author) of the model's link. Other links point at
    classic baselines' papers or docs; they get no lab, so they never take a
    release-radar slot.
    """
    return [
        LeaderboardEntry(
            entry.model_name,
            entry.elo,
            (
                f"Elo {entry.elo:g} (95% CI {entry.elo_ci}; normalized score "
                f"{entry.score:g}; average rank {entry.average_rank:g}; "
                f"imputed {entry.imputed_pct:g}%; "
                f"verified {'yes' if entry.verified else 'no'})"
            ),
            lab=link_owner(entry.model_url) or "",
            match_name=entry.model_name.rsplit(" (", 1)[0],
        )
        for entry in entries
    ]


def fetch_tabarena(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    csv_text = fetch_text(TABARENA_CSV_URL, client, user_agent=USER_AGENT)
    return leaderboard_entries(parse_tabarena_leaderboard(csv_text))


def legacy_model_name(row: Evaluation) -> str | None:
    """The pre-engine TabArena sync keyed its rows by the variant model name."""
    return row.model_name


BOARD = LiveLeaderboard(
    source="TabArena",
    provider="tabarena",
    url=TABARENA_SOURCE_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=METRIC_NAME,
    identities=MODEL_IDENTITIES,
    min_selected=MIN_SELECTED_ENTRIES,
    excluded={
        "Causilo 1.5 (default)": "duplicates the Elo its own report (arXiv 2612.08668) gives",
    },
    protocol=(
        "Canonical default Space view: models only, all 51 datasets, all tasks "
        "and splits, imputation enabled."
    ),
    adopt_unmanaged=False,
    effort_in_model_name=True,
    legacy_key=legacy_model_name,
)
