"""Synchronize the living Open ASR Leaderboard into evaluation rows."""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from gradio_client import Client


SPACE_APP_URL = "https://hf-audio-open-asr-leaderboard.hf.space"
SPACE_SOURCE_URL = "https://huggingface.co/spaces/hf-audio/open_asr_leaderboard"
DATASET_SLUG = "open-asr-leaderboard"
TASK_SLUG = "automatic-speech-recognition"
WER_METRIC = "WER"
RTFX_METRIC = "RTFx"
MIN_EXPECTED_ENTRIES = 40
MAX_EXPECTED_ENTRIES = 150

MAIN_TABLE_API = "/_update_grouped_table"
SHOWN_MODEL_GROUPS = ["Show proprietary (API) models", "Show (known) ensemble models"]
LICENSE_COLUMN = "License"


def _leaderboard_value(payload: Any) -> Any:
    """Accept the current Gradio component-update response shape."""
    if isinstance(payload, (list, tuple)) and payload:
        payload = payload[0]
    if isinstance(payload, dict):
        value = payload.get("value")
        if isinstance(value, dict) and "headers" in value and "data" in value:
            return value
    return payload


MODEL_PAPER_ARXIV_IDS: dict[str, str] = {
    "distil-whisper/distil-large-v3.5": "2311.00430",
    "efficient-speech/lite-whisper-large-v3-acc": "2502.20583",
    "espnet/owsm_ctc_v3.1_1B": "2401.16658",
    "espnet/owsm_ctc_v3.2_ft_1B": "2401.16658",
    "espnet/owsm_ctc_v4_1B": "2506.00338",
    "facebook/hubert-large-ls960-ft": "2106.07447",
    "facebook/mms-1b-all": "2305.13516",
    "facebook/wav2vec2-large-960h-lv60-self": "2006.11477",
    "FunAudioLLM/Fun-ASR-Nano-2512-hf": "2509.12508",
    "ibm-granite/granite-4.0-1b-speech": "2505.08699",
    "ibm-granite/granite-speech-3.3-2b": "2505.08699",
    "ibm-granite/granite-speech-3.3-8b": "2505.08699",
    "ibm-granite/granite-speech-4.1-2b": "2505.08699",
    "ibm-granite/granite-speech-4.1-2b-nar": "2505.08699",
    "ibm-granite/granite-speech-5.0-470m-turboctc-nc": "2609.20104",
    "kyutai/stt-2.6b-en": "2410.00037",
    "microsoft/Phi-4-multimodal-instruct": "2503.01743",
    "microsoft/VibeVoice-ASR-HF": "2601.18184",
    "mistralai/Voxtral-Mini-3B-2507": "2507.13264",
    "mistralai/Voxtral-Mini-4B-Realtime-2602": "2602.11298",
    "mistralai/Voxtral-Small-24B-2507": "2507.13264",
    "nvidia/canary-180m-flash": "2503.05931",
    "nvidia/canary-1b-flash": "2503.05931",
    "nvidia/canary-1b-v2": "2509.14128",
    "nvidia/canary-qwen-2.5b": "2503.05931",
    "nvidia/nemotron-3.5-asr-streaming-0.6b": "2312.17279",
    "nvidia/nemotron-speech-streaming-en-0.6b": "2312.17279",
    "nvidia/parakeet-ctc-0.6b": "2305.05084",
    "nvidia/parakeet-ctc-1.1b": "2305.05084",
    "nvidia/parakeet-rnnt-0.6b": "2305.05084",
    "nvidia/parakeet-rnnt-1.1b": "2305.05084",
    "nvidia/parakeet-tdt-0.6b-v2": "2304.06795",
    "nvidia/parakeet-tdt-0.6b-v3": "2509.14128",
    "nvidia/parakeet-tdt-1.1b": "2304.06795",
    "nvidia/parakeet-tdt_ctc-110m": "2304.06795",
    "nyrahealth/CrisperWhisper": "2408.16589",
    "OpenMOSS-Team/MOSS-Transcribe-Diarize": "2601.01554",
    "openai/whisper-large-v3": "2212.04356",
    "openai/whisper-large-v3-turbo": "2212.04356",
    "Qwen/Qwen3-ASR-0.6B": "2601.21337",
    "Qwen/Qwen3-ASR-0.6B-hf": "2601.21337",
    "Qwen/Qwen3-ASR-1.7B": "2601.21337",
    "Qwen/Qwen3-ASR-1.7B-hf": "2601.21337",
    "sophea/asr-k1": "2609.13498",
    "sophea/asr-k1 (preview)": "2609.13498",
    "soundsgoodai/Zipformer-cr-ctc-transducer-XL-290M": "2410.05101",
    "soundsgoodai/Zipformer-transducer-XL-290M": "2310.11230",
    "speechbrain/asr-conformer-largescaleasr": "2106.04624",
    "usefulsensors/moonshine-streaming-medium": "2602.12241",
    "usefulsensors/moonshine-streaming-small": "2602.12241",
    "usefulsensors/moonshine-streaming-tiny": "2602.12241",
    "usefulsensors/moonshine-tiny": "2410.15608",
}

MODEL_DISPLAY_NAMES: dict[str, str] = {
    "sophea/asr-k1 (preview)": "Sophea ASR K1 (preview)",
    "sophea/asr-k1": "Sophea ASR K1",
}

_TAG_RE = re.compile(r"<[^>]+>")
_BADGE_RE = re.compile(r"\s*<span\b[^>]*>[^<]*</span>", re.IGNORECASE)


def model_cell(value: Any) -> str:
    """The model cell without trailing display badges."""
    return _BADGE_RE.sub("", str(value)).strip()


_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?")
_RUNTIME_SUFFIX_RE = re.compile(r"\s+\([^()]*\)$")
_HF_SUFFIX_RE = re.compile(r"-hf$", re.IGNORECASE)
_MODEL_TOKEN_RE = re.compile(r"[a-z][a-z0-9]*")
_MODEL_SIZE_RE = re.compile(r"(?<![a-z0-9])\d+(?:\.\d+)?[bm](?![a-z0-9])")
_MODEL_VERSION_RE = re.compile(r"(?<![a-z0-9])v\d+(?:\.\d+)*(?![a-z0-9])")
_GENERIC_MODEL_TOKENS = {
    "asr",
    "audio",
    "base",
    "batch",
    "ctc",
    "english",
    "en",
    "fast",
    "flash",
    "hf",
    "instruct",
    "large",
    "llm",
    "medium",
    "model",
    "multilingual",
    "preview",
    "realtime",
    "rnnt",
    "small",
    "speech",
    "streaming",
    "stt",
    "tdt",
    "tiny",
    "transcribe",
    "transducer",
}


@dataclass(frozen=True)
class OpenAsrEntry:
    model_id: str
    rank: int
    wer: float
    rtfx: float | None
    is_open: bool


def _number(value: Any, *, optional: bool = False) -> float | None:
    if value is None or str(value).strip().upper() == "NA":
        if optional:
            return None
        raise ValueError("required numeric leaderboard value is missing")
    match = _NUMBER_RE.match(str(value).strip())
    if match is None:
        raise ValueError(f"invalid numeric leaderboard value: {value!r}")
    return float(match.group())


def _model_identity_matches_paper(
    model_id: str, paper_title: str, paper_abstract: str | None
) -> bool:
    """Require a distinctive model token and every explicit size/version marker."""
    model_name = model_id.rsplit("/", 1)[-1].casefold()
    paper_text = f"{paper_title}\n{paper_abstract or ''}".casefold()
    distinctive_tokens = [
        token
        for token in _MODEL_TOKEN_RE.findall(model_name)
        if token not in _GENERIC_MODEL_TOKENS
        and not _MODEL_SIZE_RE.fullmatch(token)
        and not _MODEL_VERSION_RE.fullmatch(token)
        and len(token) >= 3
    ]
    if not distinctive_tokens:
        return False
    family_token = distinctive_tokens[0]
    if (
        re.search(rf"(?<![a-z0-9]){re.escape(family_token)}(?![a-z0-9])", paper_text)
        is None
    ):
        return False
    markers = _MODEL_SIZE_RE.findall(model_name) + _MODEL_VERSION_RE.findall(model_name)
    return all(
        re.search(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", paper_text)
        is not None
        for marker in markers
    )


def hub_model_id(model_id: str) -> str:
    """Strip an upstream runtime suffix to recover the Hub repository id."""
    return _RUNTIME_SUFFIX_RE.sub("", model_id)


def display_model_names(entries: list[OpenAsrEntry]) -> dict[str, str]:
    """Name rows like other evaluations: "Qwen3-ASR-1.7B", not "Qwen/...-hf"."""
    derived: dict[str, str] = {}
    for entry in entries:
        name = MODEL_DISPLAY_NAMES.get(entry.model_id)
        if name is None:
            hub_id = hub_model_id(entry.model_id)
            name = _HF_SUFFIX_RE.sub("", hub_id.split("/", 1)[1])
            name += entry.model_id[len(hub_id) :]
        derived[entry.model_id] = name
    counts: dict[str, int] = {}
    for name in derived.values():
        counts[name.casefold()] = counts.get(name.casefold(), 0) + 1
    return {
        model_id: name if counts[name.casefold()] == 1 else model_id
        for model_id, name in derived.items()
    }


def best_runtime_variants(
    entries: list[OpenAsrEntry],
) -> tuple[list[OpenAsrEntry], list[str]]:
    """Keep one entry per Hub model: the runtime variant with the lowest WER.

    Upstream lists a checkpoint again per inference runtime or decoding mode,
    e.g. "nvidia/parakeet-tdt-0.6b-v2 (fast-gpu-asr)". Returns the kept
    entries and the dropped variant ids.
    """
    best: dict[str, OpenAsrEntry] = {}
    for entry in entries:
        key = hub_model_id(entry.model_id).casefold()
        if key not in best or (entry.wer, entry.rank) < (best[key].wer, best[key].rank):
            best[key] = entry
    kept = list(best.values())
    kept_ids = {entry.model_id for entry in kept}
    dropped = [entry.model_id for entry in entries if entry.model_id not in kept_ids]
    return sorted(kept, key=lambda entry: entry.rank), dropped


def _safetensors_total(model_info: Any) -> int | None:
    safetensors = getattr(model_info, "safetensors", None)
    if isinstance(safetensors, dict):
        total = safetensors.get("total")
    else:
        total = getattr(safetensors, "total", None)
    return int(total) if isinstance(total, int) and total >= 0 else None


def parse_open_asr_leaderboard(payload: Any) -> list[OpenAsrEntry]:
    """Validate the public Space table before it can affect persisted rows."""
    if not isinstance(payload, dict):
        raise TypeError("Open ASR response must be a dataframe object")
    headers = payload.get("headers")
    rows = payload.get("data")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise TypeError("Open ASR response must contain headers and data lists")
    required = {"Rank", "model", "Average WER ⬇️", "RTFx ⬆️️", LICENSE_COLUMN}
    if not required.issubset(headers):
        raise ValueError("Open ASR response is missing required columns")
    if not MIN_EXPECTED_ENTRIES <= len(rows) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"Open ASR returned {len(rows)} rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )

    indexes = {name: headers.index(name) for name in required}
    entries: list[OpenAsrEntry] = []
    names: set[str] = set()
    ranks: set[int] = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != len(headers):
            raise ValueError("Open ASR response contains a malformed row")
        model_id = html.unescape(_TAG_RE.sub("", model_cell(row[indexes["model"]])))
        model_id = model_id.strip()
        rank_value = _number(row[indexes["Rank"]])
        wer = _number(row[indexes["Average WER ⬇️"]])
        rtfx = _number(row[indexes["RTFx ⬆️️"]], optional=True)
        license_name = str(row[indexes[LICENSE_COLUMN]]).strip()
        rank = int(rank_value) if rank_value is not None else 0
        if not model_id or len(model_id) > 255 or "/" not in model_id:
            raise ValueError("Open ASR row has an invalid model identifier")
        if rank in ranks or model_id.casefold() in names:
            raise ValueError("Open ASR response contains duplicate models or ranks")
        if (
            rank < 1
            or wer is None
            or not 0 < wer < 100
            or (rtfx is not None and rtfx <= 0)
        ):
            raise ValueError(f"Open ASR row is outside accepted bounds for {model_id}")
        ranks.add(rank)
        names.add(model_id.casefold())
        entries.append(
            OpenAsrEntry(
                model_id=model_id,
                rank=rank,
                wer=wer,
                rtfx=rtfx,
                is_open=license_name.casefold() != "proprietary",
            )
        )
    if ranks != set(range(1, len(entries) + 1)):
        raise ValueError("Open ASR ranks must be contiguous and start at one")
    return sorted(entries, key=lambda entry: entry.rank)


def default_table_inputs(client: Any) -> dict[str, Any]:
    """Return the Space's default table inputs with the License column shown.

    Average WER covers only the selected dataset columns, so a pinned list
    drifts from the public default whenever the Space changes it (on
    2026-11-02 it dropped LibriSpeech and every synced WER read ~0.7 low).
    """
    endpoint = client.view_api(return_format="dict", print_info=False)[
        "named_endpoints"
    ][MAIN_TABLE_API]
    defaults = {
        parameter["parameter_name"]: parameter["parameter_default"]
        for parameter in endpoint["parameters"]
    }
    for name in ("wer", "metadata"):
        columns = defaults.get(name)
        if not isinstance(columns, list) or not all(
            isinstance(column, str) for column in columns
        ):
            raise TypeError(f"Open ASR default {name} columns must be a list of names")
    if LICENSE_COLUMN not in defaults["metadata"]:
        defaults["metadata"] = [*defaults["metadata"], LICENSE_COLUMN]
    return defaults


def fetch_open_asr_leaderboard(
    client_factory: Callable[..., Any] = Client,
) -> list[OpenAsrEntry]:
    """Fetch the Space's exact default English leaderboard table."""
    client = client_factory(SPACE_APP_URL, verbose=False)
    inputs = {
        **default_table_inputs(client),
        "version_id": "latest",
        "search": "",
        "types": SHOWN_MODEL_GROUPS,
        "llm": False,
        "by_entity": False,
    }
    payload = client.predict(**inputs, api_name=MAIN_TABLE_API)
    return parse_open_asr_leaderboard(_leaderboard_value(payload))
