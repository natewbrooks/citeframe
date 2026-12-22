"""Session guards, region lookup, proxy trust and limits without a database."""

import datetime
from uuid import uuid4

import pytest
from app.errors import install_error_handlers
from app.main import create_app
from app.ratelimit import RateLimiter
from app.region import country_of, region_blocked
from app.security import client_address
from app.sessions import Visitor, csrf_token, require_csrf, require_visitor
from app.settings import load_settings
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

ORIGIN = "https://app.example"
ENABLED = {
    "DATABASE_URL": "postgresql://nobody@localhost/none",
    "VISITOR_WORKSPACES_ENABLED": "true",
    "CURRENT_CONSENT_VERSION": "v1",
    "CONSENT_NOTICE": "notice",
    "SESSION_SECRET": "s",
    "CSRF_SECRET": "c",
    "ALLOWED_ORIGIN": ORIGIN,
}


def client(**extra):
    application = create_app(load_settings({**ENABLED, **extra}))
    return TestClient(application, base_url="https://testserver")


def test_disabled_workspaces_return_404():
    app_client = TestClient(create_app(load_settings({})))
    assert app_client.get("/api/v1/session").status_code == 404
    assert app_client.post("/api/v1/session", json={}).status_code == 404


@pytest.mark.parametrize("origin", [None, ORIGIN + "/", "http://app.example", "x"])
def test_post_requires_exact_origin(origin):
    headers = {"origin": origin} if origin else {}
    reply = client().post(
        "/api/v1/session", json={"consent_version": "v1"}, headers=headers
    )
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "bad_origin"


def test_outdated_or_missing_consent_is_refused():
    headers = {"origin": ORIGIN}
    reply = client().post(
        "/api/v1/session", json={"consent_version": "v0"}, headers=headers
    )
    assert reply.status_code == 409
    assert client().post("/api/v1/session", json={}, headers=headers).status_code == 422


def test_get_without_cookie_creates_nothing():
    reply = client().get("/api/v1/session")
    assert reply.json() == {
        "authenticated": False,
        "expires_at": None,
        "csrf_token": None,
    }
    assert reply.headers["cache-control"] == "no-store"


def test_unknown_address_is_blocked_on_free_tier():
    reply = client(AI_BLOCKED_REGIONS="EEA,unknown", GEMINI_TIER="free").post(
        "/api/v1/session", json={"consent_version": "v1"}, headers={"origin": ORIGIN}
    )
    assert reply.status_code == 403
    assert reply.json()["error"]["code"] == "region_unavailable"


@pytest.mark.parametrize(
    "address,country",
    [
        ("8.8.8.8", "US"),
        ("193.0.0.1", "NL"),
        ("25.0.0.1", "GB"),
        ("130.59.1.1", "CH"),
        ("2a00:1450:4001::1", "IE"),
        ("127.0.0.1", None),
        ("not an address", None),
    ],
)
def test_bundled_country_lookup(address, country):
    assert country_of(address) == country


@pytest.mark.parametrize(
    "country,blocked",
    [("FR", True), ("NO", True), ("GB", True), ("CH", True), ("US", False)],
)
def test_region_groups(monkeypatch, country, blocked):
    monkeypatch.setattr("app.region.country_of", lambda address: country)
    settings = load_settings(
        {"AI_BLOCKED_REGIONS": "EEA,UK,CH,unknown", "GEMINI_TIER": "free"}
    )
    assert region_blocked(settings, "x") is blocked


def test_region_block_depends_on_tier_and_config(monkeypatch):
    monkeypatch.setattr("app.region.country_of", lambda address: None)
    blocked = {"AI_BLOCKED_REGIONS": "unknown"}
    assert region_blocked(load_settings({**blocked, "GEMINI_TIER": "free"}), "x")
    assert not region_blocked(load_settings({**blocked, "GEMINI_TIER": "paid"}), "x")
    assert not region_blocked(load_settings({}), "x")


def request_from(peer, forwarded=None):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1)})


def test_forwarded_header_is_ignored_from_untrusted_peers():
    settings = load_settings({"TRUSTED_PROXY_HOSTS": "10.0.0.1"})
    assert client_address(request_from("6.6.6.6", "1.1.1.1"), settings) == "6.6.6.6"


def test_forged_leading_hop_is_ignored_behind_trusted_proxies():
    settings = load_settings({"TRUSTED_PROXY_HOSTS": "10.0.0.1,10.0.0.2"})
    forwarded = "9.9.9.9, 5.5.5.5, 10.0.0.2"
    assert client_address(request_from("10.0.0.1", forwarded), settings) == "5.5.5.5"
    assert client_address(request_from("10.0.0.1"), settings) == "10.0.0.1"


def test_rate_limiter_window_and_retry_after():
    now = [0.0]
    limiter = RateLimiter(2, 100, lambda: now[0])
    assert limiter.hit("a") is None and limiter.hit("a") is None
    assert limiter.hit("a") == 101
    assert limiter.hit("b") is None
    now[0] = 101
    assert limiter.hit("a") is None
    assert RateLimiter(None, 100).hit("a") is None


def test_csrf_needs_exact_origin_and_derived_token():
    settings = load_settings(ENABLED)
    application = FastAPI()
    application.state.settings = settings
    install_error_handlers(application)
    visitor = Visitor(uuid4(), uuid4(), datetime.datetime.now(datetime.UTC), "tok")
    application.dependency_overrides[require_visitor] = lambda: visitor

    @application.post("/change")
    def change(_: Visitor = Depends(require_csrf)) -> dict:
        return {}

    app_client = TestClient(application)
    good = {"origin": ORIGIN, "x-csrf-token": csrf_token(settings, "tok")}
    assert app_client.post("/change", headers=good).status_code == 200
    assert csrf_token(settings, "tok") != csrf_token(settings, "other")
    for headers in (
        {**good, "origin": "https://evil.example"},
        {"origin": ORIGIN},
        {**good, "x-csrf-token": "wrong"},
    ):
        assert app_client.post("/change", headers=headers).status_code == 403
