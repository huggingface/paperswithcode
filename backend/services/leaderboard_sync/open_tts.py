"""Synchronize the living Open TTS Leaderboard into evaluation rows."""

from __future__ import annotations

import html
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from gradio_client import Client

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

SPACE_APP_URL = "https://hf-audio-open-tts-leaderboard.hf.space"
SPACE_SOURCE_URL = "https://huggingface.co/spaces/hf-audio/open_tts_leaderboard"
DEFAULT_LANGUAGE = "🇬🇧 English"
DEFAULT_DATASETS = ["Seed-TTS", "CV3-Eval", "MiniMax"]
CORE_LANGUAGES = (
    "🇬🇧 English",
    "🇨🇳 Chinese",
    "🇫🇷 French",
    "🇪🇸 Spanish",
    "🇩🇪 German",
    "🇮🇹 Italian",
    "🇯🇵 Japanese",
    "🇰🇷 Korean",
    "🇷🇺 Russian",
)
LANGUAGE_BOARDS = {
    "🇨🇳 Chinese": "zh",
    "🇫🇷 French": "fr",
    "🇪🇸 Spanish": "es",
    "🇩🇪 German": "de",
    "🇮🇹 Italian": "it",
    "🇯🇵 Japanese": "ja",
    "🇰🇷 Korean": "ko",
    "🇷🇺 Russian": "ru",
    "🇵🇹 Portuguese": "pt",
    "🇳🇱 Dutch": "nl",
    "🇵🇱 Polish": "pl",
    "🇨🇿 Czech": "cs",
    "🇷🇴 Romanian": "ro",
    "🇬🇷 Greek": "el",
    "🇫🇮 Finnish": "fi",
    "🇹🇷 Turkish": "tr",
    "🇸🇦 Arabic": "ar",
    "🇮🇳 Hindi": "hi",
    "🇮🇩 Indonesian": "id",
    "🇹🇭 Thai": "th",
    "🇻🇳 Vietnamese": "vi",
}
MIN_EXPECTED_ENTRIES = 15
MIN_EXPECTED_ALL_LANGUAGE_ENTRIES = 5
MIN_EXPECTED_LANGUAGE_ENTRIES = 3
MAX_EXPECTED_ENTRIES = 100
DATASET_SLUG = "open-tts-leaderboard"
ALL_LANGUAGE_DATASET_SLUG = "open-tts-leaderboard-all-languages"
TASK_SLUG = "text-to-speech"
WER_METRIC = "WER"
RTFX_METRIC = "RTFx"
ERROR_RATE_COLUMN = "Average ER ⬇️"
RTFX_COLUMN = "Average RTFx ⬆️"
HF_URL = "https://huggingface.co/"
MIN_SELECTED = {DATASET_SLUG: 5}
DATASET_LABEL = "Seed-TTS, CV3-Eval, and MiniMax Multilingual"


def language_name(label: str) -> str:
    """`🇮🇳 Hindi` -> `Hindi`."""
    return label.split(" ", 1)[1]


def language_dataset_slug(label: str) -> str:
    """`🇮🇳 Hindi` -> `open-tts-leaderboard-hindi`."""
    return f"{DATASET_SLUG}-{language_name(label).casefold()}"


METHODOLOGY_BY_DATASET = {
    DATASET_SLUG: f"English macro-average across {DATASET_LABEL}",
    ALL_LANGUAGE_DATASET_SLUG: (
        f"Macro-average across the {len(CORE_LANGUAGES)} Seed-TTS and CV3-Eval "
        f"languages on {DATASET_LABEL}"
    ),
    **{
        language_dataset_slug(label): (
            f"{language_name(label)} macro-average across the {DATASET_LABEL} "
            "sets that cover it"
        )
        for label in LANGUAGE_BOARDS
    },
}

_MODEL_LINK_RE = re.compile(
    r'<a\b[^>]*\bhref=["\']https://huggingface\.co/([^"\'?#]+)["\'][^>]*>(.*?)</a>'
    r"(?:\s*<span\b[^>]*>[^<]*</span>)*"
    r"(?:\s*<sup>[^<]*</sup>)?",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")


def display_model_name(model_name: str) -> str:
    """Drop the Hub organization: `org/Model-1B` is shown as `Model-1B`."""
    head, sep, tail = model_name.partition(" ")
    if head.count("/") == 1 and all(head.split("/")):
        head = head.split("/", 1)[1]
    return f"{head}{sep}{tail}"


MODEL_PAPER_IDENTITIES: dict[str, ModelIdentity] = {
    "microsoft/VibeVoice-Realtime-0.5B": ModelIdentity(
        "VibeVoice Realtime 0.5B", arxiv_id="2508.19205", is_open=True
    ),
    "fishaudio/s2-pro": ModelIdentity(
        "Fish Audio S2 Pro", arxiv_id="2603.08823", is_open=True
    ),
    "k2-fsa/OmniVoice": ModelIdentity("OmniVoice", arxiv_id="2604.00688", is_open=True),
    "kyutai/pocket-tts": ModelIdentity(
        "Pocket TTS", arxiv_id="2509.06926", is_open=True
    ),
    "FunAudioLLM/Fun-CosyVoice3-0.5B-2512": ModelIdentity(
        "CosyVoice 3 0.5B (RL)", arxiv_id="2505.17589", is_open=True
    ),
    "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice": ModelIdentity(
        "Qwen3-TTS 1.7B (CustomVoice)", arxiv_id="2601.15621", is_open=True
    ),
    "facebook/seamless-m4t-v2-large": ModelIdentity(
        "SeamlessM4T v2 Large", arxiv_id="2312.05187", is_open=True
    ),
    "microsoft/speecht5_tts": ModelIdentity(
        "SpeechT5", arxiv_id="2110.07205", is_open=True
    ),
    "OpenMOSS-Team/MOSS-TTS": ModelIdentity(
        "MOSS-TTS", arxiv_id="2603.18090", is_open=True
    ),
    "Qwen/Qwen3-Omni-30B-A3B-Instruct": ModelIdentity(
        "Qwen3-Omni 30B-A3B", arxiv_id="2509.17765", is_open=True
    ),
    "mistralai/Voxtral-4B-TTS-2603": ModelIdentity(
        "Voxtral 4B TTS", arxiv_id="2603.25551", is_open=True
    ),
}


@dataclass(frozen=True)
class OpenTtsEntry:
    model_id: str
    model_name: str
    rank: int
    wer: float
    rtfx: float
    is_open: bool


def _number(value: Any, *, field: str, model_id: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"Open TTS {field} is invalid for {model_id}")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Open TTS {field} is invalid for {model_id}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"Open TTS {field} is invalid for {model_id}")
    return parsed


def _table_value(payload: Any, *, languages: list[str]) -> Any:
    if not isinstance(payload, (list, tuple)) or len(payload) < 10:
        raise TypeError("Open TTS response is missing default filter echoes")
    echoed = []
    for index in (3, 4, 5, 6, 7, 8):
        update = payload[index]
        if not isinstance(update, dict) or "value" not in update:
            raise TypeError("Open TTS response is missing default filter echoes")
        echoed.append(update["value"])
    expected = [
        languages,
        DEFAULT_DATASETS,
        False,
        languages,
        DEFAULT_DATASETS,
        False,
    ]
    if echoed != expected:
        raise ValueError("Open TTS did not echo the requested default filters")
    table_update = payload[9]
    table = table_update.get("value") if isinstance(table_update, dict) else None
    if not isinstance(table, dict) or "headers" not in table or "data" not in table:
        raise TypeError("Open TTS response does not contain the default dataframe")
    return table


def _default_table_value(payload: Any) -> Any:
    return _table_value(payload, languages=[DEFAULT_LANGUAGE])


def _available_languages(payload: Any) -> list[str]:
    if not isinstance(payload, (list, tuple)) or len(payload) < 4:
        raise TypeError("Open TTS response is missing language choices")
    update = payload[3]
    choices = update.get("choices") if isinstance(update, dict) else None
    if not isinstance(choices, list):
        raise TypeError("Open TTS response is missing language choices")
    languages: list[str] = []
    for choice in choices:
        if (
            not isinstance(choice, (list, tuple))
            or len(choice) != 2
            or not isinstance(choice[1], str)
            or not choice[1]
        ):
            raise TypeError("Open TTS response contains invalid language choices")
        languages.append(choice[1])
    if len(languages) != len(set(languages)) or not {
        *CORE_LANGUAGES,
        *LANGUAGE_BOARDS,
    }.issubset(languages):
        raise ValueError("Open TTS response is missing expected language choices")
    return languages


def parse_open_tts_leaderboard(
    payload: Any, *, min_ranked_entries: int = MIN_EXPECTED_ENTRIES
) -> list[OpenTtsEntry]:
    """Validate the public default table before it can affect persisted rows."""
    if not isinstance(payload, dict):
        raise TypeError("Open TTS response must be a dataframe object")
    headers = payload.get("headers")
    rows = payload.get("data")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise TypeError("Open TTS response must contain headers and data lists")
    required = {
        "Rank",
        "Model",
        ERROR_RATE_COLUMN,
        RTFX_COLUMN,
        "License",
    }
    if not required.issubset(headers):
        raise ValueError("Open TTS response is missing required columns")
    if not min_ranked_entries <= len(rows) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"Open TTS returned {len(rows)} rows; expected "
            f"{min_ranked_entries}-{MAX_EXPECTED_ENTRIES}"
        )

    indexes = {name: headers.index(name) for name in required}
    entries_by_model: dict[str, OpenTtsEntry] = {}
    ranks: set[int] = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != len(headers):
            raise ValueError("Open TTS response contains a malformed row")
        if row[indexes["Rank"]] is None:
            continue
        model_cell = str(row[indexes["Model"]])
        link = _MODEL_LINK_RE.fullmatch(model_cell.strip())
        if link is None:
            raise ValueError("Open TTS row has an invalid model link")
        model_id = html.unescape(link.group(1)).strip("/")
        model_name = html.unescape(_TAG_RE.sub("", link.group(2))).strip()
        if model_id.count("/") != 1 or not model_name or len(model_name) > 255:
            raise ValueError("Open TTS row has an invalid model identity")
        rank_value = _number(row[indexes["Rank"]], field="rank", model_id=model_id)
        rank = int(rank_value)
        wer = _number(row[indexes[ERROR_RATE_COLUMN]], field="WER", model_id=model_id)
        rtfx = _number(row[indexes[RTFX_COLUMN]], field="RTFx", model_id=model_id)
        if (
            rank_value != rank
            or rank < 1
            or not 0 <= wer < 100
            or not 0 < rtfx < 1_000_000
        ):
            raise ValueError(f"Open TTS row is outside accepted bounds for {model_id}")
        if rank in ranks:
            raise ValueError("Open TTS response contains duplicate ranks")
        ranks.add(rank)
        license_name = html.unescape(
            _TAG_RE.sub("", str(row[indexes["License"]]))
        ).strip()
        entry = OpenTtsEntry(
            model_id=model_id,
            model_name=model_name,
            rank=rank,
            wer=wer,
            rtfx=rtfx,
            is_open=license_name.casefold() not in {"proprietary", "closed"},
        )
        key = model_id.casefold()
        if key not in entries_by_model or rank < entries_by_model[key].rank:
            entries_by_model[key] = entry
    entries = list(entries_by_model.values())
    if len(ranks) < min_ranked_entries:
        raise ValueError(
            f"Open TTS returned {len(ranks)} ranked rows; expected at least "
            f"{min_ranked_entries}"
        )
    if ranks != set(range(1, len(ranks) + 1)):
        raise ValueError("Open TTS ranks must be contiguous and start at one")
    return sorted(entries, key=lambda entry: entry.rank)


def fetch_open_tts_leaderboard(
    client_factory: Callable[..., Any] = Client,
) -> list[OpenTtsEntry]:
    """Fetch English scores across Seed-TTS and CV3-Eval without cloning."""
    client = client_factory(SPACE_APP_URL, verbose=False)
    payload = client.predict(
        version="latest",
        search="",
        langs=[DEFAULT_LANGUAGE],
        datasets=DEFAULT_DATASETS,
        clone=False,
        api_name="/partial",
    )
    return parse_open_tts_leaderboard(_default_table_value(payload))


def fetch_open_tts_leaderboards(
    client_factory: Callable[..., Any] = Client,
) -> dict[str, list[OpenTtsEntry]]:
    """Fetch the English, core-language, and per-language comparable views."""
    client = client_factory(SPACE_APP_URL, verbose=False)

    def fetch(languages: list[str], min_ranked_entries: int) -> list[OpenTtsEntry]:
        payload = client.predict(
            version="latest",
            search="",
            langs=languages,
            datasets=DEFAULT_DATASETS,
            clone=False,
            api_name="/partial",
        )
        if languages == [DEFAULT_LANGUAGE]:
            _available_languages(payload)
        return parse_open_tts_leaderboard(
            _table_value(payload, languages=languages),
            min_ranked_entries=min_ranked_entries,
        )

    leaderboards = {
        DATASET_SLUG: fetch([DEFAULT_LANGUAGE], MIN_EXPECTED_ENTRIES),
        ALL_LANGUAGE_DATASET_SLUG: fetch(
            list(CORE_LANGUAGES), MIN_EXPECTED_ALL_LANGUAGE_ENTRIES
        ),
    }
    for label in LANGUAGE_BOARDS:
        leaderboards[language_dataset_slug(label)] = fetch(
            [label], MIN_EXPECTED_LANGUAGE_ENTRIES
        )
    return leaderboards


def leaderboard_entries(entries: list[OpenTtsEntry]) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            name=(
                MODEL_PAPER_IDENTITIES[entry.model_id].model_name
                if entry.model_id in MODEL_PAPER_IDENTITIES
                else display_model_name(entry.model_name)
            ),
            value=entry.wer,
            detail=(
                f"upstream rank {entry.rank}, {entry.wer:g} WER and RTFx {entry.rtfx:g}"
            ),
            lab=entry.model_id.split("/", 1)[0],
            upstream_id=entry.model_id,
            match_name=entry.model_name,
            extra_metrics={RTFX_METRIC: entry.rtfx},
            hf_model_url=f"{HF_URL}{entry.model_id}",
        )
        for entry in entries
    ]


def fetch_open_tts(
    _client: Any = None, client_factory: Callable[..., Any] = Client
) -> dict[str, list[LeaderboardEntry]]:
    """Every Open TTS lane; the Space is read through Gradio, not ``_client``."""
    return {
        slug: leaderboard_entries(entries)
        for slug, entries in fetch_open_tts_leaderboards(client_factory).items()
    }


def legacy_model_id(row: Evaluation) -> str | None:
    hf_model_url = row.hf_model_url or ""
    return (
        hf_model_url.removeprefix(HF_URL) if hf_model_url.startswith(HF_URL) else None
    )


BOARDS = tuple(
    LiveLeaderboard(
        source="Open TTS",
        provider="open-tts",
        url=SPACE_SOURCE_URL,
        task_slug=TASK_SLUG,
        dataset_slug=slug,
        metric=WER_METRIC,
        extra_metrics=(RTFX_METRIC,),
        lower_is_better=True,
        paper_backed_only=True,
        identities=MODEL_PAPER_IDENTITIES,
        min_selected=MIN_SELECTED.get(slug, 1),
        adopt_unmanaged=False,
        effort_in_model_name=True,
        legacy_key=legacy_model_id,
        protocol=f"{methodology}, without voice cloning.",
    )
    for slug, methodology in METHODOLOGY_BY_DATASET.items()
)
