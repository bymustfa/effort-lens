"""Every /api/v1 route is checked from the app's own route table.

Nothing here lists routes by hand, so a new route is covered the day it is
added: it must refuse anonymous callers, refuse a viewer's writes, need the
CSRF header on writes, and never put raw ticket PII into a GET response.

The routes come from the OpenAPI schema because FastAPI keeps included
routers lazy, so `app.routes` no longer lists their routes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from effortlens.api import auth
from effortlens.api.app import create_app
from effortlens.api.v1 import tickets
from effortlens.config import AppConfig, Secrets
from effortlens.core.errors import TicketNotFound
from effortlens.core.models import AuthorRole, Comment, TicketHistory
from effortlens.db.models import Decision
from effortlens.db.session import SessionFactory, session_scope

PREFIX = "/api/v1"
CSRF = {auth.CSRF_HEADER: "1"}
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# Writes that are open to a viewer, or to nobody signed in, on purpose.
# Keep this list short and give every entry a reason.
WRITE_ALLOWLIST: dict[tuple[str, str], str] = {
    ("POST", f"{PREFIX}/auth/dev-login"): "sign-in itself; 404 unless EFFORTLENS_DEV_LOGIN=1",
    ("POST", f"{PREFIX}/auth/logout"): "ending your own session needs no role",
    ("PATCH", f"{PREFIX}/auth/me"): "a viewer sets their own locale",
}
# Of those, the ones that also work with no session at all.
ANONYMOUS_WRITES = {
    ("POST", f"{PREFIX}/auth/dev-login"),
    ("POST", f"{PREFIX}/auth/logout"),
}
# GETs that are public: the login page's options and the Slack OIDC redirects.
PUBLIC_READS: dict[tuple[str, str], str] = {
    ("GET", f"{PREFIX}/auth/options"): "the login page asks which buttons to show",
    ("GET", f"{PREFIX}/auth/slack/login"): "starts the OIDC flow, redirects to Slack",
    ("GET", f"{PREFIX}/auth/slack/callback"): "finishes the OIDC flow; checks state itself",
}

EMAIL = "ayse.pii@example.com"
PHONE = "+90 532 123 45 67"
RAW_PII = (EMAIL, PHONE, "532 123 45 67")


def _operations() -> list[tuple[str, str, dict[str, Any]]]:
    """(METHOD, path template, OpenAPI operation) for every route under /api/v1."""
    app = create_app(
        config=AppConfig(),
        secrets=Secrets(_env_file=None),  # type: ignore[call-arg]
        session_factory=sessionmaker[Session](),
    )
    ops = [
        (method.upper(), path, op)
        for path, item in app.openapi()["paths"].items()
        if path.startswith(PREFIX)
        for method, op in item.items()
        if method.upper() in (*WRITE_METHODS, "GET")
    ]
    assert ops, "no /api/v1 routes found"
    return ops


OPERATIONS = _operations()
WRITES = [o for o in OPERATIONS if o[0] in WRITE_METHODS]
READS = [o for o in OPERATIONS if o[0] == "GET"]


def _fill(path: str, op: dict[str, Any], values: dict[str, Any] | None = None) -> str:
    """Put dummy values into the path parameters: 1 for integers, "x" otherwise."""
    kinds = {
        p["name"]: p.get("schema", {}).get("type")
        for p in op.get("parameters", [])
        if p["in"] == "path"
    }
    values = values or {}

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in values:
            return str(values[name])
        return "1" if kinds.get(name) == "integer" else "x"

    return re.sub(r"\{(\w+)\}", fill, path)


def _ids(ops: list[tuple[str, str, dict[str, Any]]]) -> list[str]:
    return [f"{m} {p}" for m, p, _ in ops]


class PiiSource:
    """A ticket source whose tickets carry an email address and a phone number."""

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        if ticket_id != "T1":
            raise TicketNotFound(ticket_id)
        return TicketHistory(
            ticket_id=ticket_id,
            subject=f"Refund for {EMAIL}",
            created_at=datetime(2026, 11, 2, tzinfo=UTC),
            comments=[
                Comment(
                    id="c1",
                    author_role=AuthorRole.CUSTOMER,
                    body=f"Write to {EMAIL} or call {PHONE}",
                    created_at=datetime(2026, 11, 2, 1, tzinfo=UTC),
                )
            ],
        )


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    tickets._cache.clear()


@pytest.fixture
def app(make_secrets: Callable[..., Secrets], session_factory: SessionFactory) -> FastAPI:
    return create_app(
        config=AppConfig(),
        secrets=make_secrets(effortlens_dev_login=True),
        session_factory=session_factory,
        source=PiiSource(),
    )


@pytest.fixture
def anonymous(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client_as(app: FastAPI) -> Callable[[str], TestClient]:
    def build(role: str) -> TestClient:
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.post(f"{PREFIX}/auth/dev-login", json={"role": role}, headers=CSRF)
        assert resp.status_code == 200, resp.text
        return client

    return build


def _send(client: TestClient, method: str, url: str, headers: dict[str, str]) -> Any:
    # An empty JSON body is invalid for most routes: auth must answer first anyway.
    if method == "GET":
        return client.get(url, headers=headers)
    return client.request(method, url, json={}, headers=headers)


def test_the_allowlists_still_name_real_routes() -> None:
    known = {(m, p) for m, p, _ in OPERATIONS}
    assert set(WRITE_ALLOWLIST) <= known
    assert set(PUBLIC_READS) <= known
    assert set(WRITE_ALLOWLIST) >= ANONYMOUS_WRITES


def test_route_table_is_not_empty_of_the_sensitive_areas() -> None:
    """A guard against the introspection silently finding too little."""
    paths = {p for _, p, _ in OPERATIONS}
    for area in ("settings", "users", "corrections", "jobs", "playground", "integrations"):
        assert any(f"{PREFIX}/{area}" in p for p in paths), area


@pytest.mark.parametrize(("method", "path", "op"), READS, ids=_ids(READS))
def test_every_read_needs_a_session(
    anonymous: TestClient, method: str, path: str, op: dict[str, Any]
) -> None:
    if (method, path) in PUBLIC_READS:
        pytest.skip(PUBLIC_READS[(method, path)])
    resp = anonymous.get(_fill(path, op))
    assert resp.status_code == 401, resp.text


@pytest.mark.parametrize(("method", "path", "op"), WRITES, ids=_ids(WRITES))
def test_every_write_needs_a_session(
    anonymous: TestClient, method: str, path: str, op: dict[str, Any]
) -> None:
    if (method, path) in ANONYMOUS_WRITES:
        pytest.skip(WRITE_ALLOWLIST[(method, path)])
    resp = _send(anonymous, method, _fill(path, op), CSRF)
    assert resp.status_code == 401, resp.text


@pytest.mark.parametrize(("method", "path", "op"), WRITES, ids=_ids(WRITES))
def test_a_viewer_cannot_write(
    client_as: Callable[[str], TestClient], method: str, path: str, op: dict[str, Any]
) -> None:
    if (method, path) in WRITE_ALLOWLIST:
        pytest.skip(WRITE_ALLOWLIST[(method, path)])
    # 403 has to win over 404 (unknown id) and 422 (empty body).
    resp = _send(client_as("viewer"), method, _fill(path, op), CSRF)
    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize(("method", "path", "op"), WRITES, ids=_ids(WRITES))
def test_a_write_needs_the_csrf_header(
    client_as: Callable[[str], TestClient], method: str, path: str, op: dict[str, Any]
) -> None:
    # The most powerful role, so only the missing header can stop it.
    resp = _send(client_as("developer"), method, _fill(path, op), {})
    assert resp.status_code == 403, resp.text
    assert auth.CSRF_HEADER in resp.text


@pytest.fixture
def seeded_ticket(session_factory: SessionFactory) -> dict[str, int]:
    with session_scope(session_factory) as s:
        decision = Decision(
            ticket_id="T1",
            status="scored",
            mode="shadow",
            ces=6.0,
            uncertain=True,
            category="billing",
            business_impact="blocked",
            confidence=0.5,
            model="m",
            prompt_version="v1",
        )
        s.add(decision)
        s.flush()
        return {"decision_id": decision.id}


@pytest.mark.parametrize(("method", "path", "op"), READS, ids=_ids(READS))
def test_reads_never_return_raw_ticket_pii(
    client_as: Callable[[str], TestClient],
    seeded_ticket: dict[str, int],
    method: str,
    path: str,
    op: dict[str, Any],
) -> None:
    if (method, path) in PUBLIC_READS:
        pytest.skip(PUBLIC_READS[(method, path)])
    values = {"ticket_id": "T1", **seeded_ticket}
    resp = client_as("admin").get(_fill(path, op, values))
    for raw in RAW_PII:
        assert raw not in resp.text, f"{raw!r} leaked from {path}"
    if path.startswith(f"{PREFIX}/tickets/"):
        # Not vacuous: the masked copy was really served.
        assert resp.status_code == 200
        assert "[EMAIL]" in resp.text
        assert "[PHONE]" in resp.text


def test_unmasked_history_is_admin_only_and_audited(
    client_as: Callable[[str], TestClient], seeded_ticket: dict[str, int]
) -> None:
    url = f"{PREFIX}/tickets/T1/history"
    assert client_as("viewer").get(url, params={"unmasked": "true"}).status_code == 403
    assert client_as("lead").get(url, params={"unmasked": "true"}).status_code == 403
    admin = client_as("admin")
    resp = admin.get(url, params={"unmasked": "true"})
    assert resp.status_code == 200
    assert EMAIL in resp.text
    assert resp.headers["cache-control"] == "no-store"
    # The unmasked text must not have been cached for the next, masked, request.
    assert EMAIL not in admin.get(url).text
