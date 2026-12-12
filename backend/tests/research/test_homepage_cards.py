from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from backend.services import homepage_cards


def test_reuses_public_cards_until_expiry(monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(homepage_cards, "monotonic", clock)
    load = Mock(side_effect=[[], ["new"]])
    cards = homepage_cards.PublicCards(load)
    assert cards.get(Mock()) == ([], 0)
    clock.return_value += homepage_cards.REFRESH_SECONDS - 0.1
    assert cards.get(Mock()) == ([], homepage_cards.REFRESH_SECONDS - 1)
    clock.return_value += 0.1
    assert cards.get(Mock()) == (["new"], 0)
    assert load.call_count == 2


def test_concurrent_requests_share_one_refresh():
    load = Mock(return_value=["card"])
    cards = homepage_cards.PublicCards(load)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(cards.get, [Mock() for _ in range(8)]))
    assert all(items == ["card"] for items, age in results)
    load.assert_called_once()


def test_failed_refresh_is_retried():
    cards = homepage_cards.PublicCards(Mock(side_effect=[RuntimeError, ["new"]]))
    with pytest.raises(RuntimeError):
        cards.get(Mock())
    assert cards.get(Mock())[0] == ["new"]
