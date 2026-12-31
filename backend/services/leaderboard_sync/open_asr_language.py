"""Synchronize the Open ASR Leaderboard's per-language views into boards.

The Space's multilingual tab (deeplinked as `?languages=<code>`) ranks models
by one language's average WER across that language's datasets. Each language
gets its own benchmark next to the English `open-asr-leaderboard` board.

A model is published only when it has a paper on arXiv or a technical report.
Its paper comes from the English board's live row, the reviewed arXiv map, or
the shared leaderboard model matcher, in that order.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import Any

from gradio_client import Client

from backend.services.leaderboard_sync.open_asr import (
    DATASET_SLUG,
    SHOWN_MODEL_GROUPS,
    SPACE_APP_URL,
    OpenAsrEntry,
    _number,
    model_cell,
)

MULTILINGUAL_TABLE_API = "/_render_multilingual_combined"
LANGUAGE_MODEL_GROUPS = [*SHOWN_MODEL_GROUPS, "Show single language models"]
RTFX_COLUMN = "RTFx ⬆️️"
ERROR_RATE_COLUMNS = ("Average ER ⬇️", "Average WER ⬇️")
LANGUAGE_BOARDS = {
    "🇩🇪 German": "de",
    "🇫🇷 French": "fr",
    "🇮🇹 Italian": "it",
    "🇪🇸 Spanish": "es",
    "🇵🇹 Portuguese": "pt",
    "🇮🇳 Hindi": "hi",
    "🇳🇱 Dutch": "nl",
    "🇦🇲 Armenian": "hy",
}
SPACE_CHOICES = {"🇫🇷 French": "🇫🇷 French*"}
MIN_EXPECTED_ENTRIES = 3
MAX_EXPECTED_ENTRIES = 150

_MODEL_LINK_RE = re.compile(
    r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_TAG_RE = re.compile(r"<[^>]+>")
_HF_PREFIX = "https://huggingface.co/"


def language_name(label: str) -> str:
    """`🇮🇳 Hindi` -> `Hindi`."""
    return label.split(" ", 1)[1]


def language_dataset_slug(label: str) -> str:
    """`🇮🇳 Hindi` -> `open-asr-leaderboard-hindi`."""
    return f"{DATASET_SLUG}-{language_name(label).casefold()}"


def parse_language_table(payload: Any, *, label: str) -> list[OpenAsrEntry]:
    """Validate one language's ranked table before it can affect rows."""
    if isinstance(payload, dict) and isinstance(payload.get("value"), dict):
        payload = payload["value"]
    if not isinstance(payload, dict):
        raise TypeError("Open ASR language response must be a dataframe object")
    headers = payload.get("headers")
    rows = payload.get("data")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise TypeError("Open ASR language response must contain headers and data")
    error_column = next((name for name in ERROR_RATE_COLUMNS if name in headers), None)
    required = {"Rank", "Model", RTFX_COLUMN, label}
    if error_column is None or not required.issubset(headers):
        raise ValueError(f"Open ASR {label} response is missing required columns")
    if not MIN_EXPECTED_ENTRIES <= len(rows) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"Open ASR {label} returned {len(rows)} rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )
    indexes = {name: headers.index(name) for name in required | {error_column}}
    entries: list[OpenAsrEntry] = []
    names: set[str] = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != len(headers):
            raise ValueError(f"Open ASR {label} response contains a malformed row")
        link = _MODEL_LINK_RE.fullmatch(model_cell(row[indexes["Model"]]))
        if link is None:
            raise ValueError(f"Open ASR {label} row has an invalid model link")
        model_id = html.unescape(_TAG_RE.sub("", link.group(2))).strip()
        if not model_id or len(model_id) > 255 or "/" not in model_id:
            raise ValueError(f"Open ASR {label} row has an invalid model identifier")
        rank = int(_number(row[indexes["Rank"]]))
        wer = _number(row[indexes[error_column]])
        rtfx = _number(row[indexes[RTFX_COLUMN]], optional=True)
        if (
            rank < 1
            or wer is None
            or not 0 <= wer <= 100
            or (rtfx is not None and rtfx <= 0)
        ):
            raise ValueError(f"Open ASR {label} row is out of bounds for {model_id}")
        if model_id.casefold() in names:
            raise ValueError(f"Open ASR {label} response lists {model_id} twice")
        names.add(model_id.casefold())
        entries.append(
            OpenAsrEntry(
                model_id=model_id,
                rank=rank,
                wer=wer,
                rtfx=rtfx,
                is_open=html.unescape(link.group(1)).startswith(_HF_PREFIX),
            )
        )
    ranks = sorted(entry.rank for entry in entries)
    if ranks != list(range(1, len(entries) + 1)):
        raise ValueError(f"Open ASR {label} ranks must be contiguous from one")
    return sorted(entries, key=lambda entry: entry.rank)


def fetch_open_asr_language_leaderboards(
    client_factory: Callable[..., Any] = Client,
) -> dict[str, list[OpenAsrEntry]]:
    """Fetch each language's average view, the Space's default breakdown."""
    client = client_factory(SPACE_APP_URL, verbose=False)
    leaderboards: dict[str, list[OpenAsrEntry]] = {}
    for label in LANGUAGE_BOARDS:
        choice = SPACE_CHOICES.get(label, label)
        payload = client.predict(
            version_id="latest",
            search_query="",
            show_proprietary=LANGUAGE_MODEL_GROUPS,
            selected=[choice, RTFX_COLUMN],
            api_name=MULTILINGUAL_TABLE_API,
        )
        leaderboards[language_dataset_slug(label)] = parse_language_table(
            payload, label=choice
        )
    return leaderboards
