"""Research privacy, discovery, ranking and delivery contracts.

Postgres cases run only against an explicitly disposable test database with the
research migration installed. Provider calls are always mocked.
"""

import base64
import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.database.connection import db_manager, get_database_session
from backend.models.database import (
    TaskDataset,
    Paper,
    Task,
    Method,
    Dataset,
    Author,
    Organization,
    Evaluation,
)
from backend.models.database.resources import HfArtifact, PaperRepository, Repository
from backend.models.database.identity import UserProfile
from backend.models.database.research import (
    ResearchFollow,
    ResearchSubscription,
    ResearchDigest,
)
from backend.models.research import ResearchEntry
from backend.routers import research
from backend.services import research_follow_service as follows
from backend.services import research_delivery_service as delivery
from backend.utils.auth import require_user

UTC = timezone.utc


@pytest.fixture
def db():
    if os.environ.get("PWC_TEST_DATABASE") != "1":
        pytest.skip("Requires explicit disposable PostgreSQL database")
    assert "test" in db_manager.settings.db_name
    with db_manager.engine.connect() as connection:
        transaction = connection.begin()
        with Session(
            bind=connection, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
        transaction.rollback()


@pytest.fixture
def now():
    return datetime.now(UTC)


def paper(db, now, suffix="1", days=1, **kwargs):
    row = Paper(
        title="Research " + suffix,
        arxiv_id="9912." + suffix,
        date_published=(now - timedelta(days=days)).date(),
        is_latest_version=True,
        abstract="An abstract.",
        **kwargs,
    )
    db.add(row)
    db.flush()
    return row


def follow(db, kind, entity, when, subject="alice"):
    db.add(
        ResearchFollow(
            hf_subject=subject, kind=kind, entity_id=entity.id, created_at=when
        )
    )
    db.flush()


def tagged(db, p, t):
    db.execute(
        text(
            "INSERT INTO paper_tasks(paper_id,task_id,source) VALUES (:p,:t,'manual')"
        ),
        {"p": p.id, "t": t.id},
    )


def entry(key, interests, strength=2, published="2026-10-10"):
    return ResearchEntry(
        paper_key=key,
        title=key,
        url="/paper/1",
        summary="",
        published=published,
        interests=interests,
        strength=strength,
    )


def test_summary_fallback_sentence_boundary_and_cap():
    assert follows.short_summary(None, "Abstract fallback.") == "Abstract fallback."
    assert follows.short_summary("TLDR.", "abstract") == "TLDR."
    summary = " ".join(["word"] * 40) + ". " + " ".join(["rest"] * 40)
    assert follows.short_summary(summary, None).endswith(".")
    assert len(follows.short_summary(summary, None).split()) == 40
    assert len(follows.short_summary(" ".join(["word"] * 80), None).split()) == 60


def test_diversity_strength_dedup_and_weekly_rotation():
    rows = [entry("multi", ["a", "b"], 4), entry("a", ["a"]), entry("b", ["b"])]
    assert [e.paper_key for e in follows.diverse(rows, 3)] == ["multi", "b", "a"]
    rows = [entry(str(i), [str(i)]) for i in range(25)]
    first = {e.paper_key for e in follows.diverse(rows, 20, 0)}
    second = {e.paper_key for e in follows.diverse(rows, 20, 20)}
    assert len(first) == 20 and len(first | second) == 25
    assert (
        follows.diverse([entry("inherited", ["x"], 1), entry("direct", ["x"], 2)], 1)[
            0
        ].paper_key
        == "direct"
    )


def test_weekly_window_is_monday_eight_utc():
    start, end = delivery.weekly_window(datetime(2026, 10, 12, 8, tzinfo=UTC))
    assert end == datetime(2026, 10, 12, 8, tzinfo=UTC)
    assert end - start == timedelta(days=7)
    assert delivery.weekly_window(end - timedelta(seconds=1))[1] == start


def test_delivery_requires_all_gates(monkeypatch):
    settings = dict(
        research_email_enabled=True,
        resend_api_key="test",
        resend_from="test@example.com",
        resend_domain_verified=True,
        resend_webhook_secret="test",
        resend_webhooks_ready=True,
        environment="production",
    )
    for gate in list(settings):
        values = settings | {gate: False if isinstance(settings[gate], bool) else ""}
        monkeypatch.setattr(delivery, "get_settings", lambda: SimpleNamespace(**values))
        assert not delivery.delivery_ready()
    monkeypatch.setattr(delivery, "get_settings", lambda: SimpleNamespace(**settings))
    assert delivery.delivery_ready()


def test_webhook_signatures_and_replays():
    body = json.dumps(
        {"type": "email.bounced", "data": {"to": ["a@example.com"]}}
    ).encode()
    key = b"a secret key"
    stamp = "1000"
    signature = base64.b64encode(
        hmac.new(key, b"id.1000." + body, hashlib.sha256).digest()
    ).decode()
    headers = {
        "svix-id": "id",
        "svix-timestamp": stamp,
        "svix-signature": "v1," + signature,
    }
    secret = "whsec_" + base64.b64encode(key).decode()
    assert (
        delivery.verify_webhook(body, headers, secret, now=1000)["type"]
        == "email.bounced"
    )
    with pytest.raises(ValueError):
        delivery.verify_webhook(body + b" ", headers, secret, now=1000)
    with pytest.raises(ValueError):
        delivery.verify_webhook(body, headers, secret, now=1400)


def test_html_escapes_catalog_content():
    e = entry("x", ["a"])
    e.title = "<script>bad</script>"
    e.summary = "<img src=x>"
    rendered = delivery.render_digest([e], "safe-token")
    assert "<script>" not in rendered["html"]
    assert "&lt;script&gt;" in rendered["html"]
    assert rendered["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_digest_template_summarizes_the_week_and_links_settings():
    e = entry("x", ["a"])
    e.title, e.url, e.summary, e.reasons = "A paper", "/paper/1", "Short.", ["Agents"]
    e.scores = [{"benchmark": "SWE-bench", "model": "M", "metrics": {"Accuracy": 71.2}}]
    start = datetime(2026, 10, 5, 8, tzinfo=UTC)
    rendered = delivery.render_digest([e], "tok", start, start + timedelta(days=7))
    assert rendered["subject"] == "Your weekly research digest: 1 new paper"
    assert "1 new paper from what you follow, Oct 5 – Oct 11, 2026." in rendered["text"]
    assert "AGENTS (1 paper)" in rendered["text"]
    assert "SWE-bench · M: Accuracy 71.2" in rendered["html"]
    assert 'href="https://paperswithcode.co/settings"' in rendered["html"]
    assert "/api/v1/research/unsubscribe/tok" in rendered["html"]


def test_digest_cards_show_absolute_thumbnails_when_present():
    with_thumb, without = entry("x", ["a"]), entry("y", ["a"])
    with_thumb.title, with_thumb.url = "Thumbed", "/paper/1"
    with_thumb.thumbnail_url = "/api/thumbnails/2611_1_v1.jpg?fit=fit9&v=2"
    without.title, without.url = "Bare", "/paper/2"
    without.thumbnail_url = "javascript:alert(1)"
    rendered = delivery.render_digest([with_thumb, without], "tok")["html"]
    assert (
        'src="https://paperswithcode.co/api/thumbnails/2611_1_v1.jpg?fit=fit9&amp;v=2"'
        in rendered
    )
    assert rendered.count("<img") == 1
    assert "javascript:" not in rendered


def test_descendants_privacy_methods_and_canonical_versions(db, now):
    parent = Task(name="Parent")
    db.add(parent)
    db.flush()
    child = Task(name="Child", parent_id=parent.id)
    method = Method(name="Method")
    db.add_all([child, method])
    db.flush()
    p = paper(db, now, version="v1")
    tagged(db, p, child)
    db.execute(
        text("INSERT INTO paper_methods(paper_id,method_id) VALUES (:p,:m)"),
        {"p": p.id, "m": method.id},
    )
    p.is_latest_version = False
    db.flush()
    latest = paper(db, now, version="v2")
    tagged(db, latest, parent)
    follow(db, "task", parent, now - timedelta(days=2))
    follow(db, "method", method, now - timedelta(days=2))
    matches = follows.matching_entries(db, "alice", now)
    assert len(matches) == 1 and matches[0].strength == 4
    assert set(matches[0].reasons) == {"Parent", "Method"}
    assert follows.matching_entries(db, "bob", now) == []
    assert (
        len(
            db.execute(
                text("SELECT * FROM research_events WHERE paper_key=:k"),
                {"k": matches[0].paper_key},
            ).all()
        )
        == 1
    )


def test_follows_carry_a_subtasks_parent_slug(db, now):
    parent = Task(name="Parent", slug="parent-task")
    db.add(parent)
    db.flush()
    child = Task(name="Child", slug="child-task", parent_id=parent.id)
    db.add(child)
    db.flush()
    follow(db, "task", parent, now)
    follow(db, "task", child, now)
    listed = {f.name: f.parent_slug for f in follows.follows(db, "alice")}
    assert listed == {"Parent": None, "Child": "parent-task"}


def test_popular_ranks_tasks_and_methods_with_this_weeks_papers(db, now, monkeypatch):
    monkeypatch.setattr(follows, "POPULAR_FOLLOWS_PER_KIND", 1)
    parent = Task(name="Robotics", slug="robotics-popular")
    quiet = Task(name="Quiet", slug="quiet-popular")
    method = Method(name="GRPO popular", slug="grpo-popular")
    db.add_all([parent, quiet, method])
    db.flush()
    child = Task(name="Grasping", slug="grasping-popular", parent_id=parent.id)
    db.add(child)
    db.add_all(
        UserProfile(hf_subject=name, current_username=name)
        for name in ("alice", "bob", "carol")
    )
    db.flush()
    db.add(
        ResearchSubscription(
            hf_subject="bob", unsubscribe_token="bob-token", show_as_follower=False
        )
    )
    for subject in ("alice", "bob", "carol"):
        follow(db, "task", parent, now, subject)
    follow(db, "task", quiet, now, "alice")
    follow(db, "method", method, now, "alice")
    old = paper(db, now, "71", days=30, trending_score=9.0)
    low = paper(db, now, "72", trending_score=1.0)
    top = paper(db, now, "73", trending_score=5.0)
    tagged(db, old, parent)
    tagged(db, low, parent)
    tagged(db, top, child)
    db.flush()
    cards = follows.popular(db, now)
    assert [(c.kind, c.name, c.followers) for c in cards] == [
        ("task", "Robotics", 3),
        ("method", "GRPO popular", 1),
    ]
    assert cards[0].url == "/tasks/robotics-popular"
    assert cards[0].week_papers == 2
    assert cards[0].top_paper.id == top.id
    assert [a.username for a in cards[0].follower_avatars] == ["alice", "carol"]
    assert cards[1].week_papers == 0 and cards[1].top_paper is None


def test_entity_followers_count_everyone_and_show_the_earliest_visible(
    db, now, monkeypatch
):
    monkeypatch.setattr(follows, "FOLLOWER_STACK_AVATARS", 2)
    benchmark = Dataset(name="Followed bench", slug="followed-bench")
    other = Dataset(name="Unfollowed bench", slug="unfollowed-bench")
    db.add_all([benchmark, other])
    db.add_all(
        UserProfile(hf_subject=name, current_username=name + "-hf")
        for name in ("alice", "bob", "carol", "dave")
    )
    db.flush()
    db.add(
        ResearchSubscription(
            hf_subject="alice", unsubscribe_token="alice-token", show_as_follower=False
        )
    )
    for minutes, subject in enumerate(("alice", "bob", "carol", "dave")):
        follow(db, "benchmark", benchmark, now + timedelta(minutes=minutes), subject)
    follow(db, "method", other, now, "bob")
    app = FastAPI()
    app.include_router(research.router)
    app.dependency_overrides[get_database_session] = lambda: db
    client = TestClient(app)
    response = client.get(f"/research/follows/benchmark/{benchmark.id}/followers")
    assert response.headers["cache-control"] == "no-cache"
    assert response.json() == {
        "followers": 4,
        "follower_avatars": [
            {"username": "bob-hf", "avatar_url": "/api/v1/research/avatars/bob-hf"},
            {
                "username": "carol-hf",
                "avatar_url": "/api/v1/research/avatars/carol-hf",
            },
        ],
    }
    assert client.get(f"/research/follows/benchmark/{other.id}/followers").json() == {
        "followers": 0,
        "follower_avatars": [],
    }
    assert client.get("/research/follows/paper/1/followers").status_code == 422


def test_all_entity_types_and_feed_backfill_not_email(db, now):
    p = paper(db, now)
    author = Author(name="Author")
    org = Organization(name="Org", slug="org")
    task = Task(name="Task")
    dataset = Dataset(name="Benchmark")
    db.add_all([author, org, task, dataset])
    db.flush()
    db.execute(
        text(
            "INSERT INTO paper_authors(paper_id,author_id,author_order) VALUES (:p,:a,1)"
        ),
        {"p": p.id, "a": author.id},
    )
    db.execute(
        text(
            "INSERT INTO paper_organizations(paper_id,organization_id,source) VALUES (:p,:o,'manual')"
        ),
        {"p": p.id, "o": org.id},
    )
    db.add(
        Evaluation(
            paper_id=p.id,
            task_id=task.id,
            dataset_id=dataset.id,
            metrics={"Accuracy": 90},
            model_name="M",
        )
    )
    db.flush()
    for kind, obj in [
        ("author", author),
        ("organization", org),
        ("benchmark", dataset),
    ]:
        follow(db, kind, obj, now + timedelta(minutes=1))
    matches = follows.matching_entries(db, "alice", now + timedelta(minutes=2))
    assert (
        len(matches) == 1 and matches[0].strength == 6 and len(matches[0].scores) == 1
    )
    assert (
        follows.matching_entries(
            db,
            "alice",
            now + timedelta(minutes=2),
            window_start=now - timedelta(days=7),
            window_end=now + timedelta(minutes=2),
        )
        == []
    )


def test_cutoffs_unknown_future_and_old_revision(db, now):
    t = Task(name="Task")
    db.add(t)
    db.flush()
    follow(db, "task", t, now - timedelta(days=40))
    for suffix, days in [("1", 30), ("2", 31), ("3", -1)]:
        tagged(db, paper(db, now, suffix, days=days), t)
    unknown = Paper(title="Unknown", arxiv_id="9912.unknown", is_latest_version=True)
    db.add(unknown)
    db.flush()
    tagged(db, unknown, t)
    old = paper(db, now, "4", days=50, version="v1")
    old.is_latest_version = False
    db.flush()
    tagged(db, paper(db, now, "4", days=0, version="v2"), t)
    matches = follows.matching_entries(db, "alice", now)
    assert [m.paper_key for m in matches] == ["arxiv:9912.1"]


def test_new_results_not_corrections_or_reinsertions(db, now):
    t = Task(name="Task")
    d = Dataset(name="Benchmark")
    db.add_all([t, d])
    db.flush()
    follow(db, "benchmark", d, now - timedelta(days=3))
    p = paper(db, now)
    db.execute(
        text("UPDATE research_events SET discovered_at=:old WHERE paper_id=:p"),
        {"old": now - timedelta(days=8), "p": p.id},
    )
    e = Evaluation(
        paper_id=p.id,
        task_id=t.id,
        dataset_id=d.id,
        model_name="M",
        metrics={"Accuracy": 25},
    )
    db.add(e)
    db.flush()
    end = now + timedelta(minutes=1)
    matches = follows.matching_entries(
        db, "alice", end, window_start=now - timedelta(days=7), window_end=end
    )
    assert len(matches) == 1 and matches[0].scores[0]["metrics"] == {"Accuracy": 25}
    count = db.scalar(text("SELECT count(*) FROM research_events"))
    e.metrics = {"Accuracy": 26}
    db.flush()
    assert db.scalar(text("SELECT count(*) FROM research_events")) == count
    db.delete(e)
    db.flush()
    db.add(
        Evaluation(
            paper_id=p.id,
            task_id=t.id,
            dataset_id=d.id,
            model_name="M",
            metrics={"Accuracy": 27},
        )
    )
    db.flush()
    assert db.scalar(text("SELECT count(*) FROM research_events")) == count
    corrected = follows.matching_entries(
        db, "alice", end, window_start=now - timedelta(days=7), window_end=end
    )
    assert corrected[0].scores[0]["metrics"] == {"Accuracy": 27}
    assert (
        follows.matching_entries(
            db,
            "alice",
            end + timedelta(days=7),
            window_start=end,
            window_end=end + timedelta(days=7),
        )
        == []
    )


def test_api_ownership_optin_and_unsubscribe(db, now, monkeypatch):
    app = FastAPI()
    app.include_router(research.router)
    app.dependency_overrides[get_database_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: {"hf_subject": "alice"}
    monkeypatch.setattr(
        research,
        "decode_request_session",
        lambda request: {
            "sub": "alice",
            "email": "Alice@example.com",
            "email_verified": True,
        },
    )
    t = Task(name="Task")
    db.add(t)
    db.flush()
    follow(db, "task", t, now, "bob")
    client = TestClient(app)
    assert client.get("/me/follows").json() == []
    assert client.put(f"/me/follows/task/{t.id}").status_code == 204
    assert len(client.get("/me/follows").json()) == 1
    assert client.get(f"/me/following?follow=task:{t.id}").status_code == 200
    assert client.get("/me/following?follow=topic:1").status_code == 422
    several = f"/me/following?follow=task:{t.id}&follow=method:1&topic_id=1&topic_id=2"
    assert client.get(several).status_code == 200
    assert client.delete(f"/me/follows/task/{t.id}").status_code == 204
    assert db.get(ResearchFollow, ("bob", "task", t.id)) is not None
    assert client.get("/me/research-email").json()["enabled"] is True
    assert (
        client.put("/me/research-email", json={"enabled": True}).json()["email"]
        == "alice@example.com"
    )
    sub = db.get(ResearchSubscription, "alice")
    assert (
        client.get("/research/unsubscribe/" + sub.unsubscribe_token).status_code == 200
    )
    assert sub.enabled
    client.post("/research/unsubscribe/" + sub.unsubscribe_token)
    assert not sub.enabled
    monkeypatch.setattr(
        research,
        "decode_request_session",
        lambda request: {"email": "spoof@example.com", "email_verified": False},
    )
    assert client.put("/me/research-email", json={"enabled": True}).status_code == 409


def test_weekly_email_defaults_on_once_and_respects_opt_out(db, monkeypatch):
    app = FastAPI()
    app.include_router(research.router)
    app.dependency_overrides[get_database_session] = lambda: db
    user = {"hf_subject": "alice"}
    app.dependency_overrides[require_user] = lambda: user
    session = {"email": "Alice@example.com", "email_verified": True}
    monkeypatch.setattr(research, "decode_request_session", lambda request: session)
    first, second = Task(name="First"), Task(name="Second")
    db.add_all([first, second])
    db.flush()
    client = TestClient(app)
    assert client.get("/me/research-email").json()["enabled"] is False
    assert client.put(f"/me/follows/task/{first.id}").status_code == 204
    prefs = client.get("/me/research-email").json()
    assert prefs["enabled"] is True and prefs["email"] == "alice@example.com"
    assert db.get(ResearchSubscription, "alice").opted_in_at is not None
    client.put("/me/research-email", json={"enabled": False})
    assert client.put(f"/me/follows/task/{second.id}").status_code == 204
    assert client.get("/me/following").status_code == 200
    assert client.get("/me/research-email").json()["enabled"] is False
    user["hf_subject"] = "bob"
    session = {"email": "bob@example.com", "email_verified": False}
    assert client.put(f"/me/follows/task/{first.id}").status_code == 204
    assert client.get("/me/research-email").json()["enabled"] is False


def test_retry_outbox_payload_suppression_and_expiry(db, now, monkeypatch):
    monkeypatch.setattr(delivery, "delivery_ready", lambda: True)
    monkeypatch.setattr(
        delivery, "get_settings", lambda: SimpleNamespace(resend_api_key="test")
    )
    _, end = delivery.weekly_window(now)
    db.add(
        ResearchSubscription(
            hf_subject="alice",
            email="a@example.com",
            enabled=True,
            unsubscribe_token="token",
            opted_in_at=end - timedelta(days=20),
        )
    )
    db.add(
        ResearchDigest(
            hf_subject="alice",
            window_end=end,
            status="pending",
            payload={"to": ["a@example.com"], "subject": "unchanged"},
        )
    )
    db.commit()
    calls = []

    def post(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise httpx.ReadTimeout("ambiguous")
        return SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"id": "provider-id"}
        )

    monkeypatch.setattr(delivery.httpx, "post", post)
    assert delivery.deliver_digest(db, "alice", end, now) == "retry"
    assert (
        delivery.deliver_digest(db, "alice", end, now + timedelta(minutes=10)) == "sent"
    )
    assert calls[0] == calls[1]
    assert (
        delivery.deliver_digest(db, "alice", end, now + timedelta(minutes=20)) == "sent"
    )
    assert len(calls) == 2
    digest = db.get(ResearchDigest, ("alice", end))
    digest.status = "pending"
    db.commit()
    assert (
        delivery.deliver_digest(db, "alice", end, now + timedelta(hours=24))
        == "uncertain"
    )
    assert len(calls) == 2
    delivery.record_suppression(
        db, {"type": "email.complained", "data": {"to": ["a@example.com"]}}
    )
    assert not db.get(ResearchSubscription, "alice").enabled
    assert follows.suppressed(db, "a@example.com")


def test_empty_week_and_no_carryover(db, now, monkeypatch):
    monkeypatch.setattr(
        delivery,
        "get_settings",
        lambda: SimpleNamespace(resend_from="test@example.com"),
    )
    _, end = delivery.weekly_window(now)
    db.add(
        ResearchSubscription(
            hf_subject="alice",
            email="a@example.com",
            enabled=True,
            unsubscribe_token="token",
            opted_in_at=end - timedelta(days=20),
        )
    )
    db.commit()
    assert delivery.prepare_digest(db, "alice", end).status == "empty"
    assert (
        delivery.prepare_digest(db, "alice", end + timedelta(days=7)).status == "empty"
    )
    assert delivery.prepare_digest(db, "alice", end + timedelta(days=8)) is None


def test_hourly_job_closes_pending_outboxes_after_window_even_for_opted_out_users(
    db, now, monkeypatch
):
    from contextlib import nullcontext
    from backend.scripts import send_research_digests as job

    _, end = delivery.weekly_window(now)
    after_window = end + timedelta(hours=24)
    db.add_all(
        [
            ResearchDigest(
                hf_subject="attempted",
                window_end=end,
                status="pending",
                payload={},
                first_attempt_at=end,
            ),
            ResearchDigest(
                hf_subject="unattempted", window_end=end, status="pending", payload={}
            ),
            ResearchDigest(
                hf_subject="sent",
                window_end=end,
                status="sent",
                payload={},
                first_attempt_at=end,
            ),
        ]
    )
    db.commit()
    monkeypatch.setattr(job, "delivery_ready", lambda: True)
    monkeypatch.setattr(job, "datetime", SimpleNamespace(now=lambda tz: after_window))
    monkeypatch.setattr(
        job, "db_manager", SimpleNamespace(session_local=lambda: nullcontext(db))
    )
    monkeypatch.setattr(
        job,
        "deliver_digest",
        lambda *args: pytest.fail("Outside-window job must not send"),
    )
    job.main()
    assert db.get(ResearchDigest, ("attempted", end)).status == "uncertain"
    assert db.get(ResearchDigest, ("unattempted", end)).status == "expired"
    assert db.get(ResearchDigest, ("sent", end)).status == "sent"
    assert delivery.expire_pending_digests(db, after_window) == 0


@pytest.mark.parametrize("method", ["get", "head"])
def test_following_direct_navigation_serves_spa_without_catalog_lookup(
    monkeypatch, method
):
    from backend.routers import discovery_pages

    app = FastAPI()
    app.include_router(discovery_pages.router)
    app.dependency_overrides[get_database_session] = lambda: object()
    monkeypatch.setattr(
        discovery_pages, "load_index_html", lambda: "<!doctype html><html>app</html>"
    )
    response = getattr(TestClient(app), method)("/following")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


def test_feed_hydrates_standard_cards_in_ranked_order(db, now, monkeypatch):
    from backend.services.papers.service import PaperService

    task = Task(name="Card task", slug="card-task")
    db.add(task)
    db.flush()
    older = paper(db, now, "card-old", days=2)
    newer = paper(db, now, "card-new", days=1)
    external = Paper(
        title="External",
        source="external",
        source_url="https://example.com/report",
        date_published=now.date(),
        is_latest_version=True,
        abstract="External abstract",
    )
    db.add(external)
    db.flush()
    for row in [older, newer, external]:
        tagged(db, row, task)
    follow(db, "task", task, now)
    monkeypatch.setattr(
        PaperService,
        "_resolve_thumbnail_url",
        lambda self, row: f"/api/thumbnails/{row.id}.png",
    )
    entries = follows.feed_entries(db, "alice", now, 0, 2)
    assert [e.paper.id for e in entries] == [str(external.id), str(newer.id)]
    assert entries[0].paper.source == "external"
    assert entries[1].paper.thumbnail_url == f"/api/thumbnails/{newer.id}.png"
    assert entries[1].paper.abstract == newer.abstract
    assert entries[1].paper.tasks[0].slug == task.slug
    assert [e.paper.id for e in follows.feed_entries(db, "alice", now, 2, 2)] == [
        str(older.id)
    ]
    assert follows.feed_entries(db, "bob", now, 0, 2) == []


def test_new_paper_count_counts_feed_papers_added_since(db, now, monkeypatch):
    task = Task(name="New count task", slug="new-count-task")
    db.add(task)
    db.flush()
    seen = now - timedelta(hours=6)
    old = paper(db, now, "count-old", days=2, created_at=now - timedelta(days=1))
    fresh = paper(db, now, "count-new", days=1, created_at=now - timedelta(hours=1))
    other = paper(db, now, "count-other", days=1, created_at=now - timedelta(hours=1))
    for row in [old, fresh]:
        tagged(db, row, task)
    follow(db, "task", task, now - timedelta(days=3))
    assert follows.new_paper_count(db, "alice", now, seen) == 1
    assert follows.new_paper_count(db, "alice", now, now - timedelta(days=2)) == 2
    assert follows.new_paper_count(db, "bob", now, seen) == 0
    assert other.id not in {old.id, fresh.id}
    monkeypatch.setattr(follows, "NEW_COUNT_LIMIT", 1)
    assert follows.new_paper_count(db, "alice", now, now - timedelta(days=2)) == 1

    app = FastAPI()
    app.include_router(research.router)
    app.dependency_overrides[get_database_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: {"hf_subject": "alice"}
    client = TestClient(app)
    response = client.get("/me/following/new-count", params={"since": seen.isoformat()})
    assert response.json() == {"count": 1}
    assert client.get("/me/following/new-count").status_code == 422


def test_feed_lists_papers_added_since_newest_first(db, now, monkeypatch):
    task = Task(name="Added since task", slug="added-since-task")
    db.add(task)
    db.flush()
    seen = now - timedelta(hours=6)
    old = paper(db, now, "added-old", days=2, created_at=now - timedelta(days=1))
    fresh = paper(db, now, "added-new", days=3, created_at=now - timedelta(hours=1))
    newest = paper(
        db, now, "added-newest", days=5, created_at=now - timedelta(minutes=5)
    )
    for row in [old, fresh, newest]:
        tagged(db, row, task)
    follow(db, "task", task, now - timedelta(days=3))
    from backend.services.papers.service import PaperService

    monkeypatch.setattr(
        PaperService,
        "_resolve_thumbnail_url",
        lambda self, row: f"/api/thumbnails/{row.id}.png",
    )
    entries = follows.feed_entries(db, "alice", now, 0, 10, added_after=seen)
    assert [e.paper.id for e in entries] == [str(newest.id), str(fresh.id)]
    assert len(entries) == follows.new_paper_count(db, "alice", now, seen)
    assert all(e.added_at > seen for e in entries)
    everything = follows.feed_entries(db, "alice", now, 0, 10)
    assert {e.paper.id for e in everything} == {
        str(old.id),
        str(fresh.id),
        str(newest.id),
    }
    assert all(e.added_at is not None for e in everything)


def test_feed_uses_home_feed_trending_order(db, now, monkeypatch):
    from backend.config import get_settings

    monkeypatch.setattr(get_settings(), "trending_ranking_mode", "composite")
    task = Task(name="Trend task", slug="trend-task")
    method = Method(name="Trend method")
    db.add_all([task, method])
    db.flush()
    stale = paper(db, now, "trend-stale", days=1)
    hot = paper(db, now, "trend-hot", days=3)
    multi = paper(db, now, "trend-multi", days=2)
    hot.trending_score, hot.trending_score_updated_at = 5.0, now
    stale.trending_score = 9.0
    stale.trending_score_updated_at = now - timedelta(days=2)
    for row in [stale, hot, multi]:
        tagged(db, row, task)
    db.execute(
        text("INSERT INTO paper_methods(paper_id,method_id) VALUES (:p,:m)"),
        {"p": multi.id, "m": method.id},
    )
    follow(db, "task", task, now)
    follow(db, "method", method, now)
    db.flush()
    assert [e.paper.id for e in follows.feed_entries(db, "alice", now, 0, 3)] == [
        str(hot.id),
        str(stale.id),
        str(multi.id),
    ]


def test_feed_filters_match_the_home_feed(db, now):
    task = Task(name="Filter task", slug="filter-task")
    db.add(task)
    db.flush()
    recent = paper(db, now, "filter-recent", days=1)
    old = paper(db, now, "filter-old", days=60)
    for row in [recent, old]:
        tagged(db, row, task)
    follow(db, "task", task, now)
    repo = Repository(url="https://github.com/example/filter-old")
    db.add(repo)
    db.flush()
    db.add(PaperRepository(paper_id=old.id, repository_id=repo.id))
    recent.hf_artifacts.append(
        HfArtifact(
            kind="model",
            repo_id="example/filter-recent",
            url="https://huggingface.co/example/filter-recent",
        )
    )
    db.flush()

    def ids(**filters):
        return [
            e.paper.id for e in follows.feed_entries(db, "alice", now, 0, 10, **filters)
        ]

    assert ids() == [str(recent.id)]
    assert set(ids(all_time=True)) == {str(recent.id), str(old.id)}
    window = {
        "start_date": (now - timedelta(days=90)).date(),
        "end_date": (now - timedelta(days=30)).date(),
    }
    assert ids(**window) == [str(old.id)]
    assert ids(all_time=True, has_code=True) == [str(old.id)]
    assert ids(all_time=True, has_hf_artifacts=True) == [str(recent.id)]
    assert ids(has_code=True) == []
    entry = follows.feed_entries(db, "alice", now, 0, 10, **window)[0]
    assert entry.reasons == ["Filter task"]


def test_preview_and_test_send_never_touch_the_outbox(db, now, monkeypatch):
    task = Task(name="Preview task", slug="preview-task")
    db.add(task)
    db.flush()
    tagged(db, paper(db, now, "preview", days=2), task)
    follow(db, "task", task, now)
    db.add(UserProfile(hf_subject="alice", current_username="alice-hf"))
    db.add(
        ResearchSubscription(
            hf_subject="alice",
            email="a@example.com",
            enabled=False,
            unsubscribe_token="t",
        )
    )
    db.flush()
    assert delivery.subject_for_username(db, "alice-hf") == "alice"
    preview = delivery.sample_digest(db, "alice", now)
    assert preview["to"] == ["a@example.com"]
    assert "Research preview" in preview["text"]
    assert f"{now:%b} {now.day}, {now:%Y}." in preview["text"]

    calls = []
    monkeypatch.setattr(
        delivery.httpx,
        "post",
        lambda *a, **kw: calls.append(kw)
        or SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"id": "p1"}),
    )
    monkeypatch.setattr(delivery, "delivery_ready", lambda: False)
    assert delivery.send_test_digest(db, "alice", now) == "disabled"
    monkeypatch.setattr(delivery, "delivery_ready", lambda: True)
    monkeypatch.setattr(
        delivery,
        "get_settings",
        lambda: SimpleNamespace(resend_api_key="k", resend_from="PwC <d@example.com>"),
    )
    assert delivery.send_test_digest(db, "alice", now) == "not-opted-in"
    db.get(ResearchSubscription, "alice").enabled = True
    db.flush()
    assert delivery.send_test_digest(db, "alice", now) == "sent p1 to a@example.com"
    assert calls[0]["json"]["to"] == ["a@example.com"]
    assert calls[0]["json"]["subject"].startswith("[Test] ")
    assert db.scalar(text("SELECT count(*) FROM research_digests")) == 0


def test_webhook_body_limit_refuses_declared_and_streamed_oversize():
    import asyncio

    from fastapi import HTTPException

    from backend.routers.research import _bounded_body

    class Request:
        def __init__(self, chunks, declared=None):
            self.headers = {"content-length": declared} if declared else {}
            self._chunks = chunks

        async def stream(self):
            for chunk in self._chunks:
                yield chunk

    def read(request):
        return asyncio.run(_bounded_body(request, 10))

    assert read(Request([b"12345", b"678"])) == b"12345678"
    for request in (
        Request([b"x" * 4] * 5),
        Request([pytest.fail], declared="11"),
    ):
        with pytest.raises(HTTPException) as error:
            read(request)
        assert error.value.status_code == 413


def test_popular_benchmarks_take_turns_between_flagship_tasks(db, now):
    coding = Task(name="Coding agents", slug="coding-agents")
    robotics = Task(name="Robotics", slug="robotics")
    db.add_all([coding, robotics])
    db.flush()
    names = {
        coding: ["Terminal-Bench 4.0", "Terminal Bench 2.1", "DeepSWE"],
        robotics: ["RoboTwin 2.0 Easy", "RoboTwin 2.0 Hard", "LIBERO"],
    }
    datasets = {}
    for task, task_names in names.items():
        for rank, name in enumerate(task_names):
            dataset = Dataset(name=name)
            db.add(dataset)
            db.flush()
            datasets[name] = dataset
            db.add(TaskDataset(task_id=task.id, dataset_id=dataset.id))
            for n in range(len(task_names) - rank):
                p = paper(db, now, f"{dataset.id}{n}")
                db.add(
                    Evaluation(
                        paper_id=p.id,
                        task_id=task.id,
                        dataset_id=dataset.id,
                        metrics={"Accuracy": 1},
                        model_name="M",
                    )
                )
    variant = Dataset(name="LIBERO-Plus", parent_dataset_id=datasets["LIBERO"].id)
    db.add(variant)
    db.flush()
    db.add(TaskDataset(task_id=robotics.id, dataset_id=variant.id))
    db.flush()
    assert [d.name for d in follows.rank_popular_benchmarks(db)] == [
        "Terminal-Bench 4.0",
        "RoboTwin 2.0 Easy",
        "DeepSWE",
        "LIBERO",
    ]
