"""Live boards for the TALENT, MulTaBench and STRABLE tabular leaderboards.

Each leaderboard publishes the data behind its page as a static file. TALENT
lists one Elo per model. MulTaBench and STRABLE rank pipelines (a text or image
encoder plus a tabular model), so their parsers keep each model's best pipeline
and name its encoder in the entry's detail. One reviewed manifest maps the
models of all boards to their introducing papers.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from io import StringIO
from math import isfinite
from typing import Any

import httpx

from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    check_entry_count,
    fetch_text,
)
from backend.services.leaderboard_sync.model_matching import link_owner

TASK_SLUG = "tabular-learning"

TALENT_URL = "https://huggingface.co/spaces/LAMDA-Tabular/TALENT-leaderboard"
TALENT_DATA_URL = f"{TALENT_URL}/resolve/main/dist/data"
TALENT_BENCHMARK_ID = "talent-300"
TALENT_DATASETS = 300

MULTABENCH_URL = "https://huggingface.co/spaces/multabench/leaderboard"
MULTABENCH_DATA_URL = f"{MULTABENCH_URL}/resolve/main/data"
MULTABENCH_DATASETS = 20
MULTABENCH_SLUGS = {"text": "multabench-text", "image": "multabench-image"}

STRABLE_URL = "https://gblayer.github.io/strable-leaderboard/"
STRABLE_DATA_URL = f"{STRABLE_URL}results.json"
STRABLE_FOLDS = 324


def _paper(model_name: str, arxiv_id: str, **fields: Any) -> ModelIdentity:
    return ModelIdentity(model_name, arxiv_id=arxiv_id, **({"is_open": True} | fields))


def _external(model_name: str, source_url: str, **fields: Any) -> ModelIdentity:
    return ModelIdentity(
        model_name, source_url=source_url, **({"is_open": True} | fields)
    )


_LATTICE_URL = "https://github.com/hachure-ai/Lattice"

_MODELS = {
    identity.model_name: identity
    for identity in (
        _paper("AutoInt", "1810.11921"),
        _paper("CatBoost", "1706.09516"),
        _paper("Causilo", "2609.22866"),
        _paper("Causilo 1.5", "2612.08668"),
        _paper("Causilo 1.5 (Light)", "2612.08668"),
        _paper("ConTextTab", "2506.10707"),
        _paper("DCNv2", "2008.13535"),
        _external("EXAONE-Tabular", "https://github.com/LGAI-Research/EXAONE-Tabular"),
        _paper("ExcelFormer", "2301.02819"),
        _external(
            "ExtraTrees", "https://link.springer.com/article/10.1007/s10994-006-6226-1"
        ),
        _paper("FT-Transformer", "2106.11959"),
        _paper("FTFM-1", "2610.25558"),
        _paper("GrowNet", "2002.07971"),
        _external(
            "Inpriora",
            "https://github.com/ai-for-data/inpriora/blob/main/README.md",
        ),
        _paper("Kumo-Tabular", "2611.23001"),
        _paper("Kumo-Tabular-Medium", "2611.23001"),
        _paper("Kumo-Tabular-Small", "2611.23001"),
        _external("Lattice", _LATTICE_URL),
        _external("Lattice 1.1 Small", _LATTICE_URL),
        _external("Lattice-tiny", _LATTICE_URL),
        _external(
            "LightGBM",
            "https://papers.nips.cc/paper_files/paper/2017/hash/6449f44a102fde848669bdd9eb6b76fa-Abstract.html",
        ),
        _paper("LimiX-16M", "2509.03505"),
        _paper("LimiX-2M", "2509.03505"),
        _paper("LimiX-2", "2609.17488"),
        _paper("MLP-PLR", "2203.05556"),
        _paper("Mambular", "2408.06291"),
        _paper("Mitra-v2", "2609.04540"),
        _paper("ModernNCA", "2407.03257"),
        _paper("ModernNCA (ensemble)", "2407.03257"),
        _paper("NODE", "1909.06312"),
        _external(
            "RandomForest",
            "https://link.springer.com/article/10.1023/A:1010933404324",
        ),
        _paper("RealMLP", "2407.04491"),
        _external(
            "RefineICL-2",
            "https://huggingface.co/inclusionAI/LingSante-Pulse-RefineICL-2/resolve/main/refineicl-2-technical-report.pdf",
        ),
        _paper("ResNet (tabular)", "2106.11959"),
        _external("Seldon", "https://technical-report.neuralk.ai/"),
        _external("Seldon-Mini", "https://technical-report.neuralk.ai/"),
        _paper("SNN", "1706.02515"),
        _paper("SwitchTab", "2401.02013"),
        _paper("TabAbax", "2611.00562"),
        _paper("TabDPT", "2410.18164"),
        _paper("TabFM", "2609.37959"),
        _paper("TabICLv2", "2602.11139"),
        _paper("TabM", "2410.24210"),
        _paper("TabNet", "1908.07442"),
        _paper("TabPack", "2607.05380"),
        _paper("TabPFNv2", "2207.01848"),
        _paper("TabPFN-2.5", "2511.08667"),
        _paper("TabPFN-2.6", "2511.08667"),
        _paper("TabPFN-3", "2605.13986"),
        _paper("TabPFN-3.5", "2609.17895"),
        _paper("TabPFN-3.5-Fast", "2609.17895"),
        _external(
            "TabPFN-4", "https://priorlabs.ai/blog-posts/tabpfn-4", is_open=False
        ),
        _external(
            "TabPFN-4-Plus", "https://priorlabs.ai/blog-posts/tabpfn-4", is_open=False
        ),
        _external("TabPOINT", "https://github.com/rgklab/tabpoint"),
        _paper("TabR", "2307.14338"),
        _external(
            "TabSil 1.5",
            "https://github.com/Aiden-Jeon/tabsil/blob/main/docs/tabsil-1-5-report.pdf",
        ),
        _paper("TabSTAR", "2505.18125"),
        _paper("TabSTAR-v1.1", "2505.18125"),
        _paper("TabTransformer", "2012.06678"),
        _paper("XGBoost", "1603.02754"),
        _paper("Xiaomi-TabLDM", "2609.03880"),
        _paper("xRFM", "2508.10053"),
    )
}


def _identities(names: Iterable[str], aliases: dict[str, str]):
    """Map upstream keys to reviewed models; ``names`` need no translation."""
    return {name: _MODELS[name] for name in names} | {
        upstream: _MODELS[name] for upstream, name in aliases.items()
    }


TALENT_IDENTITIES = _identities(
    (),
    {
        "RandomForest": "RandomForest",
        "autoint": "AutoInt",
        "catboost": "CatBoost",
        "causilo": "Causilo",
        "causilo_1_5": "Causilo 1.5",
        "causilo_1_5_light": "Causilo 1.5 (Light)",
        "dcn2": "DCNv2",
        "exaone_tabular_v1": "EXAONE-Tabular",
        "excelformer": "ExcelFormer",
        "ftt": "FT-Transformer",
        "grownet": "GrowNet",
        "kumo_tabular_large": "Kumo-Tabular",
        "kumo_tabular_medium": "Kumo-Tabular-Medium",
        "kumo_tabular_small": "Kumo-Tabular-Small",
        "lattice_1_1_small": "Lattice 1.1 Small",
        "lattice_small": "Lattice",
        "lattice_tiny": "Lattice-tiny",
        "lightgbm": "LightGBM",
        "limix_16m": "LimiX-16M",
        "limix_2m": "LimiX-2M",
        "limix_v2": "LimiX-2",
        "mitra_v2": "Mitra-v2",
        "mlp_plr": "MLP-PLR",
        "modernNCA": "ModernNCA",
        "modernNCA_ens_8": "ModernNCA (ensemble)",
        "node": "NODE",
        "realmlp": "RealMLP",
        "resnet": "ResNet (tabular)",
        "snn": "SNN",
        "switchtab": "SwitchTab",
        "tabfm": "TabFM",
        "tabicl_v2": "TabICLv2",
        "tabm": "TabM",
        "tabnet": "TabNet",
        "tabpack": "TabPack",
        "tabpfn_v2": "TabPFNv2",
        "tabpfn_v2_5": "TabPFN-2.5",
        "tabpfn_v2_6": "TabPFN-2.6",
        "tabpfn_v3": "TabPFN-3",
        "tabpfn_v3_5_ens_default": "TabPFN-3.5",
        "tabpoint": "TabPOINT",
        "tabr": "TabR",
        "tabtransformer": "TabTransformer",
        "xgboost": "XGBoost",
        "xiaomi_tabldm": "Xiaomi-TabLDM",
        "xrfm": "xRFM",
    },
)

MULTABENCH_IDENTITIES = _identities(
    (
        "CatBoost",
        "Causilo",
        "Causilo 1.5",
        "ConTextTab",
        "EXAONE-Tabular",
        "Kumo-Tabular",
        "LightGBM",
        "LimiX-2",
        "Mitra-v2",
        "RandomForest",
        "RealMLP",
        "TabDPT",
        "TabFM",
        "TabICLv2",
        "TabM",
        "TabPFN-3",
        "TabPFN-3.5",
        "TabPFN-3.5-Fast",
        "TabPFN-4",
        "TabPOINT",
        "TabSTAR-v1.1",
        "TabSil 1.5",
        "XGBoost",
        "Xiaomi-TabLDM",
    ),
    {
        "Kumo-Tabular-M": "Kumo-Tabular-Medium",
        "Kumo-Tabular-S": "Kumo-Tabular-Small",
        "TabPFN-v2": "TabPFNv2",
        "TabPFN-v2.5": "TabPFN-2.5",
    },
)

STRABLE_IDENTITIES = _identities(
    (
        "CatBoost",
        "Causilo 1.5",
        "ConTextTab",
        "ExtraTrees",
        "FTFM-1",
        "Inpriora",
        "Mambular",
        "Mitra-v2",
        "RealMLP",
        "Seldon",
        "TabAbax",
        "TabFM",
        "TabICLv2",
        "TabM",
        "TabPFN-2.5",
        "TabPFN-3",
        "TabPFN-3.5",
        "TabPFN-4",
        "TabPFN-4-Plus",
        "TabSTAR",
        "TabSil 1.5",
        "XGBoost",
        "Xiaomi-TabLDM",
    ),
    {
        "Causilo 1.0": "Causilo",
        "EXAONE Tabular": "EXAONE-Tabular",
        "Kumo Tabular": "Kumo-Tabular",
        "Kumo Tabular (medium)": "Kumo-Tabular-Medium",
        "Kumo Tabular (small)": "Kumo-Tabular-Small",
        "RefineICL-2 (native)": "RefineICL-2",
        "Seldon-mini": "Seldon-Mini",
    },
)


def _number(raw: Any, what: str) -> float:
    if isinstance(raw, bool):
        raise TypeError(f"{what} is not a number: {raw!r}")
    value = float(raw)
    if not isfinite(value):
        raise ValueError(f"{what} is not finite: {raw!r}")
    return value


def _elo(raw: Any, what: str) -> float:
    value = _number(raw, what)
    if not 0 < value < 10_000:
        raise ValueError(f"{what} is out of bounds: {raw!r}")
    return round(value, 1)


def parse_talent(views_text: str, models_text: str) -> list[LeaderboardEntry]:
    """Read the overall TALENT-300 Elo view; skip models with missing datasets."""
    names = {
        model["id"]: model["display_name"]
        for model in json.loads(models_text)["models"]
    }
    views = [
        view
        for view in json.loads(views_text)["views"]
        if (view["benchmark_id"], view["task"], view["metric_id"])
        == (TALENT_BENCHMARK_ID, "all", "elo")
    ]
    if len(views) != 1:
        raise ValueError(f"TALENT publishes {len(views)} overall Elo views; expected 1")
    view = views[0]
    if view["dataset_count"] != TALENT_DATASETS:
        raise ValueError(
            f"TALENT covers {view['dataset_count']} datasets; "
            f"expected {TALENT_DATASETS}"
        )
    check_entry_count(view["records"], "TALENT", 30, 300)
    entries = []
    for record in view["records"]:
        model_id = record["model_id"]
        if record["evaluated_datasets"] != TALENT_DATASETS:
            continue
        elo = _elo(record["value"], f"TALENT Elo for {model_id}")
        entries.append(
            LeaderboardEntry(
                names[model_id],
                elo,
                f"Elo {elo:g} over {TALENT_DATASETS} datasets",
                upstream_id=model_id,
            )
        )
    return entries


def _best_pipelines(entries: Iterable[LeaderboardEntry]) -> list[LeaderboardEntry]:
    """Keep each model's highest-scoring pipeline; the first one wins a tie."""
    best: dict[str, LeaderboardEntry] = {}
    for entry in entries:
        if entry.name not in best or entry.value > best[entry.name].value:
            best[entry.name] = entry
    return list(best.values())


def parse_multabench(
    leaderboards_text: str, models_text: str
) -> dict[str, list[LeaderboardEntry]]:
    """Read the default (core datasets, all tasks) board of each modality."""
    labs = {
        row["model"]: link_owner(row["link"]) or row["developer"]
        for row in csv.DictReader(StringIO(models_text))
    }
    rows = list(csv.DictReader(StringIO(leaderboards_text)))
    boards = {}
    for modality, slug in MULTABENCH_SLUGS.items():
        pipelines = [
            row
            for row in rows
            if (row["tier"], row["task"], row["modality"]) == ("core", "all", modality)
        ]
        check_entry_count(pipelines, f"MulTaBench {modality}", 50, 1000)
        entries = []
        for row in pipelines:
            if int(row["datasets"]) != MULTABENCH_DATASETS:
                continue
            elo = _elo(row["elo"], f"MulTaBench Elo for {row['entry']}")
            entries.append(
                LeaderboardEntry(
                    row["model"],
                    elo,
                    f"Elo {elo:g} as {row['entry']}, the model's best {modality} "
                    f"encoder setup, over {MULTABENCH_DATASETS} datasets",
                    lab=labs[row["model"]],
                )
            )
        boards[slug] = _best_pipelines(entries)
    return boards


def parse_strable(text: str) -> list[LeaderboardEntry]:
    """Read the default (both tasks, median score) board; skip partial runs.

    A pipeline's ``both`` view is ``[median score, time, fold rows, expected fold
    rows, mean score]``, or null when it ran on one task family only.
    """
    data = json.loads(text)
    pipelines = data["pipelines"]
    check_entry_count(pipelines, "STRABLE", 50, 1000)
    entries = []
    for pipeline in pipelines:
        if pipeline["both"] is None:
            continue
        median, _, folds, expected, _ = pipeline["both"]
        if expected != STRABLE_FOLDS:
            raise ValueError(f"STRABLE expects {expected} folds; not {STRABLE_FOLDS}")
        if folds != expected:
            continue
        name = pipeline["lrn"]
        score = _number(median, f"STRABLE score for {pipeline['id']}")
        if score > 1:
            raise ValueError(f"STRABLE score is out of bounds for {pipeline['id']}")
        encoder = pipeline["enc"] or "end-to-end, no separate encoder"
        entries.append(
            LeaderboardEntry(
                name,
                score,
                f"median score {score:g} with its best string encoder "
                f"({encoder}; {pipeline['variant']} hyperparameters), board "
                f"{data['version']}",
            )
        )
    return _best_pipelines(entries)


TALENT_BOARD = LiveLeaderboard(
    source="TALENT",
    provider="talent",
    url=TALENT_URL,
    task_slug=TASK_SLUG,
    dataset_slug="talent",
    metric="Elo",
    identities=TALENT_IDENTITIES,
    min_selected=30,
    excluded={
        "dummy": "trivial baseline",
        "knn": "generic baseline without an introducing paper",
        "mlp": "generic baseline without an introducing paper",
        "svm": "generic baseline without an introducing paper",
    },
    protocol=(
        "Overall TALENT-300 view: Bradley-Terry Elo from accuracy (classification) "
        "and RMSE (regression), all datasets weighted equally."
    ),
    adopt_unmanaged=False,
)

MULTABENCH_BOARDS = {
    modality: LiveLeaderboard(
        source=f"MulTaBench {modality.capitalize()}",
        provider="multabench",
        url=MULTABENCH_URL,
        task_slug=TASK_SLUG,
        dataset_slug=slug,
        metric="Elo",
        identities=MULTABENCH_IDENTITIES,
        min_selected=18,
        protocol=(
            f"Default view: the 20 core {modality} datasets, classification and "
            "regression. Models may use different encoders."
        ),
        adopt_unmanaged=False,
    )
    for modality, slug in MULTABENCH_SLUGS.items()
}

STRABLE_BOARD = LiveLeaderboard(
    source="STRABLE",
    provider="strable",
    url=STRABLE_URL,
    task_slug=TASK_SLUG,
    dataset_slug="strable",
    metric="Median Score",
    identities=STRABLE_IDENTITIES,
    min_selected=18,
    excluded={"Ridge": "generic baseline without an introducing paper"},
    protocol=(
        "Median over 108 tables x 3 folds of R2 (regression) and ROC AUC "
        "(classification); complete runs only. Models may use different encoders."
    ),
    adopt_unmanaged=False,
)

BOARDS = (TALENT_BOARD, *MULTABENCH_BOARDS.values(), STRABLE_BOARD)

Published = list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]


def fetch_talent(client: httpx.Client | None = None) -> Published:
    views = fetch_text(f"{TALENT_DATA_URL}/views.json", client)
    models = fetch_text(f"{TALENT_DATA_URL}/models.json", client)
    return [(TALENT_BOARD, parse_talent(views, models))]


def fetch_multabench(client: httpx.Client | None = None) -> Published:
    leaderboards = fetch_text(f"{MULTABENCH_DATA_URL}/leaderboards.csv", client)
    models = fetch_text(f"{MULTABENCH_DATA_URL}/models.csv", client)
    lanes = parse_multabench(leaderboards, models)
    return [(board, lanes[board.dataset_slug]) for board in MULTABENCH_BOARDS.values()]


def fetch_strable(client: httpx.Client | None = None) -> Published:
    return [(STRABLE_BOARD, parse_strable(fetch_text(STRABLE_DATA_URL, client)))]
