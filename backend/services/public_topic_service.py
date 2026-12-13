"""Public free-text topics: topic pages, their papers, and homepage bubbles.

A topic's creator decides whether it is public. Public topics show the
creator's Hugging Face username, a follower count and the avatars of followers
who allow it, the creator included. Homepage bubbles rank eligible public topics
by followers. An admin can hide a topic, which removes it from the bubbles and
search engines without touching anyone's follow.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import Integer, column, desc, func, select, text
from sqlalchemy.orm import Session

from backend.models.database import Paper as DBPaper
from backend.models.database import UserProfile
from backend.models.database.research import (
    ResearchSubscription,
    ResearchTopic,
    ResearchTopicFollow,
)
from backend.models.papers import Paper
from backend.models.research import (
    FeaturedTopicPaper,
    PaperTopic,
    PublicTopicView,
    TopicBubble,
    TopicPerson,
    TopicView,
)
from backend.services.research_topic_service import THRESHOLD

TopicCard = TopicBubble | TopicView

BUBBLE_LIMIT = 20
BUBBLE_MIN_RECENT_PAPERS = 5
RECENT_DAYS = 30
FEATURED_DAYS = 7
FEATURED_AVATARS = 3
INDEX_MIN_FOLLOWERS = 3
AVATAR_LIMIT = 100
PAPER_TOPIC_LIMIT = 5
PAPER_TOPIC_MIN_FOLLOWERS = 20

TOPIC_PAPERS_SQL = """
WITH hits AS (
 SELECT v.paper_id FROM research_topic_verdicts v
 WHERE v.topic_id=:topic_id AND v.score>=:threshold
 UNION
 SELECT pv.paper_id FROM research_topic_previews pv
 JOIN research_topics t ON t.id=pv.topic_id AND t.backfill_status<>'done'
 WHERE pv.topic_id=:topic_id
)
SELECT p.id FROM hits h JOIN papers source ON source.id=h.paper_id
JOIN papers p ON (source.arxiv_id IS NOT NULL AND p.arxiv_id=source.arxiv_id AND p.is_latest_version)
 OR (source.arxiv_id IS NULL AND p.id=source.id)
"""

PAPER_TOPICS_SQL = """
WITH versions AS (
 SELECT other.id FROM papers target JOIN papers other ON other.arxiv_id=target.arxiv_id
 WHERE target.id=:paper_id
 UNION SELECT :paper_id
)
SELECT * FROM (
 SELECT t.id, t.text, t.label, max(v.score) score,
  (SELECT count(*) FROM research_topic_follows f WHERE f.topic_id=t.id) followers
 FROM research_topic_verdicts v
 JOIN research_topics t ON t.id=v.topic_id
 WHERE v.paper_id IN (SELECT id FROM versions) AND v.score>=:threshold
  AND t.is_public AND t.hidden_at IS NULL AND t.backfill_status='done'
 GROUP BY t.id
) matched
WHERE followers>=:min_followers
ORDER BY followers DESC, score DESC, id
LIMIT :limit
"""

BUBBLES_SQL = """
SELECT * FROM (
 SELECT t.id, t.text, t.label, u.current_username creator,
  (SELECT count(*) FROM research_topic_follows f WHERE f.topic_id=t.id) followers,
  (SELECT count(*) FROM research_topic_verdicts v JOIN papers p ON p.id=v.paper_id
   WHERE v.topic_id=t.id AND v.score>=:threshold AND p.date_published>=:recent) recent
 FROM research_topics t
 LEFT JOIN user_profiles u ON u.hf_subject=t.created_by_hf_subject
 WHERE t.is_public AND t.hidden_at IS NULL AND t.backfill_status='done'
) ranked
WHERE followers>0 AND recent>=:min_recent
ORDER BY followers DESC, recent DESC, id
LIMIT :limit
"""

FEATURED_SQL = """
SELECT t.id, count(w.id) week_papers,
 (SELECT count(*) FROM research_topic_follows f WHERE f.topic_id=t.id) followers,
 (array_agg(w.id ORDER BY w.score DESC, w.date_published DESC, w.id DESC))[1] top_paper_id,
 ARRAY(SELECT u.current_username FROM research_topic_follows f
  JOIN user_profiles u ON u.hf_subject=f.hf_subject
  LEFT JOIN research_subscriptions s ON s.hf_subject=f.hf_subject
  WHERE f.topic_id=t.id AND coalesce(s.show_as_follower, true)
  ORDER BY f.created_at, f.hf_subject LIMIT :avatars) avatars
FROM research_topics t
LEFT JOIN LATERAL (
 -- Each hit counts once, as its arXiv id's latest version, like the topic page.
 SELECT p.id, p.date_published, max(v.score) score
 FROM research_topic_verdicts v JOIN papers source ON source.id=v.paper_id
 JOIN papers p ON (source.arxiv_id IS NOT NULL AND p.arxiv_id=source.arxiv_id AND p.is_latest_version)
  OR (source.arxiv_id IS NULL AND p.id=source.id)
 WHERE v.topic_id=t.id AND v.score>=:threshold AND p.date_published>=:week
 GROUP BY p.id, p.date_published
) w ON true
WHERE t.id = ANY(:ids)
GROUP BY t.id
"""


def person(username: str | None) -> TopicPerson | None:
    if not username:
        return None
    return TopicPerson(
        username=username,
        avatar_url=f"/api/v1/research/avatars/{username}",
    )


def visible_topic(
    db: Session, topic_id: int, viewer: str | None
) -> tuple[ResearchTopic, bool]:
    """The topic and whether ``viewer`` follows it.

    Raises ``LookupError`` for a missing topic, or a private one the viewer
    neither created nor follows.
    """
    topic = db.get(ResearchTopic, topic_id)
    following = viewer is not None and (
        db.get(ResearchTopicFollow, (viewer, topic_id)) is not None
    )
    if topic is None or not (
        topic.is_public
        or following
        or (viewer is not None and topic.created_by_hf_subject == viewer)
    ):
        raise LookupError(topic_id)
    return topic, following


def topic_view(db: Session, topic_id: int, viewer: str | None) -> PublicTopicView:
    topic, following = visible_topic(db, topic_id, viewer)
    creator = db.scalar(
        select(UserProfile.current_username).where(
            UserProfile.hf_subject == topic.created_by_hf_subject
        )
    )
    followers = db.scalar(
        select(func.count()).where(ResearchTopicFollow.topic_id == topic_id)
    )
    avatars = db.scalars(
        select(UserProfile.current_username)
        .join(
            ResearchTopicFollow,
            ResearchTopicFollow.hf_subject == UserProfile.hf_subject,
        )
        .outerjoin(
            ResearchSubscription,
            ResearchSubscription.hf_subject == UserProfile.hf_subject,
        )
        .where(
            ResearchTopicFollow.topic_id == topic_id,
            func.coalesce(ResearchSubscription.show_as_follower, True),
        )
        .order_by(ResearchTopicFollow.created_at)
        .limit(AVATAR_LIMIT)
    ).all()
    return PublicTopicView(
        id=topic.id,
        text=topic.text,
        label=topic.label,
        summary=topic.summary or None,
        status=topic.backfill_status,
        creator=person(creator),
        is_public=topic.is_public,
        indexable=topic.is_public
        and topic.hidden_at is None
        and followers >= INDEX_MIN_FOLLOWERS,
        followers=followers,
        follower_avatars=[person(name) for name in avatars],
        following=following,
        is_creator=viewer is not None and topic.created_by_hf_subject == viewer,
    )


def topic_papers(
    db: Session,
    topic_id: int,
    viewer: str | None,
    *,
    order: Literal["trending", "newest"],
    offset: int,
    limit: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[Paper]:
    """Papers matching a visible topic, ranked like the home feed or newest first.

    ``start_date``/``end_date`` bound the publication date, inclusive.
    """
    from backend.services.papers.service import PaperService

    visible_topic(db, topic_id, viewer)
    matched = (
        text(TOPIC_PAPERS_SQL)
        .bindparams(topic_id=topic_id, threshold=THRESHOLD)
        .columns(column("id", Integer))
        .subquery("matched")
    )
    service = PaperService(db)
    query = db.query(DBPaper).filter(DBPaper.id.in_(select(matched.c.id)))
    if start_date is not None:
        query = query.filter(DBPaper.date_published >= start_date)
    if end_date is not None:
        query = query.filter(DBPaper.date_published <= end_date)
    if order == "newest":
        query = query.order_by(desc(DBPaper.date_published), desc(DBPaper.id))
    else:
        query = service.apply_scoped_trending_order(query)
    rows = query.offset(offset).limit(limit).all()
    return service.presenter.hydrate_cards(rows, include_resources=True)


def paper_topics(db: Session, paper_id: int) -> list[PaperTopic]:
    """Widely followed public topics that match any version of a paper, most followed first."""
    rows = db.execute(
        text(PAPER_TOPICS_SQL),
        {
            "paper_id": paper_id,
            "threshold": THRESHOLD,
            "min_followers": PAPER_TOPIC_MIN_FOLLOWERS,
            "limit": PAPER_TOPIC_LIMIT,
        },
    ).mappings()
    return [
        PaperTopic(
            id=row["id"],
            text=row["text"],
            label=row["label"],
            followers=row["followers"],
        )
        for row in rows
    ]


def bubbles(db: Session, now: datetime) -> list[TopicBubble]:
    """Popular public topics for the homepage, most followed first."""
    recent: date = (now - timedelta(days=RECENT_DAYS)).date()
    rows = db.execute(
        text(BUBBLES_SQL),
        {
            "threshold": THRESHOLD,
            "recent": recent,
            "min_recent": BUBBLE_MIN_RECENT_PAPERS,
            "limit": BUBBLE_LIMIT,
        },
    ).mappings()
    topics = [
        TopicBubble(
            id=row["id"],
            text=row["text"],
            label=row["label"],
            creator=person(row["creator"]),
            followers=row["followers"],
        )
        for row in rows
    ]
    return with_featured_stats(db, topics, now)


def with_featured_stats(
    db: Session, topics: list[TopicCard], now: datetime
) -> list[TopicCard]:
    """Add followers, this week's papers, the top paper and a few followers' faces to each topic."""
    if not topics:
        return topics
    week = (now - timedelta(days=FEATURED_DAYS)).date()
    stats = {
        row["id"]: row
        for row in db.execute(
            text(FEATURED_SQL),
            {
                "threshold": THRESHOLD,
                "week": week,
                "avatars": FEATURED_AVATARS,
                "ids": [topic.id for topic in topics],
            },
        ).mappings()
    }
    papers = {
        row.id: row
        for row in db.execute(
            select(DBPaper.id, DBPaper.arxiv_id, DBPaper.title).where(
                DBPaper.id.in_(
                    [
                        row["top_paper_id"]
                        for row in stats.values()
                        if row["top_paper_id"]
                    ]
                )
            )
        )
    }
    for topic in topics:
        row = stats[topic.id]
        topic.followers = row["followers"]
        topic.week_papers = row["week_papers"]
        topic.follower_avatars = [person(name) for name in row["avatars"]]
        if row["top_paper_id"] is not None:
            paper = papers[row["top_paper_id"]]
            topic.top_paper = FeaturedTopicPaper(
                id=paper.id, arxiv_id=paper.arxiv_id, title=paper.title
            )
    return topics


def has_account(db: Session, username: str) -> bool:
    """Whether a Papers with Code account uses this Hugging Face username."""
    return (
        db.scalar(
            select(UserProfile.hf_subject)
            .where(UserProfile.current_username == username)
            .limit(1)
        )
        is not None
    )


def set_hidden(db: Session, topic_id: int, hidden: bool, now: datetime) -> None:
    """Admin moderation: hide a topic from bubbles and search engines, or restore it."""
    topic = db.get(ResearchTopic, topic_id, with_for_update=True)
    if topic is None:
        raise LookupError(topic_id)
    topic.hidden_at = now if hidden else None
    db.commit()


def set_show_as_follower(db: Session, subject: str, value: bool) -> None:
    from backend.services.research_follow_service import subscription

    subscription(db, subject).show_as_follower = value
    db.commit()
