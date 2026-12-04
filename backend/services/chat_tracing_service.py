"""Read-only access to historical chat Langfuse traces."""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from langfuse import Langfuse
from langfuse.api.core.api_error import ApiError
from pydantic import ValidationError

from backend.config import Settings, get_settings
from backend.services.autonomous.cron_probe import FindingState, HealthFinding

logger = logging.getLogger(__name__)

SAFE_OBSERVATION_FIELDS = "core,basic,time,metrics"
MAX_OBSERVATION_PAGES = 10
PROVIDER_OUTCOMES = frozenset(
    {
        "provider_error",
        "provider_invalid_request",
        "provider_rate_limit",
        "provider_timeout",
        "provider_unavailable",
        "openai_unavailable",
        "openrouter_unavailable",
        "auth_error",
        "billing_error",
    }
)
AUTH_OUTCOMES = frozenset(
    {
        "openrouter_byok_credential_invalid",
        "provider_auth",
        "provider_authentication_error",
        "provider_unauthorized",
    }
)
BILLING_OUTCOMES = frozenset(
    {
        "hf_inference_billing_exhausted",
        "hf_sponsored_unavailable",
        "openrouter_byok_billing_error",
        "openrouter_monthly_budget_exhausted",
        "provider_billing",
        "provider_payment_required",
    }
)


@dataclass(frozen=True, slots=True)
class SafeProviderObservation:
    """Content-free projection of one Langfuse provider request."""

    outcome: str
    ttft_ms: int | None
    duration_ms: int | None


@dataclass(frozen=True, slots=True)
class SafeProviderObservationPage:
    observations: tuple[SafeProviderObservation, ...]
    complete: bool


@dataclass(frozen=True, slots=True)
class SafeChatTurnObservation:
    """Content-free projection of one end-to-end chat turn."""

    outcome: str
    ttft_ms: int | None
    duration_ms: int | None


@dataclass(frozen=True, slots=True)
class SafeChatTurnObservationPage:
    observations: tuple[SafeChatTurnObservation, ...]
    complete: bool


@dataclass(frozen=True, slots=True)
class IncidentTraceContentQuery:
    trace_id: str
    window_start: datetime
    window_end: datetime


_TRACE_CONTENT_PERMIT_TOKEN = object()
_ACTIVE_TRACE_CONTENT_PERMITS: dict[str, datetime] = {}
TRACE_CONTENT_PERMIT_LIFETIME = timedelta(minutes=5)
TRACE_CONTENT_AUDIT_FILENAME = "chat-incident-trace-access-audit.jsonl"


@dataclass(frozen=True, slots=True, init=False)
class IncidentTraceContentPermit:
    incident_signature: str
    query: IncidentTraceContentQuery
    audited_at: datetime
    nonce: str

    def __init__(
        self,
        incident_signature: str,
        query: IncidentTraceContentQuery,
        audited_at: datetime,
        nonce: str,
        *,
        _authorization: object | None = None,
    ) -> None:
        if _authorization is not _TRACE_CONTENT_PERMIT_TOKEN:
            raise PermissionError("use the authorization helper to create a permit")
        object.__setattr__(self, "incident_signature", incident_signature)
        object.__setattr__(self, "query", query)
        object.__setattr__(self, "audited_at", audited_at)
        object.__setattr__(self, "nonce", nonce)


def authorize_incident_trace_content_access(
    *,
    finding: HealthFinding,
    actor: str,
    run_id: uuid.UUID,
    query: IncidentTraceContentQuery,
    now: datetime | None = None,
) -> IncidentTraceContentPermit:
    """Authorize exceptional trace I/O access only after a durable redacted audit."""

    settings = get_settings()
    if finding.state != FindingState.DEGRADED:
        raise PermissionError("a degraded aggregate finding is required")
    if not settings.chat_langfuse_trace_content_access_enabled:
        raise PermissionError("telemetry retention must be disabled")
    if re.fullmatch(r"operator:[A-Za-z0-9._-]{1,200}", actor) is None:
        raise PermissionError("a named operator actor is required")
    if re.fullmatch(r"[0-9a-f]{32}", query.trace_id) is None:
        raise PermissionError("a bounded trace query is required")
    if (
        query.window_start.tzinfo is None
        or query.window_end.tzinfo is None
        or query.window_end <= query.window_start
        or query.window_end - query.window_start > timedelta(hours=1)
    ):
        raise PermissionError("a bounded trace query is required")
    signature = finding.evidence.get("incident_signature")
    if not isinstance(signature, str) or not signature.startswith("chat:"):
        raise PermissionError("a stable incident signature is required")
    finding_start = datetime.fromisoformat(str(finding.evidence["window_start"]))
    finding_end = datetime.fromisoformat(str(finding.evidence["window_end"]))
    if query.window_start < finding_start or query.window_end > finding_end:
        raise PermissionError("trace query exceeds the incident window")
    accessed_at = (now or datetime.now(UTC)).astimezone(UTC)
    record: dict[str, object] = {
        "actor": actor,
        "accessed_at": accessed_at.isoformat(),
        "incident_signature": signature,
        "query": {
            "trace_id": query.trace_id,
            "window_start": query.window_start.isoformat(),
            "window_end": query.window_end.isoformat(),
        },
        "run_id": str(run_id),
    }
    append_incident_trace_access_audit(settings, record)
    nonce = uuid.uuid4().hex
    _ACTIVE_TRACE_CONTENT_PERMITS[nonce] = accessed_at + TRACE_CONTENT_PERMIT_LIFETIME
    return IncidentTraceContentPermit(
        signature,
        query,
        accessed_at,
        nonce,
        _authorization=_TRACE_CONTENT_PERMIT_TOKEN,
    )


def fetch_incident_trace_content(
    permit: IncidentTraceContentPermit,
    *,
    now: datetime | None = None,
) -> Any:
    """Fetch one authorized trace without persisting or projecting its content."""

    settings = get_settings()
    if not settings.chat_langfuse_trace_content_access_enabled:
        raise PermissionError("trace content access is disabled")
    expires_at = _ACTIVE_TRACE_CONTENT_PERMITS.pop(permit.nonce, None)
    if expires_at is None:
        raise PermissionError("trace content permit is single-use")
    accessed_at = (now or datetime.now(UTC)).astimezone(UTC)
    if accessed_at > expires_at:
        raise PermissionError("trace content permit has expired")
    client = configured_chat_client(settings)
    if client is None:
        raise RuntimeError("chat Langfuse client is unavailable")
    trace = client.api.trace.get(
        permit.query.trace_id,
        fields="core,io,observations",
    )
    timestamp = trace.timestamp
    if timestamp.tzinfo is None:
        raise PermissionError("trace timestamp is not timezone-aware")
    observed_at = timestamp.astimezone(UTC)
    if (
        trace.id != permit.query.trace_id
        or trace.environment != settings.environment
        or observed_at < permit.query.window_start
        or observed_at > permit.query.window_end
    ):
        raise PermissionError("trace content exceeds the authorized query")
    return trace


def append_incident_trace_access_audit(
    settings: Settings,
    record: dict[str, object],
) -> None:
    """Append and fsync one private content-free authorization record."""

    directory = Path(settings.cron_log_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / TRACE_CONTENT_AUDIT_FILENAME
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    payload = (json.dumps(record, sort_keys=True) + "\n").encode()
    descriptor = os.open(path, flags, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        if os.write(descriptor, payload) != len(payload):
            raise OSError("incident trace audit append was incomplete")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@lru_cache(maxsize=4)
def _client(
    environment: str,
    release: str,
    public_key: str,
    secret_key: str,
    base_url: str,
) -> Langfuse:
    return Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=base_url,
        environment=environment,
        release=release,
    )


def _configured_client(settings: Settings) -> Langfuse | None:
    if not settings.chat_langfuse_enabled:
        return None
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY", "")
    base_url = os.environ.get("LANGFUSE_BASE_URL", "")
    if not public_key or not secret_key or not base_url:
        logger.warning(
            "chat Langfuse reads disabled because credentials are incomplete"
        )
        return None
    return _client(
        settings.environment,
        settings.release_id,
        public_key,
        secret_key,
        base_url,
    )


def configured_chat_client(settings: Settings) -> Langfuse | None:
    """Return the server-owned Langfuse client used by chat integrations."""

    return _configured_client(settings)


def _safe_provider_outcome(level: object, status_message: object) -> str:
    value = status_message if isinstance(status_message, str) else ""
    if value in AUTH_OUTCOMES:
        return "auth_error"
    if value in BILLING_OUTCOMES:
        return "billing_error"
    if value in PROVIDER_OUTCOMES:
        if "auth" in value:
            return "auth_error"
        if "billing" in value:
            return "billing_error"
        return "provider_error"
    normalized_level = str(getattr(level, "value", level)).upper()
    return "provider_error" if normalized_level == "ERROR" else "success"


def _safe_turn_outcome(level: object, status_message: object) -> str:
    value = status_message if isinstance(status_message, str) else ""
    if value in AUTH_OUTCOMES:
        return "auth_error"
    if value in BILLING_OUTCOMES:
        return "billing_error"
    if value in PROVIDER_OUTCOMES:
        return "provider_error"
    normalized_level = str(getattr(level, "value", level)).upper()
    if normalized_level == "ERROR":
        return "error"
    if normalized_level == "WARNING" or value in {"interrupted", "stopped"}:
        return "interrupted"
    return "success"


def _milliseconds(value: object) -> int | None:
    if not isinstance(value, (int, float)) or value < 0:
        return None
    return round(float(value) * 1000)


def fetch_provider_request_observations(
    settings: Settings,
    window_start: datetime,
    window_end: datetime,
) -> SafeProviderObservationPage | None:
    """Fetch only content-free Langfuse fields for one bounded probe window."""

    client = configured_chat_client(settings)
    if client is None:
        return None
    cursor: str | None = None
    observations: list[SafeProviderObservation] = []
    try:
        for _page_number in range(MAX_OBSERVATION_PAGES):
            page = client.api.observations.get_many(
                fields=SAFE_OBSERVATION_FIELDS,
                limit=1000,
                cursor=cursor,
                name="provider-request",
                environment=settings.environment,
                from_start_time=window_start,
                to_start_time=window_end,
            )
            observations.extend(
                SafeProviderObservation(
                    outcome=_safe_provider_outcome(row.level, row.status_message),
                    ttft_ms=_milliseconds(row.time_to_first_token),
                    duration_ms=_milliseconds(row.latency),
                )
                for row in page.data
                if row.end_time is not None
            )
            cursor = page.meta.cursor
            if cursor is None:
                return SafeProviderObservationPage(tuple(observations), complete=True)
    except (ApiError, httpx.HTTPError, TypeError, ValueError, ValidationError):
        logger.exception("content-free chat aggregate query failed")
        return None
    return SafeProviderObservationPage(tuple(observations), complete=False)


def fetch_chat_turn_observations(
    settings: Settings,
    window_start: datetime,
    window_end: datetime,
) -> SafeChatTurnObservationPage | None:
    """Fetch sanitized end-to-end turn outcomes without Langfuse I/O fields."""

    client = configured_chat_client(settings)
    if client is None:
        return None
    cursor: str | None = None
    observations: list[SafeChatTurnObservation] = []
    try:
        for _page_number in range(MAX_OBSERVATION_PAGES):
            page = client.api.observations.get_many(
                fields=SAFE_OBSERVATION_FIELDS,
                limit=1000,
                cursor=cursor,
                name="generate-research-response",
                environment=settings.environment,
                from_start_time=window_start,
                to_start_time=window_end,
            )
            for row in page.data:
                if row.end_time is None:
                    continue
                observations.append(
                    SafeChatTurnObservation(
                        outcome=_safe_turn_outcome(row.level, row.status_message),
                        ttft_ms=_milliseconds(row.time_to_first_token),
                        duration_ms=_milliseconds(row.latency),
                    )
                )
            cursor = page.meta.cursor
            if cursor is None:
                return SafeChatTurnObservationPage(tuple(observations), complete=True)
    except (ApiError, httpx.HTTPError, TypeError, ValueError, ValidationError):
        logger.exception("content-free chat turn aggregate query failed")
        return None
    return SafeChatTurnObservationPage(tuple(observations), complete=False)
