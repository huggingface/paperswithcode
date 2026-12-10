"""Deterministic contracts shared by embedding export, workers, and serving."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


INPUT_FORMAT_VERSION = "title-abstract-v1"
SPECTER3_INPUT_FORMAT_VERSION = "labeled-title-abstract-v1"
QUERY_INSTRUCTION_VERSION = "model-encode-query-v1"
SPECTER3_QUERY_INSTRUCTION_VERSION = "specter3-paper-search-v1"
QUERY_INSTRUCTIONS = {
    QUERY_INSTRUCTION_VERSION: ("query", ""),
    SPECTER3_QUERY_INSTRUCTION_VERSION: (
        None,
        "Instruct: Given a query, find relevant scientific papers using their "
        "title and abstract.\nQuery: ",
    ),
}
MANIFEST_SCHEMA_VERSION = "paper-embeddings-v1"
_WHITESPACE = re.compile(r"\s+")


def normalize_embedding_text(value: str | None) -> str:
    """Trim and collapse whitespace while preserving case, punctuation and Unicode."""
    return _WHITESPACE.sub(" ", value or "").strip()


def _title_abstract(title: str, abstract: str) -> str:
    return f"{title}\n\n{abstract}" if abstract else title


def _labeled_title_abstract(title: str, abstract: str) -> str:
    return f"Title: {title}\n\nAbstract: {abstract}" if abstract else f"Title: {title}"


INPUT_FORMATS = {
    INPUT_FORMAT_VERSION: _title_abstract,
    SPECTER3_INPUT_FORMAT_VERSION: _labeled_title_abstract,
}


def require_input_format(input_format_version: str) -> str:
    if input_format_version not in INPUT_FORMATS:
        raise ValueError(f"Unknown embedding input format: {input_format_version}")
    return input_format_version


def require_query_instruction(query_instruction_version: str) -> str:
    if query_instruction_version not in QUERY_INSTRUCTIONS:
        raise ValueError(f"Unknown query instruction: {query_instruction_version}")
    return query_instruction_version


def build_embedding_input(
    title: str,
    abstract: str | None,
    input_format_version: str = INPUT_FORMAT_VERSION,
) -> str:
    formatter = INPUT_FORMATS[require_input_format(input_format_version)]
    return formatter(
        normalize_embedding_text(title), normalize_embedding_text(abstract)
    )


def build_query_request(query: str, query_instruction_version: str) -> dict:
    prompt_name, prefix = QUERY_INSTRUCTIONS[
        require_query_instruction(query_instruction_version)
    ]
    request: dict = {"inputs": [prefix + query]}
    if prompt_name:
        request["prompt_name"] = prompt_name
    return request


def content_hash(
    title: str,
    abstract: str | None,
    input_format_version: str = INPUT_FORMAT_VERSION,
) -> str:
    embedding_input = build_embedding_input(title, abstract, input_format_version)
    payload = f"{input_format_version}\0{embedding_input}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class ShardManifest:
    path: str
    rows: int
    sha256: str


@dataclass(frozen=True)
class EmbeddingRunManifest:
    schema_version: str
    run_id: str
    created_at: str
    model_name: str
    model_revision: str
    dimensions: int
    input_format_version: str
    corpus_snapshot: str
    row_count: int
    shards: list[ShardManifest]
    normalization: str = "l2"
    query_instruction_version: str = QUERY_INSTRUCTION_VERSION

    @classmethod
    def create(
        cls,
        *,
        run_id: str,
        model_name: str,
        model_revision: str,
        dimensions: int,
        corpus_snapshot: str,
        row_count: int,
        shards: list[ShardManifest],
        input_format_version: str = INPUT_FORMAT_VERSION,
        query_instruction_version: str = QUERY_INSTRUCTION_VERSION,
    ) -> "EmbeddingRunManifest":
        return cls(
            schema_version=MANIFEST_SCHEMA_VERSION,
            run_id=run_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            model_name=model_name,
            model_revision=model_revision,
            dimensions=dimensions,
            input_format_version=require_input_format(input_format_version),
            corpus_snapshot=corpus_snapshot,
            row_count=row_count,
            shards=shards,
            query_instruction_version=require_query_instruction(
                query_instruction_version
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def write(self, path: Path) -> None:
        path.write_text(
            json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    @classmethod
    def read(cls, path: Path) -> "EmbeddingRunManifest":
        data = json.loads(path.read_text(encoding="utf-8"))
        shards = [ShardManifest(**item) for item in data.pop("shards")]
        manifest = cls(shards=shards, **data)
        if manifest.schema_version != MANIFEST_SCHEMA_VERSION:
            raise ValueError(f"Unsupported manifest schema: {manifest.schema_version}")
        require_input_format(manifest.input_format_version)
        require_query_instruction(manifest.query_instruction_version)
        return manifest

    def validate_files(self, root: Path) -> None:
        rows = 0
        for shard in self.shards:
            path = root / shard.path
            if not path.is_file():
                raise ValueError(f"Missing shard: {path}")
            if sha256_file(path) != shard.sha256:
                raise ValueError(f"Checksum mismatch: {path}")
            rows += shard.rows
        if rows != self.row_count:
            raise ValueError(f"Manifest row mismatch: {rows} != {self.row_count}")
