import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.database.connection import get_database_session
from backend.main import create_app
from backend.models.database import ApiKey, ApiQuotaAccount, Base
from backend.routers import auth
from backend.services import api_keys
from backend.utils import auth as auth_utils
from backend.utils.auth import require_recent_user, require_user


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


ALICE = {"hf_subject": "hf-alice", "username": "alice", "role": None}
BOB = {"hf_subject": "hf-bob", "username": "bob", "role": None}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        bind=engine, tables=[ApiKey.__table__, ApiQuotaAccount.__table__]
    )
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def app(db):
    application = create_app()
    application.dependency_overrides[get_database_session] = lambda: db
    return application


def client_as(app, user) -> TestClient:
    app.dependency_overrides[require_user] = lambda: user
    app.dependency_overrides[require_recent_user] = lambda: user
    return TestClient(app)


def test_generated_keys_have_the_documented_shape():
    prefix, secret = api_keys.generate_api_key()
    assert api_keys.API_KEY_PATTERN.fullmatch(secret)
    assert secret.startswith(f"{prefix}_")
    assert len(prefix) == len("pwc_") + 8
    assert api_keys.generate_api_key()[1] != secret


def test_create_list_and_revoke_through_the_api(app, db):
    client = client_as(app, ALICE)

    created = client.post("/api/v1/me/api-keys", json={"name": "  laptop  "})
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    body = created.json()
    assert body["name"] == "laptop"
    assert body["secret"].startswith(body["prefix"] + "_")

    listed = client.get("/api/v1/me/api-keys")
    assert listed.headers["cache-control"] == "no-store"
    payload = listed.json()
    assert [key["id"] for key in payload["keys"]] == [body["id"]]
    assert "secret" not in payload["keys"][0]
    assert body["secret"] not in listed.text
    assert payload["tier"] == "standard"
    assert payload["limits"] == {
        "per_minute": 300,
        "per_hour": 5_000,
        "per_day": 50_000,
        "per_month": 500_000,
    }
    assert payload["max_active_keys"] == 5

    revoked = client.delete(f"/api/v1/me/api-keys/{body['id']}")
    assert revoked.status_code == 204
    assert revoked.headers["cache-control"] == "no-store"
    assert client.delete(f"/api/v1/me/api-keys/{body['id']}").status_code == 204
    assert client.get("/api/v1/me/api-keys").json()["keys"] == []
    assert api_keys.lookup_key(db, body["secret"]) is None


def test_only_the_secret_hash_is_stored(db):
    created = api_keys.create_key(db, "hf-alice", "ci")
    row = db.scalar(select(ApiKey))
    stored = [str(value) for value in row.__dict__.values()]
    assert not any(created.secret in value for value in stored)
    assert row.secret_hash == api_keys.secret_hash(created.secret)
    assert len(row.secret_hash) == 64
    identity = api_keys.lookup_key(db, created.secret)
    assert identity == api_keys.ApiKeyIdentity(row.id, "hf-alice")


def test_lookup_rejects_unknown_malformed_and_revoked_keys(db):
    created = api_keys.create_key(db, "hf-alice", "ci")
    _, unknown = api_keys.generate_api_key()
    assert api_keys.lookup_key(db, unknown) is None
    assert api_keys.lookup_key(db, created.secret + "x") is None
    assert api_keys.lookup_key(db, "paper-token") is None
    api_keys.revoke_key(db, "hf-alice", created.key.id)
    assert api_keys.lookup_key(db, created.secret) is None


def test_an_account_holds_at_most_five_active_keys(app, db):
    client = client_as(app, ALICE)
    ids = [
        client.post("/api/v1/me/api-keys", json={"name": f"key {n}"}).json()["id"]
        for n in range(5)
    ]
    refused = client.post("/api/v1/me/api-keys", json={"name": "sixth"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "api_key_limit"

    api_keys.revoke_key(db, "hf-alice", ids[0])
    assert client.post("/api/v1/me/api-keys", json={"name": "sixth"}).status_code == 201
    assert api_keys.create_key(db, "hf-bob", "bob's first").key.owner_hf_subject == (
        "hf-bob"
    )


def test_users_cannot_see_or_revoke_each_others_keys(app, db):
    alice_key = api_keys.create_key(db, "hf-alice", "alice").key
    client = client_as(app, BOB)

    assert client.get("/api/v1/me/api-keys").json()["keys"] == []
    assert client.delete(f"/api/v1/me/api-keys/{alice_key.id}").status_code == 404
    db.refresh(alice_key)
    assert alice_key.revoked_at is None


def test_blank_names_are_rejected(app):
    client = client_as(app, ALICE)
    assert client.post("/api/v1/me/api-keys", json={"name": "   "}).status_code == 422
    assert client.post("/api/v1/me/api-keys", json={"name": ""}).status_code == 422
    assert (
        client.post("/api/v1/me/api-keys", json={"name": "x" * 101}).status_code == 422
    )


def test_key_routes_require_a_signed_in_user(app):
    client = TestClient(app)
    assert client.get("/api/v1/me/api-keys").status_code == 401
    assert client.post("/api/v1/me/api-keys", json={"name": "x"}).status_code == 401
    assert client.delete("/api/v1/me/api-keys/1").status_code == 401


def _session_request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


def test_creating_a_key_requires_a_recent_sign_in(monkeypatch):
    payload = {"sub": "hf-alice", "username": "alice", "iat": time.time() - 3600}
    monkeypatch.setattr(auth, "decode_request_session", lambda _request: payload)
    with pytest.raises(HTTPException) as error:
        require_recent_user(_session_request())
    assert error.value.status_code == 401
    assert error.value.detail["code"] == "fresh_auth_required"

    payload["iat"] = time.time() - 60
    assert require_recent_user(_session_request())["hf_subject"] == "hf-alice"


def test_cookie_authenticated_creation_must_be_same_origin(app):
    client = client_as(app, ALICE)
    client.cookies.set("pwc_session", "session")
    response = client.post("/api/v1/me/api-keys", json={"name": "x"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "csrf_rejected"


def test_effective_limits_follow_tier_and_overrides(db):
    assert api_keys.effective_limits(db, "hf-alice") == api_keys.AccountLimits(
        "standard", api_keys.TIER_LIMITS["standard"]
    )
    api_keys.set_quota_account(
        db,
        "hf-alice",
        tier="partner",
        overrides={"per_minute": 2_000, "per_month": None},
        note="research partner",
        updated_by="nielsr",
    )
    assert api_keys.effective_limits(db, "hf-alice") == api_keys.AccountLimits(
        "partner",
        api_keys.QuotaLimits(
            per_minute=2_000, per_hour=30_000, per_day=500_000, per_month=10_000_000
        ),
    )
    api_keys.set_quota_account(
        db,
        "hf-alice",
        tier="standard",
        overrides={"per_day": 0},
        note=None,
        updated_by="nielsr",
    )
    assert api_keys.effective_limits(db, "hf-alice").limits == api_keys.QuotaLimits(
        per_minute=300, per_hour=5_000, per_day=0, per_month=500_000
    )
    assert api_keys.ANONYMOUS_LIMITS == api_keys.QuotaLimits(
        per_minute=120, per_hour=1_000, per_day=5_000, per_month=50_000
    )


def test_month_window_is_the_utc_calendar_month():
    from datetime import UTC, datetime, timedelta, timezone

    late = datetime(2026, 12, 31, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert api_keys.month_window_start(late) == datetime(2027, 1, 1, tzinfo=UTC)


def test_admin_reads_and_sets_account_quotas(app, db):
    admin = {"role": "admin", "username": "nielsr", "hf_subject": "hf-niels"}
    app.dependency_overrides[auth_utils.require_admin] = lambda: admin
    client = TestClient(app)
    api_keys.create_key(db, "hf-alice", "alice")

    initial = client.get("/api/v1/admin/api-quotas/hf-alice")
    assert initial.status_code == 200
    assert initial.headers["cache-control"] == "no-store"
    assert initial.json()["tier"] == "standard"
    assert initial.json()["active_keys"] == 1

    updated = client.put(
        "/api/v1/admin/api-quotas/hf-alice",
        json={"tier": "partner", "overrides": {"per_hour": 50_000}, "note": "lab"},
    )
    assert updated.status_code == 200
    assert updated.headers["cache-control"] == "no-store"
    view = updated.json()
    assert view["tier"] == "partner"
    assert view["overrides"]["per_hour"] == 50_000
    assert view["limits"]["per_hour"] == 50_000
    assert view["limits"]["per_minute"] == 1_200
    assert view["updated_by"] == "nielsr"
    assert view["note"] == "lab"

    assert (
        client.put(
            "/api/v1/admin/api-quotas/hf-alice", json={"tier": "unlimited"}
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/v1/admin/api-quotas/hf-alice",
            json={"overrides": {"per_day": -1}},
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/v1/admin/api-quotas/hf-alice",
            json={"overrides": {"per_month": 2**31}},
        ).status_code
        == 422
    )


def test_admin_quota_routes_require_admin(app):
    client = client_as(app, ALICE)
    assert client.get("/api/v1/admin/api-quotas/hf-alice").status_code == 401
    assert (
        client.put(
            "/api/v1/admin/api-quotas/hf-alice", json={"tier": "partner"}
        ).status_code
        == 401
    )


def test_key_routes_stay_out_of_the_public_api(app):
    paths = TestClient(app).get("/api/v1/openapi.json").json()["paths"]
    assert not any("/me/" in path or "/admin/" in path for path in paths)
    assert "/api/v1/me/api-keys" not in paths


def test_api_key_bearer_is_recognised():
    assert api_keys.api_key_from_authorization("Bearer pwc_abc") == "pwc_abc"
    assert api_keys.api_key_from_authorization("bearer pwc_abc") == "pwc_abc"
    assert api_keys.api_key_from_authorization("Bearer paper-token") is None
    assert api_keys.api_key_from_authorization("Basic pwc_abc") is None
