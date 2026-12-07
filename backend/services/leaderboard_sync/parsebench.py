"""Synchronize LlamaIndex's living ParseBench and ParseBench-2 leaderboards.

Both boards are CSVs in the run-llama/parsebench repository. Each
``ParseBenchBoard`` names its CSV, benchmark, metrics and reviewed identity map,
and its ``leaderboard`` runs on the shared live leaderboard engine.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from io import StringIO
from math import isfinite

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.model_matching import (
    LeaderboardModel,
    vendor_label_model,
)
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

PARSEBENCH_CSV_URL = (
    "https://raw.githubusercontent.com/run-llama/parsebench/main/leaderboard.csv"
)
PARSEBENCH_SOURCE_URL = "https://parsebench.ai/"
TASK_SLUG = "ocr"
DATASET_SLUG = "parsebench"
PRIMARY_METRIC_NAME = "Overall (ParseBench)"
DIMENSION_METRICS = (
    ("Tables", "Tables"),
    ("Charts", "Charts"),
    ("Content Faithfulness", "Content_Faithfulness"),
    ("Semantic Formatting", "Semantic_Formatting"),
    ("Visual Grounding", "Visual_Grounding"),
)
METRIC_NAMES = (PRIMARY_METRIC_NAME, *(name for name, _ in DIMENSION_METRICS))
REQUIRED_COLUMNS = frozenset(
    {
        "Provider",
        "Category",
        "Overall",
        "Cost_Per_Page",
        "HF_Model_ID",
        *(column for _, column in DIMENSION_METRICS),
    }
)
MIN_EXPECTED_ENTRIES = 40
MAX_EXPECTED_ENTRIES = 400
MIN_REVIEWED_ENTRIES = 30
MODEL_CATEGORY_PREFIX = "VLM"

PARSEBENCH_2_CSV_URL = (
    "https://raw.githubusercontent.com/run-llama/parsebench/main/leaderboard-v2.csv"
)
PARSEBENCH_2_DATASET_SLUG = "parsebench-2"
PARSEBENCH_2_PRIMARY_METRIC_NAME = "Overall (ParseBench-2)"
PARSEBENCH_2_DIMENSION_METRICS = (
    ("Text (ParseBench-2)", "Text"),
    ("Formatting (ParseBench-2)", "Formatting"),
    ("Tables (ParseBench-2)", "Tables"),
    ("Charts (ParseBench-2)", "Charts"),
    ("Visual Grounding (ParseBench-2)", "Visual_Grounding"),
    ("Forms (ParseBench-2)", "Forms"),
)


@dataclass(frozen=True)
class PaperIdentity:
    """A reviewed introducing paper: an arXiv id or an external source URL."""

    arxiv_id: str | None = None
    source_url: str | None = None
    is_open: bool = False

    @property
    def key(self) -> str:
        return self.arxiv_id or self.source_url or ""


def source(source_url: str, *, is_open: bool = False) -> PaperIdentity:
    return PaperIdentity(source_url=source_url, is_open=is_open)


def arxiv(arxiv_id: str, *, is_open: bool = True) -> PaperIdentity:
    return PaperIdentity(arxiv_id=arxiv_id, is_open=is_open)


_FABLE_5_1 = source("https://www.anthropic.com/claude-fable-and-mythos-5-1")
_FABLE_5 = source("https://www.anthropic.com/news/claude-fable-5-mythos-5")
_HAIKU_4_5 = source("https://www.anthropic.com/claude/haiku")
_GPT_5_5 = source("https://openai.com/index/introducing-gpt-5-5/")
_GPT_5_6 = source("https://openai.com/index/gpt-5-6/")
_GPT_5_MINI = source("https://openai.com/index/introducing-gpt-5/")
_GEMINI_3_FLASH = source(
    "https://blog.google/products-and-platforms/products/gemini/gemini-3-flash/"
)
_GEMINI_3_5 = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-5/"
)
_GEMINI_3_6_FLASH = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
)
_GEMINI_3_8_FLASH = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/3-8-flash-and-3-8-flash-cyber/"
)
_MISTRAL_OCR_4 = source("https://mistral.ai/news/ocr-4/")
_QWEN_3_8_27B = source("https://huggingface.co/Qwen/Qwen3.8-27B", is_open=True)
_QWEN_3_5 = source("https://qwen.ai/blog?id=qwen3.5", is_open=True)
_INFINITY_PARSER2 = arxiv("2607.07836")
_GEMMA_4 = arxiv("2607.02770")
_DEEPSEEK_V4_1_FLASH = arxiv("2609.19969")
_LLAMAPARSE = arxiv("2604.08538", is_open=False)
_OCRIA_1 = arxiv("2611.00092")

_GPT_6_1_SOL = source("https://openai.com/index/introducing-gpt-6-1-sol/")

_GEMINI_3_7_FLASH = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-3-7-flash/"
)

_OPUS_5_5 = source("https://www.anthropic.com/claude-opus-5-5")

_SONNET_5_5 = source("https://www.anthropic.com/claude-sonnet-5-5")

_HAIKU_5_5 = source("https://www.anthropic.com/claude-haiku-5-5")

_GPT_6_ASTRA = source("https://openai.com/index/gpt-6-astra/")

_LIGHTONOCR_3 = source(
    "https://huggingface.co/blog/lightonai/lightonocr-3", is_open=True
)

_GPT_6_1_TERRA = source("https://openai.com/index/introducing-gpt-6-1-terra")

_GPT_6_SOL_LUNA = source("https://openai.com/index/introducing-gpt-6-sol-and-luna/")

_GEMINI_3_1_FLASH_LITE = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-flash-lite/"
)

_NEMOTRON_3_5_PARSE = arxiv("2511.20478")

_MINICPM_OCR_1 = source("https://huggingface.co/openbmb/MiniCPM-OCR-1.0", is_open=True)

_CHANDRA_OCR_2 = source("https://huggingface.co/datalab-to/chandra-ocr-2", is_open=True)

_SURYA_OCR_2 = source("https://www.datalab.to/blog/surya-2", is_open=True)

_KDL_NANO = source(
    "https://huggingface.co/KDLAI/KDL-Frontier-Parser-nano", is_open=True
)

_MINERU_2_5_PRO = arxiv("2604.04771")
_PADDLEOCR_VL_1_6 = arxiv("2606.03264")
_TELEOCR = arxiv("2608.12898")
_UNLIMITED_OCR_2 = arxiv("2610.39308")
_DOTS_MOCR = arxiv("2603.13032")
_FALCON_OCR = arxiv("2603.27365")
_JINA_OCR_V1 = arxiv("2609.03181")

_HY4 = source(
    "https://www.tencent.com/tencent-launches-hy4-joining-the-ranks-of-the-worlds-leading-open-source-ai-models/",
    is_open=True,
)

MODEL_PAPER_IDENTITIES: dict[str, PaperIdentity] = {
    "OCRia-1": _OCRIA_1,
    "Tencent Hy4 (Thinking High)": _HY4,
    "HPD-Parsing": arxiv("2607.18839"),
    "HunyuanOCR 1.5": arxiv("2607.04884"),
    "TeleOCR": _TELEOCR,
    "OvisOCR2": arxiv("2607.13639"),
    "WeVisDoc-2B": arxiv("2609.20423"),
    "WeVisDoc-4B": arxiv("2609.20423"),
    "OpenAI GPT-6.1 Sol (Reasoning Low)": _GPT_6_1_SOL,
    "OpenAI GPT-6.1 Terra (Reasoning Medium)": _GPT_6_1_TERRA,
    "OpenAI GPT-6.1 Terra (Reasoning Low)": _GPT_6_1_TERRA,
    "OvisOCR3": arxiv("2610.33066"),
    "Unlimited-OCR-2": _UNLIMITED_OCR_2,
    "Nemotron-3.5-Parse": _NEMOTRON_3_5_PARSE,
    "MiniCPM-OCR 1.0": _MINICPM_OCR_1,
    "Google Gemini 3.7 Flash (Thinking High)": _GEMINI_3_7_FLASH,
    "Google Gemini 3.7 Flash (Thinking Medium)": _GEMINI_3_7_FLASH,
    "Google Gemini 3.7 Flash (Thinking Low)": _GEMINI_3_7_FLASH,
    "Anthropic Opus 5.5 (Effort High)": _OPUS_5_5,
    "Anthropic Opus 5.5": _OPUS_5_5,
    "Anthropic Opus 5.5 (Effort Low)": _OPUS_5_5,
    "Anthropic Sonnet 5.5": _SONNET_5_5,
    "Anthropic Haiku 5.5": _HAIKU_5_5,
    "OpenAI GPT-6 Astra (Reasoning Low)": _GPT_6_ASTRA,
    "OpenAI GPT-6 Sol (Reasoning High)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Sol (Reasoning Medium)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Sol (Reasoning None)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Luna (Reasoning Max)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Luna (Reasoning XHigh)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Luna (Reasoning High)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Luna (Reasoning Medium)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Luna (Reasoning Low)": _GPT_6_SOL_LUNA,
    "OpenAI GPT-6 Luna (Reasoning None)": _GPT_6_SOL_LUNA,
    "Google Gemini 3 Flash (Thinking Medium)": _GEMINI_3_FLASH,
    "Google Gemini 3.5 Flash (Thinking High)": _GEMINI_3_5,
    "Google Gemini 3.6 Flash (Thinking High)": _GEMINI_3_6_FLASH,
    "Google Gemini 3.8 Flash (Thinking Medium)": _GEMINI_3_8_FLASH,
    "Google Gemini 3.1 Pro (Thinking Low)": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-pro/"
    ),
    "Google Gemini 3.1 Flash Lite (Thinking Medium)": _GEMINI_3_1_FLASH_LITE,
    "Google Gemini 3.1 Flash Lite (Thinking High)": _GEMINI_3_1_FLASH_LITE,
    "Google Gemini 3.5 Flash Lite (Thinking High)": _GEMINI_3_6_FLASH,
    "Google Gemini 3.5 Flash Lite (Thinking Medium)": _GEMINI_3_6_FLASH,
    "OpenAI GPT-5.6 Terra (Reasoning Medium)": _GPT_5_6,
    "OpenAI GPT-5.6 Terra (Reasoning Low)": _GPT_5_6,
    "OpenAI GPT-5.6 Sol (Reasoning High)": _GPT_5_6,
    "OpenAI GPT-5.6 Luna (Reasoning Max)": _GPT_5_6,
    "OpenAI GPT-5.6 Luna (Reasoning XHigh)": _GPT_5_6,
    "OpenAI GPT-5.6 Luna (Reasoning High)": _GPT_5_6,
    "OpenAI GPT-5.6 Luna (Reasoning Medium)": _GPT_5_6,
    "OpenAI GPT-5.6 Luna (Reasoning Low)": _GPT_5_6,
    "LlamaParse Agentic Plus": _LLAMAPARSE,
    "LlamaParse Agentic": _LLAMAPARSE,
    "LlamaParse Cost Effective": _LLAMAPARSE,
    "Anthropic Fable 5.1": _FABLE_5_1,
    "Anthropic Fable 5": _FABLE_5,
    "Anthropic Opus 4.8": source("https://www.anthropic.com/news/claude-opus-4-8"),
    "Anthropic Opus 4.7": source("https://www.anthropic.com/news/claude-opus-4-7"),
    "Anthropic Opus 4.6": source("https://www.anthropic.com/news/claude-opus-4-6"),
    "Anthropic Sonnet 5": source("https://www.anthropic.com/news/claude-sonnet-5"),
    "Anthropic Haiku 4.5 (Thinking)": _HAIKU_4_5,
    "Anthropic Haiku 4.5 (Disable Thinking)": _HAIKU_4_5,
    "OpenAI GPT-5.5 (Reasoning Medium)": _GPT_5_5,
    "OpenAI GPT-5.5 (Reasoning None)": _GPT_5_5,
    "OpenAI GPT-5.6 Terra (Reasoning None)": _GPT_5_6,
    "OpenAI GPT-5.6 Sol (Reasoning None)": _GPT_5_6,
    "OpenAI GPT-5.6 Luna (Reasoning None)": _GPT_5_6,
    "OpenAI GPT-5.4 (Reasoning None)": source(
        "https://openai.com/index/introducing-gpt-5-4/"
    ),
    "OpenAI GPT-5.4 Nano": source(
        "https://openai.com/index/introducing-gpt-5-4-mini-and-nano/"
    ),
    "OpenAI GPT-5 Mini (Reasoning Medium)": _GPT_5_MINI,
    "OpenAI GPT-5 Mini (Reasoning Minimal)": _GPT_5_MINI,
    "Google Gemini 3 Flash (Thinking High)": _GEMINI_3_FLASH,
    "Google Gemini 3 Flash (Thinking Minimal)": _GEMINI_3_FLASH,
    "Google Gemini 3.1 Pro": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-pro/"
    ),
    "Google Gemini 3.1 Flash Lite": _GEMINI_3_1_FLASH_LITE,
    "Google Gemini 3.5 Flash (Thinking Medium)": _GEMINI_3_5,
    "Google Gemini 3.5 Flash (Thinking Minimal)": _GEMINI_3_5,
    "Google Gemini 3.5 Flash Lite": _GEMINI_3_6_FLASH,
    "Google Gemini 3.6 Flash (Thinking Medium)": _GEMINI_3_6_FLASH,
    "Google Gemini 3.6 Flash (Thinking Minimal)": _GEMINI_3_6_FLASH,
    "Google Gemini 3.8 Flash (Thinking High)": _GEMINI_3_8_FLASH,
    "Google Gemini 3.8 Flash (Thinking Low)": _GEMINI_3_8_FLASH,
    "GLM-5.3 Flash": source("https://z.ai/blog/glm-5.3-flash", is_open=True),
    "Amazon Nova 2 Lite": source(
        "https://aws.amazon.com/blogs/aws/introducing-amazon-nova-2-lite-a-fast-cost-effective-reasoning-model/"
    ),
    "Mistral OCR 4 (Annotation)": _MISTRAL_OCR_4,
    "Mistral OCR 4": _MISTRAL_OCR_4,
    "rakedoc-nano": source(
        "https://huggingface.co/cloudraker/rakedoc-nano", is_open=True
    ),
    "florin-parser-nano": source(
        "https://huggingface.co/florin-inc/florin-parser-nano", is_open=True
    ),
    "KDL-Frontier-Parser-nano": _KDL_NANO,
    "KDL-Frontier-Parser-nano-v2": _KDL_NANO,
    "Infinity-Parser2-Pro": _INFINITY_PARSER2,
    "Infinity-Parser2-Flash": _INFINITY_PARSER2,
    "MinerU2.5-Pro-2605-1.2B": _MINERU_2_5_PRO,
    "MinerU2.5-2509-1.2B": arxiv("2509.22186"),
    "MinerU-Diffusion-V1-0320-2.5B": arxiv("2603.22458"),
    "Qwen 3.8 27B (Thinking)": _QWEN_3_8_27B,
    "Qwen 3.8 27B": _QWEN_3_8_27B,
    "Qwen3.6-35B-A3B": source(
        "https://huggingface.co/collections/Qwen/qwen36", is_open=True
    ),
    "Qwen3.5-4B": _QWEN_3_5,
    "Qwen3.5-9B": _QWEN_3_5,
    "Qwen3.5-2B": _QWEN_3_5,
    "Qwen3.5-0.8B": _QWEN_3_5,
    "Qwen3-VL-8B-Instruct": arxiv("2511.21631"),
    "Chandra-ocr-2": _CHANDRA_OCR_2,
    "Surya OCR 2": _SURYA_OCR_2,
    "PaddleOCR-VL-1.6": _PADDLEOCR_VL_1_6,
    "PaddleOCR-VL-1.5": arxiv("2601.21957"),
    "PaddleOCR-VL": arxiv("2510.14528"),
    "DeepSeek V4.1 Flash (Thinking High)": _DEEPSEEK_V4_1_FLASH,
    "DeepSeek V4.1 Flash (No Thinking)": _DEEPSEEK_V4_1_FLASH,
    "DeepSeek-OCR-2": arxiv("2601.20552"),
    "Gemma-4-31B-it": _GEMMA_4,
    "Gemma-4-26B-A4B-it": _GEMMA_4,
    "Gemma-4-E4B-it": _GEMMA_4,
    "Dots.mocr": _DOTS_MOCR,
    "Falcon-OCR": _FALCON_OCR,
    "Docling-models": arxiv("2408.09869"),
    "Nemotron-3-Nano-Omni-30B-A3B (Thinking)": arxiv("2604.24954"),
    "LightOnOCR-2-1B": arxiv("2601.14251"),
    "LightOnOCR-3-4B": _LIGHTONOCR_3,
    "LightOnOCR-3-1B": _LIGHTONOCR_3,
    "LightOnOCR-3-0.8B": _LIGHTONOCR_3,
    "aeddix-alpine-ocr (KDL pipeline)": source(
        "https://huggingface.co/aeddix-labs/aeddix-alpine-ocr", is_open=True
    ),
    "Qianfan-OCR": arxiv("2603.13398"),
    "Unlimited-OCR": arxiv("2606.23050"),
    "Jina-OCR-v1": _JINA_OCR_V1,
    "Granite Vision 4.1 4B": source(
        "https://huggingface.co/ibm-granite/granite-vision-4.1-4b", is_open=True
    ),
    "GLM-OCR": arxiv("2603.10910"),
}

EXCLUDED_PROVIDERS: frozenset[str] = frozenset(
    {
        "Pulse Ultra 2",
        "anyformat (Standard)",
        "oi-parser",
        "Extend (2.0)",
        "Extend Light (1.0)",
        "Extend",
        "Reducto (Agentic)",
        "Reducto",
        "Reducto (r-1)",
        "Reducto (r-1-mini)",
        "DocAI",
        "Nutrient DWS (Agentic)",
        "Datalab Accurate",
        "Datalab Balanced",
        "Datalab Fast",
        "Databricks AI Parse",
        "Databricks AI Parse (batch)",
        "Azure Document Intelligence (Layout)",
        "Google Cloud Document AI",
        "AWS Textract",
        "LandingAI",
        "Firecrawl",
        "PyMuPDF4LLM",
        "PyMuPDF (HTML)",
        "PyMuPDF (Text)",
        "pypdf",
        "Warp Ingest",
        "LiteParse (no OCR)",
        "OpenDataLoader",
        "pdf-inspector",
        "MarkItDown",
        "Upstage Document Parse 2 (Enhanced)",
    }
)


_PARSEBENCH_2 = source(
    "https://www.llamaindex.ai/files/parsebench-v2-severity-aware-evaluation-of-document-parsing.pdf"
)
_GEMINI_4_ARGON = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-4-argon/"
)
_MISTRAL_OCR_4_1 = source("https://docs.mistral.ai/models/ocr-4-1")

_MUSE_EMBER = source("https://research.meta.ai/blog/muse-ember")

PARSEBENCH_2_MODELS: dict[str, tuple[PaperIdentity, str | None]] = {
    "OCRia-1": (_OCRIA_1, "llamaindex/OCRia-1"),
    "Muse Ember 1.0 (low)": (_MUSE_EMBER, None),
    "LlamaParse (Agentic Plus)": (_PARSEBENCH_2, None),
    "LlamaParse (Agentic)": (_PARSEBENCH_2, None),
    "LlamaParse (Cost Effective)": (_PARSEBENCH_2, None),
    "Claude Opus 5.5": (_OPUS_5_5, None),
    "Claude Sonnet 5.5": (_SONNET_5_5, None),
    "Claude Haiku 5.5": (_HAIKU_5_5, None),
    "Gemini 4 argon (low)": (_GEMINI_4_ARGON, None),
    "Gemini 3 Flash (minimal)": (_GEMINI_3_FLASH, None),
    "Gemini 3.5 Flash": (_GEMINI_3_5, None),
    "Gemini 3.6 Flash": (_GEMINI_3_6_FLASH, None),
    "Gemini 3.5 Flash-Lite": (_GEMINI_3_6_FLASH, None),
    "Gemini 3.7 Flash (low)": (_GEMINI_3_7_FLASH, None),
    "Gemini 3.8 Flash (low)": (_GEMINI_3_8_FLASH, None),
    "Gemini 3.1 Flash-Lite": (_GEMINI_3_1_FLASH_LITE, None),
    "GPT-5.6 terra (low)": (_GPT_5_6, None),
    "GPT-5.6 luna (low)": (_GPT_5_6, None),
    "GPT-6 luna (low)": (_GPT_6_SOL_LUNA, None),
    "GPT-6.1 terra (low)": (_GPT_6_1_TERRA, None),
    "Mistral OCR 4.1 (annotation)": (_MISTRAL_OCR_4_1, None),
    "Mistral OCR 4.1": (_MISTRAL_OCR_4_1, None),
    "KDL-Frontier-Parser-nano-v2": (_KDL_NANO, "KDLAI/KDL-Frontier-Parser-nano-v2"),
    "Infinity-Parser2 Pro": (_INFINITY_PARSER2, "infly/Infinity-Parser2-Pro"),
    "Infinity-Parser2 Flash": (_INFINITY_PARSER2, "infly/Infinity-Parser2-Flash"),
    "LightOnOCR-3 4B": (_LIGHTONOCR_3, "lightonai/LightOnOCR-3-4B"),
    "LightOnOCR-3 0.8B": (_LIGHTONOCR_3, "lightonai/LightOnOCR-3-0.8B"),
    "Chandra 2": (_CHANDRA_OCR_2, "datalab-to/chandra-ocr-2"),
    "MinerU2.5-Pro": (_MINERU_2_5_PRO, "opendatalab/MinerU2.5-Pro-2605-1.2B"),
    "Nemotron Parse 3.5": (_NEMOTRON_3_5_PARSE, "nvidia/Nemotron-3.5-Parse"),
    "PaddleOCR-VL 1.6": (_PADDLEOCR_VL_1_6, "PaddlePaddle/PaddleOCR-VL-1.6"),
    "MiniCPM-OCR-1.0": (_MINICPM_OCR_1, "openbmb/MiniCPM-OCR-1.0"),
    "surya-ocr-2": (_SURYA_OCR_2, "datalab-to/surya-ocr-2"),
    "HunyuanOCR": (arxiv("2511.19575"), "tencent/HunyuanOCR"),
    "TeleOCR": (_TELEOCR, "StarDoc-AI/TeleOCR"),
    "Unlimited-OCR-2": (_UNLIMITED_OCR_2, "baidu/Unlimited-OCR-2"),
    "dots.mocr": (_DOTS_MOCR, "rednote-hilab/dots.mocr"),
    "Qwen3.8 27B": (_QWEN_3_8_27B, "Qwen/Qwen3.8-27B"),
    "Falcon-OCR": (_FALCON_OCR, "tiiuae/Falcon-OCR"),
    "jina-ocr-v1": (_JINA_OCR_V1, "jinaai/jina-ocr-v1"),
    "Qwen3.5-4B": (_QWEN_3_5, "Qwen/Qwen3.5-4B"),
    "gemma-4-E4B-it": (_GEMMA_4, "google/gemma-4-E4B-it"),
}

PARSEBENCH_2_EXCLUDED_PROVIDERS: frozenset[str] = frozenset(
    {
        "Reducto (r-1)",
        "Reducto (r-1-mini)",
        "Reducto (non-agentic)",
        "Reducto",
        "Extend (Parse 2)",
        "Extend (Parse Light)",
        "Extend (Parse)",
        "Pulse (Ultra 2)",
        "Datalab (Accurate)",
        "Datalab (Balanced)",
        "Datalab (Fast)",
        "Databricks AI Parse",
        "LandingAI",
        "Azure Document Intelligence (layout)",
    }
)


@dataclass(frozen=True)
class ParseBenchBoard:
    """One ParseBench leaderboard CSV and the benchmark it keeps current."""

    source: str
    csv_url: str
    dataset_slug: str
    primary_metric: str
    dimensions: tuple[tuple[str, str], ...]
    identities: dict[str, PaperIdentity]
    excluded: frozenset[str]
    model_categories: tuple[str, ...]
    overall_note: str
    matcher_provider: str
    hf_column: str | None = None
    hf_model_ids: dict[str, str] = field(default_factory=dict)
    model_names: dict[str, str] = field(default_factory=dict)
    source_url: str = PARSEBENCH_SOURCE_URL
    task_slug: str = TASK_SLUG
    min_entries: int = MIN_EXPECTED_ENTRIES
    max_entries: int = MAX_EXPECTED_ENTRIES
    min_reviewed: int = MIN_REVIEWED_ENTRIES

    @property
    def metric_names(self) -> tuple[str, ...]:
        return (self.primary_metric, *(name for name, _ in self.dimensions))

    @property
    def required_columns(self) -> frozenset[str]:
        columns = {"Provider", "Category", "Overall", "Cost_Per_Page"}
        columns.update(column for _, column in self.dimensions)
        if self.hf_column:
            columns.add(self.hf_column)
        return frozenset(columns)

    @property
    def leaderboard(self) -> LiveLeaderboard:
        """The engine board; rows are keyed by the provider label and named by
        it unless ``model_names`` gives the catalog's name for that model."""
        return LiveLeaderboard(
            source=self.source,
            provider=self.matcher_provider,
            url=self.source_url,
            task_slug=self.task_slug,
            dataset_slug=self.dataset_slug,
            metric=self.primary_metric,
            extra_metrics=tuple(name for name, _ in self.dimensions),
            identities={
                label: ModelIdentity(
                    self.model_names.get(label, label),
                    arxiv_id=paper.arxiv_id,
                    source_url=paper.source_url,
                    is_open=paper.is_open,
                    hf_model_url=_hf_url(self.hf_model_ids.get(label)),
                )
                for label, paper in self.identities.items()
            },
            excluded={label: "not a model" for label in self.excluded},
            min_selected=self.min_reviewed,
            effort_in_model_name=True,
            legacy_key=legacy_provider,
            protocol=f"{self.overall_note}.",
        )


PARSEBENCH = ParseBenchBoard(
    source="ParseBench",
    csv_url=PARSEBENCH_CSV_URL,
    dataset_slug=DATASET_SLUG,
    primary_metric=PRIMARY_METRIC_NAME,
    dimensions=DIMENSION_METRICS,
    identities=MODEL_PAPER_IDENTITIES,
    excluded=EXCLUDED_PROVIDERS,
    model_categories=(MODEL_CATEGORY_PREFIX,),
    overall_note=(
        "Overall is the mean of the five ParseBench dimension scores from the "
        "official leaderboard.csv"
    ),
    matcher_provider="parsebench",
    hf_column="HF_Model_ID",
    model_names={"Nemotron-3.5-Parse": "Nemotron 3.5 Parse"},
)

PARSEBENCH_2 = ParseBenchBoard(
    source="ParseBench-2",
    csv_url=PARSEBENCH_2_CSV_URL,
    dataset_slug=PARSEBENCH_2_DATASET_SLUG,
    primary_metric=PARSEBENCH_2_PRIMARY_METRIC_NAME,
    dimensions=PARSEBENCH_2_DIMENSION_METRICS,
    identities={label: model[0] for label, model in PARSEBENCH_2_MODELS.items()},
    excluded=PARSEBENCH_2_EXCLUDED_PROVIDERS,
    model_categories=("Vision Models", "Open Weight"),
    overall_note=(
        "Overall is the mean of the six ParseBench-2 dimension scores from the "
        "official leaderboard-v2.csv"
    ),
    matcher_provider="parsebench-2",
    model_names={"Nemotron Parse 3.5": "Nemotron 3.5 Parse"},
    hf_model_ids={
        label: hf_model_id
        for label, (_, hf_model_id) in PARSEBENCH_2_MODELS.items()
        if hf_model_id
    },
)


@dataclass(frozen=True)
class ParseBenchEntry:
    provider: str
    category: str
    overall: Decimal
    dimensions: dict[str, Decimal]
    cost_per_page_cents: float | None
    hf_model_id: str | None
    primary_metric: str = PRIMARY_METRIC_NAME

    @property
    def metrics(self) -> dict[str, Decimal]:
        return {self.primary_metric: self.overall, **self.dimensions}


def _hf_url(hf_model_id: str | None) -> str | None:
    return f"https://huggingface.co/{hf_model_id}" if hf_model_id else None


def _leaderboard_model(entry: ParseBenchEntry) -> LeaderboardModel:
    lab = entry.hf_model_id.split("/", 1)[0] if entry.hf_model_id else ""
    return vendor_label_model(entry.provider, lab)


def _score(value: str, *, field_name: str, provider: str) -> Decimal:
    try:
        score = Decimal(value.strip())
    except InvalidOperation as exc:
        raise ValueError(
            f"ParseBench {field_name} is invalid for {provider!r}"
        ) from exc
    if not score.is_finite() or not 0 <= score <= 100:
        raise ValueError(f"ParseBench {field_name} is outside 0-100 for {provider!r}")
    return score


def _cost(value: str, *, provider: str) -> float | None:
    if not value.strip():
        return None
    try:
        cost = float(value.strip())
    except ValueError as exc:
        raise ValueError(f"ParseBench cost is invalid for {provider!r}") from exc
    if not isfinite(cost) or cost < 0:
        raise ValueError(f"ParseBench cost is negative for {provider!r}")
    return cost


def parse_parsebench_leaderboard(
    csv_text: str, board: ParseBenchBoard = PARSEBENCH
) -> list[ParseBenchEntry]:
    """Validate the published leaderboard CSV before it can affect rows."""
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise TypeError(f"{board.source} response must be non-empty CSV text")
    reader = csv.DictReader(StringIO(csv_text))
    columns = set(reader.fieldnames or ())
    missing = sorted(board.required_columns - columns)
    if missing:
        raise ValueError(f"{board.source} CSV is missing columns: {missing!r}")

    entries: list[ParseBenchEntry] = []
    providers: set[str] = set()
    for raw in reader:
        provider = (raw.get("Provider") or "").strip()
        if not provider or len(provider) > 255 or ";" in provider:
            raise ValueError(f"ParseBench provider label is invalid: {provider!r}")
        if provider in providers:
            raise ValueError(f"ParseBench CSV repeats provider {provider!r}")
        providers.add(provider)
        category = (raw.get("Category") or "").strip()
        if not category:
            raise ValueError(f"ParseBench category is missing for {provider!r}")
        hf_model_id = (
            (raw.get(board.hf_column) or "").strip() or None
            if board.hf_column
            else None
        )
        if hf_model_id is not None and (
            hf_model_id.count("/") != 1 or any(c.isspace() for c in hf_model_id)
        ):
            raise ValueError(f"ParseBench HF model id is invalid for {provider!r}")
        entries.append(
            ParseBenchEntry(
                provider=provider,
                category=category,
                overall=_score(
                    raw.get("Overall") or "", field_name="overall", provider=provider
                ),
                dimensions={
                    name: _score(
                        raw.get(column) or "", field_name=name, provider=provider
                    )
                    for name, column in board.dimensions
                },
                cost_per_page_cents=_cost(
                    raw.get("Cost_Per_Page") or "", provider=provider
                ),
                hf_model_id=hf_model_id,
                primary_metric=board.primary_metric,
            )
        )

    if not board.min_entries <= len(entries) <= board.max_entries:
        raise ValueError(
            f"{board.source} returned {len(entries)} rows; expected "
            f"{board.min_entries}-{board.max_entries}"
        )
    return entries


def fetch_parsebench_leaderboard(
    client: httpx.Client | None = None, board: ParseBenchBoard = PARSEBENCH
) -> list[ParseBenchEntry]:
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(20, connect=5),
        follow_redirects=True,
        headers={"User-Agent": "paperswithcode-parsebench-sync/1.0"},
    )
    try:
        response = active_client.get(board.csv_url)
        response.raise_for_status()
        return parse_parsebench_leaderboard(response.text, board)
    finally:
        if owned_client:
            active_client.close()


_LEGACY_PROVIDER = re.compile(r" provider=([^;]+);")


def legacy_provider(row: Evaluation) -> str | None:
    match = _LEGACY_PROVIDER.search(row.methodology or "")
    return match[1] if match else None


def leaderboard_entries(
    entries: list[ParseBenchEntry], board: ParseBenchBoard = PARSEBENCH
) -> list[LeaderboardEntry]:
    """Reviewed, excluded and model-category rows; parsing services that are
    neither reviewed nor excluded are left out rather than sent to the radar."""
    published = []
    for entry in entries:
        if (
            entry.provider not in board.identities
            and entry.provider not in board.excluded
            and not entry.category.startswith(board.model_categories)
        ):
            continue
        cost = (
            f"{entry.cost_per_page_cents:g} cents/page"
            if entry.cost_per_page_cents is not None
            else "cost not published"
        )
        model = _leaderboard_model(entry)
        published.append(
            LeaderboardEntry(
                name=entry.provider,
                value=entry.overall,
                detail=f"overall {float(entry.overall):g}, category {entry.category}, {cost}",
                lab=model.lab,
                match_name=model.name,
                extra_metrics=entry.dimensions,
                hf_model_url=_hf_url(entry.hf_model_id),
                is_open=entry.hf_model_id is not None,
            )
        )
    return published


def fetch_parsebench(
    client: httpx.Client | None = None, board: ParseBenchBoard = PARSEBENCH
) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_parsebench_leaderboard(client, board), board)
