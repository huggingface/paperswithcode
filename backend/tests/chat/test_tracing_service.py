from __future__ import annotations

from backend.config import Settings
from backend.services import chat_tracing_service as tracing


def test_langfuse_client_is_built_without_a_mask(monkeypatch):
    captured = {}

    def client(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(tracing, "Langfuse", client)
    tracing._client.cache_clear()
    try:
        tracing._client(
            "staging",
            "release-1",
            "pk-test",
            "sk-test",
            "https://example.com",
        )
    finally:
        tracing._client.cache_clear()

    assert "mask_otel_spans" not in captured


def test_langfuse_reads_support_production_when_explicitly_enabled(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://example.com")
    monkeypatch.setattr(tracing, "_client", lambda *_args: object())
    settings = Settings(environment="production", chat_langfuse_enabled=True)
    assert tracing.configured_chat_client(settings) is not None


def test_langfuse_reads_are_off_unless_enabled():
    settings = Settings(environment="production", chat_langfuse_enabled=False)
    assert tracing.configured_chat_client(settings) is None
