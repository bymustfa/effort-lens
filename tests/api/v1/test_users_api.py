"""User list and role changes."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api import auth
from effortlens.config import Secrets
from effortlens.db.models import AuditLog, Role, User
from effortlens.db.session import SessionFactory, session_scope

pytestmark = pytest.mark.db

CSRF = {auth.CSRF_HEADER: "1"}


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


def sign_in(client: TestClient, role: str, uid: str) -> int:
    resp = client.post(
        "/api/v1/auth/dev-login", json={"role": role, "slack_user_id": uid}, headers=CSRF
    )
    assert resp.status_code == 200
    return int(resp.json()["user"]["id"])


@pytest.fixture
def add_user(session_factory: SessionFactory) -> Callable[[str, str], int]:
    def _add(uid: str, role: str) -> int:
        with session_scope(session_factory) as session:
            user = User(slack_user_id=uid, name=uid, role=role)
            session.add(user)
            session.flush()
            return user.id

    return _add


def test_only_admins_can_list(client: TestClient) -> None:
    assert client.get("/api/v1/users").status_code == 401
    sign_in(client, "lead", "UL")
    assert client.get("/api/v1/users").status_code == 403
    sign_in(client, "admin", "UA")
    resp = client.get("/api/v1/users")
    assert resp.status_code == 200
    assert {u["slack_user_id"] for u in resp.json()} == {"UL", "UA"}


def test_admin_changes_a_role_and_it_is_audited(
    client: TestClient, add_user: Callable[[str, str], int], session_factory: SessionFactory
) -> None:
    target = add_user("UX", Role.VIEWER)
    sign_in(client, "admin", "UA")
    resp = client.patch(f"/api/v1/users/{target}", json={"role": "lead"}, headers=CSRF)
    assert resp.status_code == 200
    assert resp.json()["role"] == "lead"
    with session_scope(session_factory) as session:
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "users.role", AuditLog.target == "UX")
        ).one()
        assert (audit.actor, audit.before, audit.after) == (
            "UA",
            {"role": "viewer"},
            {"role": "lead"},
        )


def test_same_role_writes_no_audit_row(
    client: TestClient, add_user: Callable[[str, str], int], session_factory: SessionFactory
) -> None:
    target = add_user("UX", Role.LEAD)
    sign_in(client, "admin", "UA")
    assert (
        client.patch(f"/api/v1/users/{target}", json={"role": "lead"}, headers=CSRF).status_code
        == 200
    )
    with session_scope(session_factory) as session:
        assert session.scalars(select(AuditLog).where(AuditLog.target == "UX")).first() is None


def test_cannot_change_yourself(client: TestClient) -> None:
    me = sign_in(client, "developer", "UD")
    resp = client.patch(f"/api/v1/users/{me}", json={"role": "viewer"}, headers=CSRF)
    assert resp.status_code == 403


def test_cannot_grant_a_higher_role_or_touch_a_higher_user(
    client: TestClient, add_user: Callable[[str, str], int]
) -> None:
    viewer = add_user("UV", Role.VIEWER)
    dev = add_user("UDEV2", Role.DEVELOPER)
    sign_in(client, "admin", "UA")
    assert (
        client.patch(
            f"/api/v1/users/{viewer}", json={"role": "developer"}, headers=CSRF
        ).status_code
        == 403
    )
    assert (
        client.patch(f"/api/v1/users/{dev}", json={"role": "viewer"}, headers=CSRF).status_code
        == 403
    )
    assert (
        client.patch(f"/api/v1/users/{viewer}", json={"role": "admin"}, headers=CSRF).status_code
        == 200
    )


def test_unknown_user_and_bad_role(client: TestClient, add_user: Callable[[str, str], int]) -> None:
    viewer = add_user("UV", Role.VIEWER)
    sign_in(client, "admin", "UA")
    assert (
        client.patch("/api/v1/users/9999", json={"role": "lead"}, headers=CSRF).status_code == 404
    )
    assert (
        client.patch(f"/api/v1/users/{viewer}", json={"role": "root"}, headers=CSRF).status_code
        == 422
    )
