from collections.abc import Callable
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Generic, TypeVar

from sqlalchemy.orm import Session

from backend.services import public_topic_service, research_follow_service

Card = TypeVar("Card")
REFRESH_SECONDS = 60


class PublicCards(Generic[Card]):
    """Share one public ranking per worker and coalesce concurrent refreshes."""

    def __init__(self, load: Callable[[Session, datetime], list[Card]]):
        self.load = load
        self.lock = Lock()
        self.snapshot: tuple[float, list[Card]] | None = None

    def get(self, db: Session) -> tuple[list[Card], int]:
        with self.lock:
            now = monotonic()
            if self.snapshot is None or now - self.snapshot[0] >= REFRESH_SECONDS:
                cards = self.load(db, datetime.now(timezone.utc))
                self.snapshot = (now, cards)
            started, cards = self.snapshot
            return cards, int(monotonic() - started)


featured_topics = PublicCards(public_topic_service.bubbles)
popular_follows = PublicCards(research_follow_service.popular)
