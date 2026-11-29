from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.api import zendesk
from effortlens.api.deps import get_session
from effortlens.api.zendesk import (
    PayloadError,
    compute_signature,
    is_self_update,
    parse_payload,
    parse_timestamp,
    resolve_event_id,
    verify_signature,
)
from effortlens.db.models import Job
from effortlens.db.session import SessionFactory

URL = "/webhooks/zendesk"
SECRET = "test-secret"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def _body(**fields: Any) -> bytes:
    return json.dumps({"ticket_id": 1001, **fields}).encode()


# --- plain functions ---------------------------------------------------------


def test_compute_signature_matches_reference() -> None:
    # base64(HMAC-SHA256("test-secret", "2026-11-29T12:00:00Z" + "{}"))
    import base64
    import hmac

    expected = base64.b64encode(
        hmac.new(b"test-secret", b"2026-11-29T12:00:00Z{}", hashlib.sha256).digest()
    ).decode()
    assert compute_signature(SECRET, "2026-11-29T12:00:00Z", b"{}") == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-11-29T12:00:00Z", NOW),
        ("2026-11-29T12:00:00.000Z", NOW),
        ("2026-11-29T13:00:00+01:00", NOW),
        ("2026-11-29T12:00:00", NOW),
        (str(int(NOW.timestamp())), NOW),
        ("", None),
        ("yesterday", None),
    ],
)
def test_parse_timestamp(value: str, expected: datetime | None) -> None:
    assert parse_timestamp(value) == expected


def test_verify_signature_accepts_fresh_signed_request() -> None:
    ts = "2026-11-29T11:58:00Z"
    sig = compute_signature(SECRET, ts, b"{}")
    assert verify_signature(secret=SECRET, timestamp=ts, signature=sig, body=b"{}", now=NOW)


@pytest.mark.parametrize("skew", [timedelta(minutes=6), timedelta(minutes=-6)])
def test_verify_signature_rejects_stale_or_future_timestamp(skew: timedelta) -> None:
    ts = (NOW - skew).strftime("%Y-%m-%dT%H:%M:%SZ")
    sig = compute_signature(SECRET, ts, b"{}")
    assert not verify_signature(secret=SECRET, timestamp=ts, signature=sig, body=b"{}", now=NOW)


def test_verify_signature_rejects_tampering() -> None:
    ts = "2026-11-29T12:00:00Z"
    sig = compute_signature(SECRET, ts, b'{"ticket_id": 1}')
    kwargs: dict[str, Any] = {"timestamp": ts, "signature": sig, "now": NOW}
    assert not verify_signature(secret=SECRET, body=b'{"ticket_id": 2}', **kwargs)
    assert not verify_signature(secret="other", body=b'{"ticket_id": 1}', **kwargs)
    other_ts = "2026-11-29T12:00:01Z"
    assert not verify_signature(
        secret=SECRET, timestamp=other_ts, signature=sig, body=b'{"ticket_id": 1}', now=NOW
    )


def test_verify_signature_rejects_missing_parts() -> None:
    assert not verify_signature(secret=SECRET, timestamp=None, signature="x", body=b"", now=NOW)
    assert not verify_signature(
        secret=SECRET, timestamp="2026-11-29T12:00:00Z", signature=None, body=b"", now=NOW
    )


def test_parse_payload() -> None:
    p = parse_payload(b'{"ticket_id": 42, "event_id": "e1", "updater_email": "a@b.c"}')
    assert (p.ticket_id, p.event_id, p.updater_email) == ("42", "e1", "a@b.c")
    p = parse_payload(b'{"ticket_id": "42"}')
    assert (p.ticket_id, p.event_id, p.updater_email) == ("42", None, None)
    assert parse_payload(b'{"ticket_id": 7, "event_id": ""}').event_id is None


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[1, 2]",
        b"{}",
        b'{"ticket_id": null}',
        b'{"ticket_id": true}',
        b'{"ticket_id": ""}',
        b'{"ticket_id": 1.5}',
        b'{"ticket_id": {"id": 1}}',
        b'{"ticket_id": 1, "event_id": 5}',
        b'{"ticket_id": 1, "updater_email": ["x"]}',
        json.dumps({"ticket_id": "1" * 65}).encode(),
        json.dumps({"ticket_id": 1, "event_id": "e" * 129}).encode(),
        b"\xff\xfe",
    ],
)
def test_parse_payload_rejects_malformed(body: bytes) -> None:
    with pytest.raises(PayloadError):
        parse_payload(body)


def test_resolve_event_id_fallbacks() -> None:
    body = b'{"ticket_id": 1}'
    assert resolve_event_id("evt", "inv", body) == "evt"
    assert resolve_event_id(None, "inv", body) == "inv"
    assert resolve_event_id(None, "  ", body) == hashlib.sha256(body).hexdigest()
    assert resolve_event_id(None, None, body) == hashlib.sha256(body).hexdigest()


def test_is_self_update() -> None:
    assert is_self_update("Bot@Example.com", "bot@example.com")
    assert not is_self_update("agent@example.com", "bot@example.com")
    assert not is_self_update(None, "bot@example.com")
    assert not is_self_update("bot@example.com", None)


# --- the endpoint, with enqueue recorded instead of hitting Postgres ----------


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.commits = 0

    def __call__(self, session: Session, ticket_id: str, event_id: str) -> bool:
        is_new = (ticket_id, event_id) not in self.calls
        self.calls.append((ticket_id, event_id))
        return is_new


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr(zendesk, "enqueue", rec)
    return rec


@pytest.fixture
def client(make_app: Callable[..., FastAPI], recorder: _Recorder) -> Iterator[TestClient]:
    app = make_app()

    class _FakeSession:
        def commit(self) -> None:
            recorder.commits += 1

    def fake_session() -> Iterator[Session]:
        yield _FakeSession()  # type: ignore[misc]

    app.dependency_overrides[get_session] = fake_session
    with TestClient(app) as c:
        yield c


Sign = Callable[..., dict[str, str]]


def test_valid_signature_queues(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = _body(event_id="evt-1")
    r = client.post(URL, content=body, headers=sign(body))
    assert r.status_code == 200
    assert r.json() == {"status": "queued"}
    assert recorder.calls == [("1001", "evt-1")]


def test_same_event_twice_is_duplicate(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = _body(event_id="evt-1")
    assert client.post(URL, content=body, headers=sign(body)).json() == {"status": "queued"}
    assert client.post(URL, content=body, headers=sign(body)).json() == {"status": "duplicate"}


def test_bad_signature_is_401(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = _body()
    headers = sign(body, secret="wrong-secret")
    r = client.post(URL, content=body, headers=headers)
    assert r.status_code == 401
    assert recorder.calls == []


def test_body_changed_after_signing_is_401(
    client: TestClient, recorder: _Recorder, sign: Sign
) -> None:
    headers = sign(_body())
    r = client.post(URL, content=_body(ticket_id=666), headers=headers)
    assert r.status_code == 401


@pytest.mark.parametrize(
    "missing", ["X-Zendesk-Webhook-Signature", "X-Zendesk-Webhook-Signature-Timestamp"]
)
def test_missing_headers_is_401(
    client: TestClient, recorder: _Recorder, sign: Sign, missing: str
) -> None:
    body = _body()
    headers = sign(body)
    del headers[missing]
    r = client.post(URL, content=body, headers=headers)
    assert r.status_code == 401
    assert recorder.calls == []


def test_stale_timestamp_is_401(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = _body()
    old = (datetime.now(UTC) - timedelta(minutes=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = client.post(URL, content=body, headers=sign(body, timestamp=old))
    assert r.status_code == 401
    assert recorder.calls == []


def test_missing_secret_is_503(
    make_app: Callable[..., FastAPI], make_secrets: Callable[..., Any], sign: Sign
) -> None:
    app = make_app(secrets=make_secrets(zendesk_webhook_secret=None))
    body = _body()
    with TestClient(app) as c:
        r = c.post(URL, content=body, headers=sign(body))
    assert r.status_code == 503
    assert "not configured" in r.json()["detail"]


def test_malformed_body_is_422(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = b'{"event_id": "evt-1"}'
    r = client.post(URL, content=body, headers=sign(body))
    assert r.status_code == 422
    assert recorder.calls == []


def test_self_update_is_ignored(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = _body(event_id="evt-1", updater_email="EffortLens-Bot@Example.com")
    r = client.post(URL, content=body, headers=sign(body))
    assert r.status_code == 200
    assert r.json() == {"status": "ignored"}
    assert recorder.calls == []


def test_other_updater_is_queued(client: TestClient, recorder: _Recorder, sign: Sign) -> None:
    body = _body(event_id="evt-1", updater_email="agent@example.com")
    assert client.post(URL, content=body, headers=sign(body)).json() == {"status": "queued"}
    # Committed inside the handler, before the 200 goes out.
    assert recorder.commits == 1


def test_event_id_falls_back_to_invocation_id(
    client: TestClient, recorder: _Recorder, sign: Sign
) -> None:
    body = _body()
    headers = sign(body, **{"X-Zendesk-Webhook-Invocation-Id": "inv-123"})
    assert client.post(URL, content=body, headers=headers).status_code == 200
    assert recorder.calls == [("1001", "inv-123")]


def test_event_id_falls_back_to_body_hash(
    client: TestClient, recorder: _Recorder, sign: Sign
) -> None:
    body = _body()
    assert client.post(URL, content=body, headers=sign(body)).status_code == 200
    assert recorder.calls == [("1001", hashlib.sha256(body).hexdigest())]


def test_logs_one_line_without_body_or_signature(
    client: TestClient, recorder: _Recorder, sign: Sign, caplog: pytest.LogCaptureFixture
) -> None:
    body = _body(event_id="evt-1", updater_email="agent@example.com")
    headers = sign(body)
    with caplog.at_level(logging.INFO, logger="effortlens.api.zendesk"):
        client.post(URL, content=body, headers=headers)
    records = [r for r in caplog.records if r.name == "effortlens.api.zendesk"]
    assert len(records) == 1
    rec = records[0]
    assert (rec.__dict__["ticket_id"], rec.__dict__["event_id"]) == ("1001", "evt-1")
    assert rec.__dict__["status"] == "queued"
    dumped = json.dumps({k: str(v) for k, v in rec.__dict__.items()})
    assert headers["X-Zendesk-Webhook-Signature"] not in dumped
    assert "agent@example.com" not in dumped


# --- against Postgres ----------------------------------------------------------


@pytest.mark.db
def test_duplicate_event_creates_one_job_row(
    make_app: Callable[..., FastAPI], session_factory: SessionFactory, sign: Sign
) -> None:
    app = make_app(session_factory=session_factory)
    body = _body(event_id="evt-db-1")
    with TestClient(app) as c:
        first = c.post(URL, content=body, headers=sign(body))
        second = c.post(URL, content=body, headers=sign(body))
    assert first.json() == {"status": "queued"}
    assert second.json() == {"status": "duplicate"}
    with session_factory() as s:
        jobs = s.scalars(select(Job)).all()
    assert [(j.ticket_id, j.event_id, j.status) for j in jobs] == [("1001", "evt-db-1", "pending")]


@pytest.mark.db
def test_self_update_writes_no_job(
    make_app: Callable[..., FastAPI], session_factory: SessionFactory, sign: Sign
) -> None:
    app = make_app(session_factory=session_factory)
    body = _body(event_id="evt-db-2", updater_email="effortlens-bot@example.com")
    with TestClient(app) as c:
        assert c.post(URL, content=body, headers=sign(body)).json() == {"status": "ignored"}
    with session_factory() as s:
        assert s.scalars(select(Job)).all() == []
