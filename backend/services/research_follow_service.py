"""Private follows, canonical paper matching, and deterministic diverse ranking."""

from datetime import date, datetime, timedelta
import re
import secrets
import time
from collections.abc import Sequence
from itertools import zip_longest
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy import Integer, String, and_, column, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.models.database import (
    Author,
    AuthorPhoto,
    Dataset,
    Method,
    Organization,
    Task,
    UserProfile,
    Paper as DBPaper,
)
from backend.models.database.research import (
    ResearchFollow,
    ResearchSubscription,
    ResearchSuppression,
)
from backend.models.research import (
    EntityFollowers,
    FollowSuggestion,
    FollowSuggestions,
    FeaturedTopicPaper,
    FollowView,
    PopularFollow,
    ResearchEntry,
    ResearchFeedEntry,
)
from backend.models.database.research import ResearchTopic, ResearchTopicFollow
from backend.services.papers.filters import PaperFilters
from backend.services.benchmark_trend_service import BenchmarkTrendService
from backend.services.organization_service import OrganizationService
from backend.services.public_topic_service import (
    FEATURED_AVATARS,
    FEATURED_DAYS,
    person,
)
from backend.services.research_topic_service import THRESHOLD as TOPIC_THRESHOLD
from backend.services.research_topic_service import capitalized
from backend.utils.author_photos import author_image_url

ENTITIES = {
    "task": (Task, "tasks"),
    "method": (Method, "methods"),
    "benchmark": (Dataset, "benchmark"),
    "author": (Author, "authors"),
    "organization": (Organization, "orgs"),
}

POPULAR_AUTHOR_IDS = (266, 4049, 13379, 25, 264)
POPULAR_ORGANIZATION_LIMIT = 10
POPULAR_BENCHMARK_TASKS = ("coding-agents", "image-understanding", "robotics")
POPULAR_BENCHMARKS_PER_TASK = 4
POPULAR_BENCHMARK_SECONDS = 3600
_popular_benchmarks: tuple[float, list[int]] = (0.0, [])
POPULAR_FOLLOWS_PER_KIND = 4
FOLLOWER_STACK_AVATARS = 5

POPULAR_FOLLOWS_SQL = """
WITH RECURSIVE picked AS (
 SELECT * FROM (
  SELECT kind, entity_id, count(*) followers,
   row_number() OVER (PARTITION BY kind ORDER BY count(*) DESC, entity_id) rank
  FROM research_follows WHERE kind IN ('task', 'method') GROUP BY kind, entity_id
 ) ranked WHERE rank <= :limit
), descendants(root, id) AS (
 SELECT entity_id, entity_id FROM picked WHERE kind='task'
 UNION SELECT d.root, t.id FROM tasks t JOIN descendants d ON t.parent_id=d.id
), hits AS (
 SELECT 'task'::text kind, d.root entity_id, pt.paper_id
 FROM descendants d JOIN paper_tasks pt ON pt.task_id=d.id
 UNION
 SELECT 'method', pk.entity_id, pm.paper_id
 FROM picked pk JOIN paper_methods pm ON pm.method_id=pk.entity_id WHERE pk.kind='method'
), week AS (
 SELECT DISTINCT h.kind, h.entity_id, p.id, p.trending_score
 FROM hits h JOIN papers source ON source.id=h.paper_id
 JOIN papers p ON (source.arxiv_id IS NOT NULL AND p.arxiv_id=source.arxiv_id AND p.is_latest_version)
  OR (source.arxiv_id IS NULL AND p.id=source.id)
 WHERE p.date_published >= :week
)
SELECT pk.kind, pk.entity_id, pk.followers, count(w.id) week_papers,
 (array_agg(w.id ORDER BY w.trending_score DESC NULLS LAST, w.id DESC)
  FILTER (WHERE w.id IS NOT NULL))[1] top_paper_id,
 ARRAY(SELECT u.current_username FROM research_follows f
  JOIN user_profiles u ON u.hf_subject=f.hf_subject
  LEFT JOIN research_subscriptions s ON s.hf_subject=f.hf_subject
  WHERE f.kind=pk.kind AND f.entity_id=pk.entity_id AND coalesce(s.show_as_follower, true)
  ORDER BY f.created_at, f.hf_subject LIMIT :avatars) avatars
FROM picked pk LEFT JOIN week w USING (kind, entity_id)
GROUP BY pk.kind, pk.entity_id, pk.followers
ORDER BY pk.followers DESC, pk.kind DESC, pk.entity_id
"""


def _image_urls(db: Session, kind: str, entities: list) -> dict[int, str | None]:
    """Faces for authors and logos for organizations; other kinds have none."""
    if kind == "author":
        ids = [author.id for author in entities]
        photos = {
            photo.author_id: photo
            for photo in db.scalars(
                select(AuthorPhoto).where(AuthorPhoto.author_id.in_(ids))
            )
        }
        return {a.id: author_image_url(a, photos.get(a.id)) for a in entities}
    if kind == "organization":
        return {org.id: OrganizationService.logo_url(org) for org in entities}
    return {}


def _entity_url(kind: str, entity) -> str:
    return f"/{ENTITIES[kind][1]}/{getattr(entity, 'slug', None) or entity.id}"


def _family(name: str) -> str:
    return re.split(r"[^a-z0-9]+", name.lower().strip())[0]


def popular_benchmarks(db: Session) -> list[Dataset]:
    """`rank_popular_benchmarks`, re-ranked at most hourly since every Edit feed pop-up asks for it."""
    global _popular_benchmarks
    expires, ids = _popular_benchmarks
    if time.monotonic() >= expires:
        ids = [dataset.id for dataset in rank_popular_benchmarks(db)]
        _popular_benchmarks = (time.monotonic() + POPULAR_BENCHMARK_SECONDS, ids)
    datasets = {
        dataset.id: dataset
        for dataset in db.scalars(select(Dataset).where(Dataset.id.in_(ids)))
    }
    return [datasets[i] for i in ids if i in datasets]


def rank_popular_benchmarks(db: Session) -> list[Dataset]:
    """The top benchmarks of a few flagship tasks, ranked as their task pages rank them.

    Takes turns between the tasks and keeps one benchmark per family, so RoboTwin Easy and Hard or a
    LIBERO variant do not crowd out other benchmarks.
    """
    present = set(
        db.scalars(select(Task.slug).where(Task.slug.in_(POPULAR_BENCHMARK_TASKS)))
    )
    trends = BenchmarkTrendService(db)
    ranked = [
        [
            int(row.id)
            for row in trends.get_trending_benchmarks(
                slug, limit=20, min_recent_papers=0
            ).results
        ]
        for slug in POPULAR_BENCHMARK_TASKS
        if slug in present
    ]
    datasets = {
        dataset.id: dataset
        for dataset in db.scalars(
            select(Dataset).where(Dataset.id.in_([i for ids in ranked for i in ids]))
        )
    }
    picks = [[] for _ in ranked]
    seen = set()
    for task_picks, ids in zip(picks, ranked):
        families = set()
        for dataset in (datasets[i] for i in ids if i in datasets):
            if len(task_picks) == POPULAR_BENCHMARKS_PER_TASK:
                break
            if (
                dataset.parent_dataset_id
                or dataset.id in seen
                or _family(dataset.name) in families
            ):
                continue
            task_picks.append(dataset)
            seen.add(dataset.id)
            families.add(_family(dataset.name))
    return [
        dataset for row in zip_longest(*picks) for dataset in row if dataset is not None
    ]


def popular(db: Session, now: datetime) -> list[PopularFollow]:
    """The most followed tasks and methods, most followed first, with this week's papers and the top one."""
    rows = (
        db.execute(
            text(POPULAR_FOLLOWS_SQL),
            {
                "limit": POPULAR_FOLLOWS_PER_KIND,
                "week": (now - timedelta(days=FEATURED_DAYS)).date(),
                "avatars": FEATURED_AVATARS,
            },
        )
        .mappings()
        .all()
    )
    entities = {
        (kind, entity.id): entity
        for kind in ("task", "method")
        for entity in db.scalars(
            select(ENTITIES[kind][0]).where(
                ENTITIES[kind][0].id.in_(
                    [row["entity_id"] for row in rows if row["kind"] == kind]
                )
            )
        )
    }
    papers = {
        paper.id: paper
        for paper in db.execute(
            select(DBPaper.id, DBPaper.arxiv_id, DBPaper.title).where(
                DBPaper.id.in_([row["top_paper_id"] for row in rows])
            )
        )
    }
    result = []
    for row in rows:
        entity = entities.get((row["kind"], row["entity_id"]))
        if entity is None:
            continue
        paper = papers.get(row["top_paper_id"])
        result.append(
            PopularFollow(
                kind=row["kind"],
                entity_id=entity.id,
                name=entity.name,
                url=_entity_url(row["kind"], entity),
                followers=row["followers"],
                week_papers=row["week_papers"],
                follower_avatars=[person(name) for name in row["avatars"]],
                top_paper=FeaturedTopicPaper(
                    id=paper.id, arxiv_id=paper.arxiv_id, title=paper.title
                )
                if paper
                else None,
            )
        )
    return result


def entity_followers(db: Session, kind: str, entity_id: int) -> EntityFollowers:
    """The follower count of one followable entity and the earliest followers who show their avatar."""
    match = (ResearchFollow.kind == kind, ResearchFollow.entity_id == entity_id)
    avatars = db.scalars(
        select(UserProfile.current_username)
        .join(ResearchFollow, ResearchFollow.hf_subject == UserProfile.hf_subject)
        .outerjoin(
            ResearchSubscription,
            ResearchSubscription.hf_subject == UserProfile.hf_subject,
        )
        .where(*match, func.coalesce(ResearchSubscription.show_as_follower, True))
        .order_by(ResearchFollow.created_at, ResearchFollow.hf_subject)
        .limit(FOLLOWER_STACK_AVATARS)
    ).all()
    return EntityFollowers(
        followers=db.scalar(select(func.count()).where(*match)),
        follower_avatars=[person(name) for name in avatars],
    )


def suggestions(db: Session) -> FollowSuggestions:
    authors = {
        a.id: a
        for a in db.scalars(select(Author).where(Author.id.in_(POPULAR_AUTHOR_IDS)))
    }
    ordered_authors = [authors[i] for i in POPULAR_AUTHOR_IDS if i in authors]
    organizations = db.scalars(
        select(Organization)
        .where(Organization.display_order.is_not(None))
        .order_by(Organization.display_order, Organization.id)
        .limit(POPULAR_ORGANIZATION_LIMIT)
    ).all()
    groups = {}
    for kind, entities in (
        ("author", ordered_authors),
        ("organization", organizations),
        ("benchmark", popular_benchmarks(db)),
    ):
        images = _image_urls(db, kind, entities)
        groups[kind] = [
            FollowSuggestion(
                entity_id=entity.id,
                name=entity.name,
                url=_entity_url(kind, entity),
                image_url=images.get(entity.id),
            )
            for entity in entities
        ]
    return FollowSuggestions(
        authors=groups["author"],
        organizations=groups["organization"],
        benchmarks=groups["benchmark"],
    )


def follows(db: Session, subject: str) -> list[FollowView]:
    rows = db.scalars(
        select(ResearchFollow)
        .where(ResearchFollow.hf_subject == subject)
        .order_by(ResearchFollow.kind, ResearchFollow.entity_id)
    ).all()
    result = []
    for kind, (model, _route) in ENTITIES.items():
        group = [row for row in rows if row.kind == kind]
        entities = (
            {
                e.id: e
                for e in db.scalars(
                    select(model).where(model.id.in_([r.entity_id for r in group]))
                )
            }
            if group
            else {}
        )
        images = _image_urls(db, kind, list(entities.values()))
        parents = _parent_slugs(db, list(entities.values())) if kind == "task" else {}
        for row in group:
            entity = entities.get(row.entity_id)
            if entity:
                result.append(
                    FollowView(
                        kind=kind,
                        entity_id=row.entity_id,
                        name=entity.name,
                        url=_entity_url(kind, entity),
                        created_at=row.created_at,
                        image_url=images.get(entity.id),
                        parent_slug=parents.get(entity.parent_id)
                        if kind == "task"
                        else None,
                    )
                )
    return result


def _parent_slugs(db: Session, tasks: list) -> dict[int, str]:
    ids = {task.parent_id for task in tasks if task.parent_id}
    if not ids:
        return {}
    return dict(db.execute(select(Task.id, Task.slug).where(Task.id.in_(ids))).all())


class Interest(NamedTuple):
    kind: str
    entity_id: int
    name: str


def interests(db: Session, subject: str) -> dict[tuple[str, int], Interest]:
    """Entity follows plus the account's free-text topics, named as reasons show them."""
    found = {
        (f.kind, f.entity_id): Interest(f.kind, f.entity_id, f.name)
        for f in follows(db, subject)
    }
    for topic in db.scalars(
        select(ResearchTopic)
        .join(ResearchTopicFollow, ResearchTopicFollow.topic_id == ResearchTopic.id)
        .where(ResearchTopicFollow.hf_subject == subject)
    ):
        name = capitalized(topic.label or topic.text)
        short = name if len(name) <= 80 else name[:79].rstrip() + "…"
        found["topic", topic.id] = Interest("topic", topic.id, f"\u201c{short}\u201d")
    return found


def set_follow(
    db: Session, subject: str, kind: str, entity_id: int, enabled: bool
) -> None:
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:subject, 914))"),
        {"subject": subject},
    )
    key = (subject, kind, entity_id)
    existing = db.get(ResearchFollow, key)
    if not enabled:
        if existing:
            db.delete(existing)
        db.commit()
        return
    model, _ = ENTITIES[kind]
    if db.get(model, entity_id) is None:
        raise HTTPException(404, "Interest not found")
    if existing is None:
        if len(follows(db, subject)) >= 100:
            raise HTTPException(409, "You can follow up to 100 interests")
        db.add(ResearchFollow(hf_subject=subject, kind=kind, entity_id=entity_id))
    db.commit()


def subscription(db: Session, subject: str) -> ResearchSubscription:
    db.execute(
        insert(ResearchSubscription)
        .values(
            hf_subject=subject,
            enabled=False,
            unsubscribe_token=secrets.token_urlsafe(32),
        )
        .on_conflict_do_nothing()
    )
    db.flush()
    return db.get(ResearchSubscription, subject)


def default_email_on(
    db: Session, subject: str, email: str | None, now: datetime
) -> None:
    """Turn the weekly email on for an account that follows something and never had it on.

    Opting in sets ``opted_in_at`` and turning the email off keeps it, so an
    account that switched the email off or unsubscribed is never re-enabled.
    """
    sub = subscription(db, subject)
    db.refresh(sub, with_for_update=True)
    follows_something = db.scalar(
        select(exists().where(ResearchFollow.hf_subject == subject))
    ) or db.scalar(select(exists().where(ResearchTopicFollow.hf_subject == subject)))
    if (
        email
        and not sub.enabled
        and sub.opted_in_at is None
        and follows_something
        and not suppressed(db, email)
    ):
        sub.enabled, sub.email, sub.opted_in_at = True, email, now
    db.commit()


def suppressed(db: Session, email: str | None) -> bool:
    return bool(email and db.get(ResearchSuppression, email.lower()))


def short_summary(tldr: str | None, abstract: str | None) -> str:
    words = re.sub(r"\s+", " ", tldr or abstract or "").strip().split()
    if len(words) <= 60:
        return " ".join(words)
    head = " ".join(words[:60])
    endings = list(re.finditer(r'[.!?](?:["\u201d])?(?=\s|$)', head))
    if endings and endings[-1].end() >= len(head) // 2:
        return head[: endings[-1].end()]
    return head.rstrip(".,;:") + "…"


def diverse(
    entries: list[ResearchEntry], limit: int, rotation: int | None = None
) -> list[ResearchEntry]:
    """Round-robin digest interests; within each prefer strength, date, popularity."""
    ranked = sorted(
        entries,
        key=lambda e: (
            -e.strength,
            -int(e.published.replace("-", "")),
            -e.popularity,
            e.paper_key,
        ),
    )
    interests = sorted({interest for entry in ranked for interest in entry.interests})
    if not interests:
        return []
    if rotation is None:
        positions = {entry.paper_key: index for index, entry in enumerate(ranked)}
        interests.sort(
            key=lambda interest: min(
                positions[e.paper_key] for e in ranked if interest in e.interests
            )
        )
    else:
        offset = rotation % len(interests)
        interests = interests[offset:] + interests[:offset]
    queues = {
        interest: [e for e in ranked if interest in e.interests]
        for interest in interests
    }
    selected, seen = [], set()
    while len(selected) < limit:
        progress = False
        for interest in interests:
            queue = queues[interest]
            while queue and queue[0].paper_key in seen:
                queue.pop(0)
            if queue:
                entry = queue.pop(0)
                seen.add(entry.paper_key)
                selected.append(entry)
                progress = True
                if len(selected) == limit:
                    break
        if not progress:
            break
    return selected


MATCH_SQL = """
WITH RECURSIVE interests AS (
 SELECT kind,entity_id,created_at FROM research_follows WHERE hf_subject=:subject
 UNION ALL
 SELECT 'topic',topic_id,created_at FROM research_topic_follows WHERE hf_subject=:subject
), descendants(root,id) AS (
 SELECT entity_id,entity_id FROM interests WHERE kind='task'
 UNION SELECT d.root,t.id FROM tasks t JOIN descendants d ON t.parent_id=d.id
), hits AS (
 SELECT 'task'::text kind,d.root entity_id,pt.paper_id,
        CASE WHEN d.root=pt.task_id THEN 2 ELSE 1 END strength
 FROM descendants d JOIN paper_tasks pt ON pt.task_id=d.id
 UNION ALL
 SELECT 'method',i.entity_id,pm.paper_id,2 FROM interests i
 JOIN paper_methods pm ON pm.method_id=i.entity_id WHERE i.kind='method'
 UNION ALL
 SELECT 'author',i.entity_id,pa.paper_id,2 FROM interests i
 JOIN paper_authors pa ON pa.author_id=i.entity_id WHERE i.kind='author'
 UNION ALL
 SELECT 'organization',i.entity_id,po.paper_id,2 FROM interests i
 JOIN paper_organizations po ON po.organization_id=i.entity_id WHERE i.kind='organization'
 UNION ALL
 SELECT 'benchmark',i.entity_id,e.paper_id,2 FROM interests i
 JOIN evaluations e ON e.dataset_id=i.entity_id WHERE i.kind='benchmark'
 UNION ALL
 SELECT 'topic',i.entity_id,v.paper_id,2 FROM interests i
 JOIN research_topic_verdicts v ON v.topic_id=i.entity_id AND v.score>=:topic_threshold
 WHERE i.kind='topic'
 UNION ALL
 SELECT 'topic',i.entity_id,pv.paper_id,2 FROM interests i
 JOIN research_topics t ON t.id=i.entity_id AND t.backfill_status<>'done'
 JOIN research_topic_previews pv ON pv.topic_id=t.id
 WHERE i.kind='topic'
)
SELECT DISTINCT h.kind,h.entity_id,h.strength,i.created_at followed_at,
 p.id,p.arxiv_id,p.title,p.abstract,p.tldr,
 COALESCE((SELECT min(v.date_published) FROM papers v WHERE v.arxiv_id=p.arxiv_id),p.date_published) date_published,
 p.trending_score,p.thumbnail_url,
 CASE WHEN p.arxiv_id IS NULL THEN 'paper:' || p.id ELSE 'arxiv:' || p.arxiv_id END paper_key
FROM hits h JOIN interests i USING(kind,entity_id)
JOIN papers source ON source.id=h.paper_id
JOIN papers p ON (source.arxiv_id IS NOT NULL AND p.arxiv_id=source.arxiv_id AND p.is_latest_version)
 OR (source.arxiv_id IS NULL AND p.id=source.id)
WHERE p.date_published BETWEEN :cutoff AND :today
AND NOT EXISTS (SELECT 1 FROM papers old WHERE old.arxiv_id=p.arxiv_id AND old.date_published<:cutoff)
"""


NEW_COUNT_LIMIT = 100


def new_paper_cutoff(now: datetime, since: datetime) -> date:
    """Earliest publication date a paper added after ``since`` can count as new."""
    return max(since - timedelta(days=7), now - timedelta(days=30)).date()


def new_paper_count(db: Session, subject: str, now: datetime, since: datetime) -> int:
    """Following-feed papers added to the catalog after ``since``, capped at NEW_COUNT_LIMIT."""
    cutoff = new_paper_cutoff(now, since)
    matches = (
        text(MATCH_SQL)
        .bindparams(
            subject=subject,
            today=now.date(),
            cutoff=cutoff,
            topic_threshold=TOPIC_THRESHOLD,
        )
        .columns(column("id", Integer))
        .subquery("matches")
    )
    new_ids = (
        select(DBPaper.id)
        .where(DBPaper.id.in_(select(matches.c.id)), DBPaper.created_at > since)
        .limit(NEW_COUNT_LIMIT)
        .subquery()
    )
    return db.scalar(select(func.count()).select_from(new_ids))


def matching_entries(
    db: Session,
    subject: str,
    now: datetime,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    opted_in_at: datetime | None = None,
    cutoff: date | None = None,
    until: date | None = None,
    paper_ids: list[int] | None = None,
) -> list[ResearchEntry]:
    """Match follows to papers published from ``cutoff`` (default 30 days ago) to ``until``."""
    cutoff = cutoff or (now - timedelta(days=30)).date()
    until = until or now.date()
    interest_map = interests(db, subject)
    if not interest_map:
        return []
    entries, strengths = {}, {}
    events = {}
    if window_start is not None:
        for row in db.execute(
            text("""SELECT r.*, e.metrics, e.model_name, d.name dataset_name
            FROM research_events r LEFT JOIN evaluations e ON e.id=r.evaluation_id
            LEFT JOIN datasets d ON d.id=r.dataset_id
            WHERE r.discovered_at >= :start AND r.discovered_at < :end
            AND (r.evaluation_id IS NULL OR e.id IS NOT NULL)"""),
            {"start": window_start, "end": window_end},
        ).mappings():
            events.setdefault(row["paper_key"], []).append(row)
    match_sql = (
        MATCH_SQL if paper_ids is None else MATCH_SQL + "AND p.id = ANY(:paper_ids)"
    )
    for row in db.execute(
        text(match_sql),
        {
            "subject": subject,
            "today": until,
            "cutoff": cutoff,
            "paper_ids": paper_ids,
            "topic_threshold": TOPIC_THRESHOLD,
        },
    ).mappings():
        interest = interest_map.get((row["kind"], row["entity_id"]))
        if interest is None:
            continue
        key = row["paper_key"]
        eligible = []
        if window_start is not None:
            threshold = max(row["followed_at"], opted_in_at or row["followed_at"])
            eligible = [
                e
                for e in events.get(key, [])
                if e["discovered_at"] > threshold
                and (
                    e["evaluation_id"] is None
                    or (
                        row["kind"] == "benchmark"
                        and e["dataset_id"] == row["entity_id"]
                    )
                )
            ]
            if not eligible:
                continue
        entry = entries.setdefault(
            key,
            ResearchEntry(
                paper_key=key,
                title=row["title"],
                url=f"/paper/{row['arxiv_id'] or row['id']}",
                summary=short_summary(row["tldr"], row["abstract"]),
                published=row["date_published"].isoformat(),
                popularity=float(row["trending_score"] or 0),
                thumbnail_url=row["thumbnail_url"],
            ),
        )
        interest_key = f"{interest.kind}:{interest.entity_id}"
        reason = interest.name + (" (subtask)" if row["strength"] == 1 else "")
        previous = strengths.get((key, interest_key), 0)
        if row["strength"] > previous:
            if previous:
                index = entry.reasons.index(interest.name + " (subtask)")
                entry.reasons[index] = reason
            else:
                entry.interests.append(interest_key)
                entry.reasons.append(reason)
            entry.strength += row["strength"] - previous
            strengths[key, interest_key] = row["strength"]
        for event in eligible:
            if event["event_key"] not in entry.events:
                entry.events.append(event["event_key"])
                if event["evaluation_id"]:
                    entry.scores.append(
                        {
                            "benchmark": event["dataset_name"],
                            "model": event["model_name"],
                            "metrics": event["metrics"],
                        }
                    )
    if window_start is None and entries:
        benchmark_ids = [i for (k, i) in interest_map if k == "benchmark"]
        if benchmark_ids:
            for row in db.execute(
                text("""SELECT e.metrics,e.model_name,d.name,
                CASE WHEN p.arxiv_id IS NULL THEN 'paper:' || p.id ELSE 'arxiv:' || p.arxiv_id END paper_key
                FROM evaluations e JOIN datasets d ON d.id=e.dataset_id JOIN papers p ON p.id=e.paper_id
                WHERE e.dataset_id=ANY(:ids) AND p.date_published BETWEEN :cutoff AND :today"""),
                {"ids": benchmark_ids, "cutoff": cutoff, "today": until},
            ).mappings():
                if row["paper_key"] in entries:
                    score = {
                        "benchmark": row["name"],
                        "model": row["model_name"],
                        "metrics": row["metrics"],
                    }
                    if score not in entries[row["paper_key"]].scores:
                        entries[row["paper_key"]].scores.append(score)
    return list(entries.values())


def feed_entries(
    db: Session,
    subject: str,
    now: datetime,
    offset: int,
    limit: int,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    all_time: bool = False,
    has_code: bool = False,
    has_hf_artifacts: bool = False,
    topic_only: bool = False,
    topic_ids: Sequence[int] = (),
    follows: Sequence[tuple[str, int]] = (),
    added_after: datetime | None = None,
) -> list[ResearchFeedEntry]:
    """Filter and rank matches like the home feed, then explain only the returned page.

    ``added_after`` lists exactly the papers ``new_paper_count`` counts, newest first,
    in place of the publication-date window.
    """
    from backend.services.papers.service import PaperService

    if added_after is not None:
        cutoff, until = new_paper_cutoff(now, added_after), now.date()
    else:
        cutoff = (
            date.min if all_time else start_date or (now - timedelta(days=30)).date()
        )
        until = min(end_date or now.date(), now.date())
    matches = (
        text(MATCH_SQL)
        .bindparams(
            subject=subject,
            today=until,
            cutoff=cutoff,
            topic_threshold=TOPIC_THRESHOLD,
        )
        .columns(
            column("id", Integer), column("kind", String), column("entity_id", Integer)
        )
        .subquery("matches")
    )
    matched_ids = select(matches.c.id)
    selected = [
        and_(matches.c.kind == kind, matches.c.entity_id == entity_id)
        for kind, entity_id in follows
    ]
    if topic_ids:
        selected.append(
            and_(matches.c.kind == "topic", matches.c.entity_id.in_(topic_ids))
        )
    if selected:
        matched_ids = matched_ids.where(or_(*selected))
    elif topic_only:
        matched_ids = matched_ids.where(matches.c.kind == "topic")
    service = PaperService(db)
    query = PaperFilters(
        latest_only=False, has_code=has_code, has_hf_artifacts=has_hf_artifacts
    ).apply(db.query(DBPaper).filter(DBPaper.id.in_(matched_ids)))
    if added_after is not None:
        query = query.filter(DBPaper.created_at > added_after).order_by(
            DBPaper.created_at.desc(), DBPaper.id.desc()
        )
    else:
        query = service.apply_scoped_trending_order(query)
    rows = query.offset(offset).limit(limit).all()
    if not rows:
        return []
    entries = {
        e.paper_key: e
        for e in matching_entries(
            db, subject, now, cutoff=cutoff, until=until, paper_ids=[r.id for r in rows]
        )
    }
    added_at = {str(row.id): row.created_at for row in rows}
    papers = service.presenter.hydrate_cards(rows, include_resources=True)
    return [
        ResearchFeedEntry(
            **entries[
                f"arxiv:{p.arxiv_id}" if p.arxiv_id else f"paper:{p.id}"
            ].model_dump(),
            paper=p,
            added_at=added_at[p.id],
        )
        for p in papers
    ]
