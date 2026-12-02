import asyncio
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy.exc import OperationalError

import backend.services.chat_spend.admission_billing as billing
import backend.services.chat_mcp as chat_mcp
import backend.services.chat_web_search_service as web_search
from backend.services.chat_session_service import ChatServiceError
from backend.services.chat_spend.openrouter_byok import OpenRouterCredentialUnavailable
from backend.services.chat_spend.openrouter_user_budget import (
    parse_provider_cost_microusd,
)
from backend.utils.exceptions import DatabaseError


def _operational_error():
    return OperationalError("SELECT 1", {}, Exception("connection lost"))


def test_unparseable_provider_cost_is_unknown():
    assert parse_provider_cost_microusd("not-a-number") is None


def _byok_raising(monkeypatch, error):
    class FailingBYOK:
        def __init__(self, _db, _settings):
            pass

        def selected(self, _owner_id):
            raise error

    monkeypatch.setattr(billing, "OpenRouterBYOKService", FailingBYOK)


@pytest.mark.parametrize(
    "error",
    [
        OpenRouterCredentialUnavailable("could not decrypt"),
        InvalidTag(),
        _operational_error(),
    ],
)
def test_byok_credential_faults_fall_back_to_no_credential(monkeypatch, error):
    _byok_raising(monkeypatch, error)

    assert billing._selected_byok(object(), SimpleNamespace(), "owner") is None


def test_byok_selection_bugs_propagate(monkeypatch):
    _byok_raising(monkeypatch, TypeError("bug"))

    with pytest.raises(TypeError):
        billing._selected_byok(object(), SimpleNamespace(), "owner")


def _budget_raising(monkeypatch, error):
    class FailingBudget:
        def __init__(self, _db, _settings):
            pass

        def can_fund_call(self, _owner_id):
            raise error

    monkeypatch.setattr(billing, "OpenRouterUserBudgetService", FailingBudget)
    return SimpleNamespace(chat_openrouter_server_funded_enabled=True)


def test_budget_database_failure_is_openrouter_unavailable(monkeypatch):
    settings = _budget_raising(monkeypatch, _operational_error())

    with pytest.raises(ChatServiceError) as raised:
        asyncio.run(billing.authorize_openrouter(settings, object(), "owner"))
    assert raised.value.code == "openrouter_unavailable"


def test_budget_bugs_propagate(monkeypatch):
    settings = _budget_raising(monkeypatch, TypeError("bug"))

    with pytest.raises(TypeError):
        asyncio.run(billing.authorize_openrouter(settings, object(), "owner"))


def _web_search_budget_raising(monkeypatch, error):
    class FailingBudget:
        def __init__(self, _db, _settings):
            pass

        def available(self):
            raise error

    monkeypatch.setattr(web_search, "ChatWebSearchBudgetService", FailingBudget)
    monkeypatch.setattr(
        web_search,
        "db_manager",
        SimpleNamespace(session_local=lambda: nullcontext(object())),
    )


def test_web_search_budget_database_failure_disables_search(monkeypatch):
    _web_search_budget_raising(monkeypatch, _operational_error())

    assert web_search.web_search_available(SimpleNamespace()) is False


def test_web_search_budget_bugs_propagate(monkeypatch):
    _web_search_budget_raising(monkeypatch, TypeError("bug"))

    with pytest.raises(TypeError):
        web_search.web_search_available(SimpleNamespace())


def _paper_search_tool(monkeypatch, error):
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(chat_mcp, "search_papers_payload", fail)
    monkeypatch.setattr(
        chat_mcp, "create_sdk_mcp_server", lambda _name, tools: tools[0]
    )
    return chat_mcp.create_papers_mcp_server().handler


@pytest.mark.parametrize("error", [_operational_error(), DatabaseError("down")])
def test_paper_search_tool_reports_database_failures(monkeypatch, error):
    handler = _paper_search_tool(monkeypatch, error)

    result = asyncio.run(handler({"query": "transformers"}))

    assert result["is_error"] is True
    assert result["content"][0]["text"] == "Paper search is unavailable."


def test_paper_search_tool_bugs_propagate(monkeypatch):
    handler = _paper_search_tool(monkeypatch, AttributeError("bug"))

    with pytest.raises(AttributeError):
        asyncio.run(handler({"query": "transformers"}))
