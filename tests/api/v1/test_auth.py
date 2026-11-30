"""Sign-in, sessions, roles, CSRF and serving the built web UI."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api import auth
from effortlens.api.app import create_app
from effortlens.config import AppConfig, Secrets
from effortlens.db.models import AuditLog, Role, User
from effortlens.db.session import SessionFactory, session_scope

CSRF = {auth.CSRF_HEADER: "1"}
SLACK = {
    "slack_client_id": "cid.123",
    "slack_client_secret": "csecret",
    "slack_team_id": "T0TEAM",
    "session_secret": "x" * 40,
}


def _id_token(**claims: Any) -> str:
    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'RS256'})}.{part(claims)}.sig"


@pytest.fixture
def slack_client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(**SLACK), session_factory=session_factory)
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def dev_client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


def _start(client: TestClient, next_path: str = "/decisions/7") -> dict[str, str]:
    resp = client.get("/api/v1/auth/slack/login", params={"next": next_path})
    assert resp.status_code == 302
    query = parse_qs(urlparse(resp.headers["location"]).query)
    assert query["team"] == ["T0TEAM"]
    assert query["redirect_uri"] == ["http://localhost:8000/api/v1/auth/slack/callback"]
    return {"state": query["state"][0], "nonce": query["nonce"][0]}


def _mock_slack(
    router: respx.Router, *, nonce: str, team: str = "T0TEAM", aud: str = "cid.123"
) -> None:
    router.post(auth.SLACK_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "access_token": "xoxp-test",
                "id_token": _id_token(nonce=nonce, aud=aud, sub="U1"),
            },
        )
    )
    router.post(auth.SLACK_USERINFO_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "sub": "U1",
                "name": "Ayşe",
                auth.SLACK_USER_CLAIM: "U1",
                auth.SLACK_TEAM_CLAIM: team,
            },
        )
    )


def test_slack_sign_in_creates_a_viewer(
    slack_client: TestClient, session_factory: SessionFactory
) -> None:
    started = _start(slack_client)
    with respx.mock(assert_all_called=True) as router:
        _mock_slack(router, nonce=started["nonce"])
        resp = slack_client.get(
            "/api/v1/auth/slack/callback", params={"code": "c", "state": started["state"]}
        )
    assert resp.status_code == 302
    assert resp.headers["location"] == "/decisions/7"

    me = slack_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["role"] == Role.VIEWER
    assert me.json()["mode"] == "dry-run"
    with session_scope(session_factory) as session:
        user = session.scalars(select(User)).one()
        assert (user.slack_user_id, user.name) == ("U1", "Ayşe")
        assert user.last_login_at is not None


def test_state_mismatch_is_rejected(slack_client: TestClient) -> None:
    _start(slack_client)
    resp = slack_client.get("/api/v1/auth/slack/callback", params={"code": "c", "state": "forged"})
    assert resp.status_code == 400


def test_callback_without_login_is_rejected(slack_client: TestClient) -> None:
    resp = slack_client.get("/api/v1/auth/slack/callback", params={"code": "c", "state": "s"})
    assert resp.status_code == 400


def test_other_workspace_is_rejected(slack_client: TestClient) -> None:
    started = _start(slack_client)
    with respx.mock(assert_all_called=False) as router:
        _mock_slack(router, nonce=started["nonce"], team="T0OTHER")
        resp = slack_client.get(
            "/api/v1/auth/slack/callback", params={"code": "c", "state": started["state"]}
        )
    assert resp.status_code == 403
    assert slack_client.get("/api/v1/auth/me").status_code == 401


@pytest.mark.parametrize(("nonce", "aud"), [("wrong", "cid.123"), (None, "other-app")])
def test_token_for_another_request_is_rejected(
    slack_client: TestClient, nonce: str | None, aud: str
) -> None:
    started = _start(slack_client)
    with respx.mock(assert_all_called=False) as router:
        _mock_slack(router, nonce=nonce or started["nonce"], aud=aud)
        resp = slack_client.get(
            "/api/v1/auth/slack/callback", params={"code": "c", "state": started["state"]}
        )
    assert resp.status_code == 400


@pytest.mark.parametrize("target", ["//evil.example", "/\\evil.example", "https://evil.example"])
def test_next_stays_on_this_site(slack_client: TestClient, target: str) -> None:
    resp = slack_client.get("/api/v1/auth/slack/login", params={"next": target})
    assert resp.status_code == 302
    started = parse_qs(urlparse(resp.headers["location"]).query)
    with respx.mock(assert_all_called=False) as router:
        _mock_slack(router, nonce=started["nonce"][0])
        done = slack_client.get(
            "/api/v1/auth/slack/callback", params={"code": "c", "state": started["state"][0]}
        )
    assert done.headers["location"] == "/"


def test_slack_login_needs_configuration(make_app: Callable[..., FastAPI]) -> None:
    client = TestClient(make_app(), follow_redirects=False)
    assert client.get("/api/v1/auth/slack/login").status_code == 503
    assert client.get("/api/v1/auth/options").json() == {"slack": False, "dev_login": False}


def test_me_needs_a_session(
    make_app: Callable[..., FastAPI], session_factory: SessionFactory
) -> None:
    client = TestClient(make_app(session_factory=session_factory))
    assert client.get("/api/v1/auth/me").status_code == 401


def test_dev_login_is_off_by_default(
    make_app: Callable[..., FastAPI], session_factory: SessionFactory
) -> None:
    client = TestClient(make_app(session_factory=session_factory))
    assert client.post("/api/v1/auth/dev-login", json={}, headers=CSRF).status_code == 404


def test_dev_login_signs_in_and_audits_the_role(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    resp = dev_client.post("/api/v1/auth/dev-login", json={"role": "admin"}, headers=CSRF)
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "admin"
    assert dev_client.get("/api/v1/auth/me").json()["user"]["slack_user_id"] == "UDEV"
    with session_scope(session_factory) as session:
        log = session.scalars(select(AuditLog)).one()
        assert (log.action, log.after) == ("users.role", {"role": "admin"})


def test_writes_need_the_csrf_header(dev_client: TestClient) -> None:
    resp = dev_client.post("/api/v1/auth/dev-login", json={})
    assert resp.status_code == 403
    assert auth.CSRF_HEADER in resp.json()["detail"]


def test_logout_ends_the_session(dev_client: TestClient) -> None:
    dev_client.post("/api/v1/auth/dev-login", json={}, headers=CSRF)
    assert dev_client.post("/api/v1/auth/logout", headers=CSRF).status_code == 204
    assert dev_client.get("/api/v1/auth/me").status_code == 401


def test_logout_revokes_copied_cookies(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> None:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    original = TestClient(app)
    original.post("/api/v1/auth/dev-login", json={}, headers=CSRF)
    copy = TestClient(app)
    for cookie in original.cookies.jar:
        copy.cookies.set(cookie.name, cookie.value)
    assert copy.get("/api/v1/auth/me").status_code == 200

    assert original.post("/api/v1/auth/logout", headers=CSRF).status_code == 204
    assert original.get("/api/v1/auth/me").status_code == 401
    assert copy.get("/api/v1/auth/me").status_code == 401
    # Signing in again works and starts at the new epoch.
    assert original.post("/api/v1/auth/dev-login", json={}, headers=CSRF).status_code == 200
    assert original.get("/api/v1/auth/me").status_code == 200


def test_logout_without_a_session_is_204(dev_client: TestClient) -> None:
    assert dev_client.post("/api/v1/auth/logout", headers=CSRF).status_code == 204


def test_session_without_epoch_is_rejected(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    dev_client.post("/api/v1/auth/dev-login", json={}, headers=CSRF)
    with session_scope(session_factory) as s:
        s.scalars(select(User)).one().session_epoch = 1
    assert dev_client.get("/api/v1/auth/me").status_code == 401


def test_locale_can_be_changed(dev_client: TestClient) -> None:
    dev_client.post("/api/v1/auth/dev-login", json={}, headers=CSRF)
    assert (
        dev_client.patch("/api/v1/auth/me", json={"locale": "de"}, headers=CSRF).status_code == 422
    )
    resp = dev_client.patch("/api/v1/auth/me", json={"locale": "tr"}, headers=CSRF)
    assert resp.json()["locale"] == "tr"
    assert dev_client.get("/api/v1/auth/me").json()["user"]["locale"] == "tr"


def test_deleted_user_loses_the_session(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    dev_client.post("/api/v1/auth/dev-login", json={}, headers=CSRF)
    with session_scope(session_factory) as session:
        session.delete(session.scalars(select(User)).one())
    assert dev_client.get("/api/v1/auth/me").status_code == 401


def test_require_role(dev_client: TestClient) -> None:
    probe = APIRouter()

    @probe.get("/probe")
    def _probe(user: User = Depends(auth.require_role(Role.ADMIN))) -> dict[str, str]:  # noqa: B008
        return {"role": user.role}

    app = dev_client.app
    assert isinstance(app, FastAPI)
    app.include_router(probe)

    dev_client.post("/api/v1/auth/dev-login", json={"role": "lead"}, headers=CSRF)
    assert dev_client.get("/probe").status_code == 403
    dev_client.post("/api/v1/auth/dev-login", json={"role": "admin"}, headers=CSRF)
    assert dev_client.get("/probe").json() == {"role": "admin"}
    with pytest.raises(ValueError):
        auth.require_role("owner")


# ---------------------------------------------------------------- web UI


def _web_app(tmp_path: Path, make_secrets: Callable[..., Secrets]) -> TestClient:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>EffortLens</title>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside")
    from sqlalchemy.orm import Session, sessionmaker

    app = create_app(
        config=AppConfig(),
        secrets=make_secrets(),
        session_factory=sessionmaker[Session](),
        web_dist=dist,
    )
    return TestClient(app)


def test_web_ui_files_and_spa_fallback(
    tmp_path: Path, make_secrets: Callable[..., Secrets]
) -> None:
    client = _web_app(tmp_path, make_secrets)
    assert client.get("/assets/app.js").text == "console.log(1)"
    page = client.get("/decisions/42")
    assert page.status_code == 200
    assert "EffortLens" in page.text
    assert page.headers["cache-control"] == "no-cache"
    assert "outside" not in client.get("/../secret.txt").text
    assert "outside" not in client.get("/%2e%2e/secret.txt").text


def test_unknown_api_paths_are_404_not_the_page(
    tmp_path: Path, make_secrets: Callable[..., Secrets]
) -> None:
    client = _web_app(tmp_path, make_secrets)
    assert client.get("/api/v1/nope").status_code == 404
    assert client.get("/api").status_code == 404
    assert client.get("/health").status_code == 200


def test_no_web_ui_without_a_build(tmp_path: Path, make_secrets: Callable[..., Secrets]) -> None:
    from sqlalchemy.orm import Session, sessionmaker

    app = create_app(
        config=AppConfig(),
        secrets=make_secrets(),
        session_factory=sessionmaker[Session](),
        web_dist=tmp_path / "missing",
    )
    assert TestClient(app).get("/").status_code == 404


@pytest.mark.parametrize(
    ("base_url", "secure"), [("http://localhost:8000", False), ("https://effort.example", True)]
)
def test_session_cookie_is_secure_off_this_machine(
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
    base_url: str,
    secure: bool,
) -> None:
    config = AppConfig.model_validate({"ui": {"base_url": base_url}})
    app = create_app(
        config=config,
        secrets=make_secrets(effortlens_dev_login=True),
        session_factory=session_factory,
    )
    resp = TestClient(app).post(
        "/api/v1/auth/dev-login", json={"role": "viewer"}, headers={"X-EffortLens-CSRF": "1"}
    )
    cookie = resp.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert ("; secure" in cookie) is secure
