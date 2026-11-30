"""ZendeskSource against mocked HTTP (respx). Nothing here touches the network."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx

from effortlens.adapters.sources.zendesk import ZendeskSource
from effortlens.core.errors import (
    ConfigurationError,
    EffortLensError,
    SourceUnavailable,
    TicketNotFound,
)
from effortlens.core.models import (
    AuthorRole,
    BusinessImpact,
    Category,
    LLMLabels,
    ScoreResult,
    Signals,
    TicketHistory,
)

BASE = "https://acme.zendesk.com/api/v2"
FIELDS = [
    {"id": 11, "title": "Effort Score", "type": "decimal"},
    {"id": 12, "title": "Effort Category", "type": "text"},
    {"id": 13, "title": "Effort Confidence", "type": "decimal"},
]


@pytest.fixture
def mock() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


@pytest.fixture
def source() -> Iterator[ZendeskSource]:
    with httpx.Client() as client:
        src = ZendeskSource(
            subdomain="acme", email="bot@example.com", api_token="t0ken", client=client
        )
        src.sleeps = []  # type: ignore[attr-defined]
        src._sleep = src.sleeps.append  # type: ignore[attr-defined]
        yield src


def _ticket(**overrides: Any) -> dict[str, Any]:
    ticket: dict[str, Any] = {
        "id": 42,
        "subject": "Card reader keeps disconnecting",
        "status": "open",
        "created_at": "2026-11-02T09:00:00Z",
        "requester_id": 500,
        "via": {"channel": "email"},
        "tags": [],
        "custom_fields": [],
    }
    ticket.update(overrides)
    return ticket


def _result(ces: float = 5.5, *, uncertain: bool = False) -> ScoreResult:
    return ScoreResult(
        ticket_id="42",
        ces=ces,
        breakdown={"base": 1.0, "customer_messages": 1.5, "reopen": 0.0, "impact": 2.0},
        signals=Signals(customer_message_count=4),
        labels=LLMLabels(
            category=Category.HARDWARE,
            business_impact=BusinessImpact.BLOCKED,
            frustration=2,
            customer_repeating_info=True,
            confidence=0.82,
            reason="The customer has explained the pairing failure three times.",
        ),
        uncertain=uncertain,
        model="fake-model",
        prompt_version="v1",
    )


def _history() -> TicketHistory:
    return TicketHistory(
        ticket_id="42", subject="x", created_at=datetime(2026, 11, 2, 9, tzinfo=UTC)
    )


def _mock_history(mock: respx.MockRouter, **ticket: Any) -> None:
    mock.get(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket(**ticket)})
    mock.get(f"{BASE}/tickets/42/comments.json").respond(
        json={"comments": [], "meta": {"has_more": False}, "links": {"next": None}}
    )
    mock.get(f"{BASE}/tickets/42/audits.json").respond(
        json={"audits": [], "meta": {"has_more": False}, "links": {"next": None}}
    )
    mock.get(f"{BASE}/search.json").respond(json={"results": [], "next_page": None})


def _comment(cid: int, author: int, at: str, channel: str = "email", **kw: Any) -> dict[str, Any]:
    return {
        "id": cid,
        "author_id": author,
        "body": f"comment {cid}",
        "public": True,
        "created_at": at,
        "via": {"channel": channel},
        **kw,
    }


def _change(field: str, before: Any, after: Any) -> dict[str, Any]:
    return {"type": "Change", "field_name": field, "previous_value": before, "value": after}


def _put_body(route: respx.Route, index: int = -1) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(route.calls[index].request.content)
    return body["ticket"]


# -- fetch_history ------------------------------------------------------------


def test_history_maps_ticket_comments_roles_and_channels(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    _mock_history(mock)
    page2 = f"{BASE}/tickets/42/comments.json?page[after]=abc&page[size]=100"
    mock.get(f"{BASE}/tickets/42/comments.json").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "comments": [
                        _comment(3, 500, "2026-11-02T12:00:00Z", "web"),
                        _comment(1, 500, "2026-11-02T09:00:00Z", "email"),
                    ],
                    "meta": {"has_more": True, "after_cursor": "abc"},
                    "links": {"next": page2},
                },
            ),
            httpx.Response(
                200,
                json={
                    "comments": [
                        _comment(2, 900, "2026-11-02T12:30:00+02:00", "web", public=False),
                    ],
                    "meta": {"has_more": False},
                    "links": {"next": None},
                },
            ),
        ]
    )

    h = source.fetch_history("42")

    assert h.ticket_id == "42"
    assert h.subject == "Card reader keeps disconnecting"
    assert h.status == "open"
    assert h.requester_id == "500"
    assert h.created_at == datetime(2026, 11, 2, 9, tzinfo=UTC)
    assert h.url == "https://acme.zendesk.com/agent/tickets/42"
    assert [c.id for c in h.comments] == ["1", "2", "3"]  # oldest first across pages
    assert [c.author_role for c in h.comments] == [
        AuthorRole.CUSTOMER,
        AuthorRole.AGENT,
        AuthorRole.CUSTOMER,
    ]
    assert [c.channel for c in h.comments] == ["email", "web", "web"]
    assert [c.public for c in h.comments] == [True, False, True]
    assert h.comments[1].created_at == datetime(2026, 11, 2, 10, 30, tzinfo=UTC)
    assert all(c.created_at.tzinfo is UTC for c in h.comments)


def test_history_sends_basic_auth_with_api_token(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    _mock_history(mock)
    source.fetch_history("42")
    header = mock.calls[0].request.headers["Authorization"]
    assert header == "Basic " + base64.b64encode(b"bot@example.com/token:t0ken").decode()


def test_history_follows_offset_pagination_for_audits(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    _mock_history(mock)
    mock.get(f"{BASE}/tickets/42/audits.json").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "audits": [
                        {
                            "created_at": "2026-11-02T09:00:00Z",
                            "events": [
                                {"type": "Create", "field_name": "group_id", "value": "1"},
                                {"type": "Create", "field_name": "status", "value": "new"},
                            ],
                        },
                        {
                            "created_at": "2026-11-02T10:00:00Z",
                            "events": [_change("group_id", "1", "2")],
                        },
                    ],
                    "next_page": f"{BASE}/tickets/42/audits.json?page=2",
                },
            ),
            httpx.Response(
                200,
                json={
                    "audits": [
                        {
                            "created_at": "2026-11-03T09:00:00Z",
                            "events": [_change("status", "open", "solved")],
                        },
                        {
                            "created_at": "2026-11-04T09:00:00Z",
                            "events": [
                                _change("status", "solved", "open"),
                                _change("group_id", "2", None),
                            ],
                        },
                        {
                            "created_at": "2026-11-05T09:00:00Z",
                            "events": [
                                _change("group_id", None, "3"),
                                _change("status", "open", "pending"),
                            ],
                        },
                        {
                            "created_at": "2026-11-06T09:00:00Z",
                            "events": [
                                _change("group_id", 3, 4),
                                _change("status", "closed", "new"),
                            ],
                        },
                    ],
                    "next_page": None,
                },
            ),
        ]
    )

    h = source.fetch_history("42")

    assert h.transfers == [
        datetime(2026, 11, 2, 10, tzinfo=UTC),
        datetime(2026, 11, 6, 9, tzinfo=UTC),
    ]
    assert h.reopens == [
        datetime(2026, 11, 4, 9, tzinfo=UTC),
        datetime(2026, 11, 6, 9, tzinfo=UTC),
    ]


def test_history_previous_tickets_from_search(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    _mock_history(mock)
    search = mock.get(f"{BASE}/search.json").respond(
        json={
            "results": [
                {"id": 42, "subject": "this one", "created_at": "2026-11-02T09:00:00Z"},
                {"id": 40, "subject": "Reader again", "created_at": "2026-10-20T08:00:00Z"},
                {"id": 30, "subject": "Too old", "created_at": "2026-10-03T08:59:00Z"},
                {"id": 41, "subject": "Later one", "created_at": "2026-11-02T09:00:01Z"},
                {"id": 35, "subject": "Edge", "created_at": "2026-10-03T09:00:00Z"},
            ],
            "next_page": None,
        }
    )

    h = source.fetch_history("42")

    assert [(p.id, p.subject) for p in h.previous_tickets] == [
        ("35", "Edge"),
        ("40", "Reader again"),
    ]
    query = search.calls[0].request.url.params["query"]
    assert "type:ticket" in query
    assert "requester:500" in query
    assert "created>2026-10-02" in query
    assert "created<2026-11-03" in query


def test_history_without_requester_skips_search(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    _mock_history(mock, requester_id=None)
    h = source.fetch_history("42")
    assert h.previous_tickets == []
    assert not any(c.request.url.path.endswith("/search.json") for c in mock.calls)


@pytest.mark.parametrize("ticket_id", ["../users", "\u0664\u0662", "\uff14\uff12", ""])
def test_history_non_numeric_id_is_not_found(source: ZendeskSource, ticket_id: str) -> None:
    # Non-ASCII digits pass str.isdigit() but are not Zendesk ids.
    with pytest.raises(TicketNotFound):
        source.fetch_history(ticket_id)


# -- field resolution ---------------------------------------------------------


def test_fields_resolved_once_and_cached(mock: respx.MockRouter, source: ZendeskSource) -> None:
    fields = mock.get(f"{BASE}/ticket_fields.json").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "ticket_fields": [{"id": 1, "title": "Subject"}, *FIELDS[:2]],
                    "next_page": f"{BASE}/ticket_fields.json?page=2",
                },
            ),
            httpx.Response(200, json={"ticket_fields": FIELDS[2:], "next_page": None}),
        ]
    )
    mock.get(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})
    mock.put(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})

    source.write_score(_history(), _result())
    source.write_correction("42", old_score=5.5, new_score=3.0, corrected_by="Ayse")

    assert fields.call_count == 2  # two pages, fetched only for the first write


def test_missing_field_points_to_setup_script(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    mock.get(f"{BASE}/ticket_fields.json").respond(
        json={"ticket_fields": FIELDS[:1], "next_page": None}
    )
    with pytest.raises(ConfigurationError) as exc:
        source.write_score(_history(), _result())
    message = str(exc.value)
    assert "'Effort Category'" in message
    assert "'Effort Confidence'" in message
    assert "scripts/setup_zendesk.py" in message


# -- write_score --------------------------------------------------------------


@pytest.fixture
def write_mocks(mock: respx.MockRouter) -> respx.MockRouter:
    mock.get(f"{BASE}/ticket_fields.json").respond(
        json={"ticket_fields": FIELDS, "next_page": None}
    )
    return mock


def test_write_score_high_sets_fields_tags_and_note(
    write_mocks: respx.MockRouter, source: ZendeskSource
) -> None:
    write_mocks.get(f"{BASE}/tickets/42.json").respond(
        json={"ticket": _ticket(tags=["effort_uncertain"])}
    )
    put = write_mocks.put(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})

    source.write_score(_history(), _result(5.5))

    body = _put_body(put)
    assert body["custom_fields"] == [
        {"id": 11, "value": 5.5},
        {"id": 12, "value": "hardware"},
        {"id": 13, "value": 0.82},
    ]
    assert body["additional_tags"] == ["effortlens_scored", "effort_high"]
    assert body["remove_tags"] == ["effort_uncertain"]
    assert body["comment"]["public"] is False
    note = body["comment"]["body"]
    assert "5.5 / 7 (high effort)" in note
    assert "Category: hardware" in note
    assert "Business impact: blocked" in note
    assert "three times" in note
    assert "- customer_messages: +1.50" in note
    assert "- impact: +2.00" in note
    assert "reopen" not in note  # zero lines are left out


def test_write_score_low_and_uncertain_flips_tags(
    write_mocks: respx.MockRouter, source: ZendeskSource
) -> None:
    write_mocks.get(f"{BASE}/tickets/42.json").respond(
        json={"ticket": _ticket(tags=["effort_high", "effortlens_scored"])}
    )
    put = write_mocks.put(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})

    source.write_score(_history(), _result(2.25, uncertain=True))

    body = _put_body(put)
    assert body["additional_tags"] == ["effortlens_scored", "effort_uncertain"]
    assert body["remove_tags"] == ["effort_high"]
    assert "(uncertain" in body["comment"]["body"]
    assert "high effort" not in body["comment"]["body"]


def test_write_score_threshold_is_inclusive(
    write_mocks: respx.MockRouter, source: ZendeskSource
) -> None:
    write_mocks.get(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})
    put = write_mocks.put(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})
    source.write_score(_history(), _result(5.0))
    assert "effort_high" in _put_body(put)["additional_tags"]


def test_write_score_twice_adds_one_note(
    write_mocks: respx.MockRouter, source: ZendeskSource
) -> None:
    written = _ticket(
        tags=["effortlens_scored", "effort_high"],
        custom_fields=[
            {"id": 11, "value": "5.5"},
            {"id": 12, "value": "hardware"},
            {"id": 13, "value": "0.82"},
        ],
    )
    write_mocks.get(f"{BASE}/tickets/42.json").mock(
        side_effect=[
            httpx.Response(200, json={"ticket": _ticket()}),
            httpx.Response(200, json={"ticket": written}),
        ]
    )
    put = write_mocks.put(f"{BASE}/tickets/42.json").respond(json={"ticket": written})

    source.write_score(_history(), _result(5.5))
    source.write_score(_history(), _result(5.5))

    assert put.call_count == 1
    assert "comment" in _put_body(put, 0)


def test_write_score_same_score_but_stale_tag_updates_without_note(
    write_mocks: respx.MockRouter, source: ZendeskSource
) -> None:
    write_mocks.get(f"{BASE}/tickets/42.json").respond(
        json={
            "ticket": _ticket(
                tags=["effortlens_scored", "effort_high", "effort_uncertain"],
                custom_fields=[{"id": 11, "value": 5.5}],
            )
        }
    )
    put = write_mocks.put(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})

    source.write_score(_history(), _result(5.5))

    body = _put_body(put)
    assert "comment" not in body
    assert body["remove_tags"] == ["effort_uncertain"]


# -- write_correction ---------------------------------------------------------


def test_write_correction(write_mocks: respx.MockRouter, source: ZendeskSource) -> None:
    put = write_mocks.put(f"{BASE}/tickets/42.json").respond(json={"ticket": _ticket()})

    source.write_correction("42", old_score=6.5, new_score=3.0, corrected_by="Ayse Lead")
    source.write_correction("42", old_score=3.0, new_score=5.75, corrected_by="Ayse Lead")

    down = _put_body(put, 0)
    assert down["custom_fields"] == [{"id": 11, "value": 3.0}]
    assert down["remove_tags"] == ["effort_high"]
    assert "additional_tags" not in down
    assert down["comment"] == {
        "body": "EffortLens: effort score corrected from 6.5 to 3.0 by Ayse Lead.",
        "public": False,
    }
    up = _put_body(put, 1)
    assert up["additional_tags"] == ["effort_high"]
    assert "corrected from 3.0 to 5.75" in up["comment"]["body"]


# -- error mapping ------------------------------------------------------------


def test_404_is_ticket_not_found(mock: respx.MockRouter, source: ZendeskSource) -> None:
    mock.get(f"{BASE}/tickets/42.json").respond(404, json={"error": "RecordNotFound"})
    with pytest.raises(TicketNotFound):
        source.fetch_history("42")


def test_429_short_retry_after_retries_once(mock: respx.MockRouter, source: ZendeskSource) -> None:
    _mock_history(mock)
    mock.get(f"{BASE}/tickets/42.json").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(200, json={"ticket": _ticket()}),
        ]
    )
    assert source.fetch_history("42").ticket_id == "42"
    assert source.sleeps == [2.0]  # type: ignore[attr-defined]


def test_429_twice_is_unavailable(mock: respx.MockRouter, source: ZendeskSource) -> None:
    route = mock.get(f"{BASE}/tickets/42.json").respond(429, headers={"Retry-After": "1"})
    with pytest.raises(SourceUnavailable):
        source.fetch_history("42")
    assert route.call_count == 2


@pytest.mark.parametrize("headers", [{"Retry-After": "60"}, {}])
def test_429_long_or_missing_retry_after_is_unavailable(
    mock: respx.MockRouter, source: ZendeskSource, headers: dict[str, str]
) -> None:
    route = mock.get(f"{BASE}/tickets/42.json").respond(429, headers=headers)
    with pytest.raises(SourceUnavailable):
        source.fetch_history("42")
    assert route.call_count == 1
    assert source.sleeps == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_is_unavailable(mock: respx.MockRouter, source: ZendeskSource, status: int) -> None:
    mock.get(f"{BASE}/tickets/42.json").respond(status)
    with pytest.raises(SourceUnavailable):
        source.fetch_history("42")


@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")])
def test_transport_errors_are_unavailable(
    mock: respx.MockRouter, source: ZendeskSource, error: Exception
) -> None:
    mock.get(f"{BASE}/tickets/42.json").mock(side_effect=error)
    with pytest.raises(SourceUnavailable):
        source.fetch_history("42")


@pytest.mark.parametrize("status", [400, 401, 403, 422])
def test_other_4xx_is_permanent_and_hides_credentials(
    mock: respx.MockRouter, source: ZendeskSource, status: int
) -> None:
    mock.get(f"{BASE}/tickets/42.json").respond(status, json={"error": "nope"})
    with pytest.raises(EffortLensError) as exc:
        source.fetch_history("42")
    # Bad credentials are a setup problem, and the runner keeps that message.
    expected = ConfigurationError if status in (401, 403) else EffortLensError
    assert type(exc.value) is expected
    message = str(exc.value)
    assert str(status) in message
    assert "/api/v2/tickets/42.json" in message
    assert "t0ken" not in message
    assert "bot@example.com" not in message


def test_invalid_subdomain_rejected() -> None:
    with pytest.raises(ValueError):
        ZendeskSource(subdomain="evil.com/x", email="a@b.c", api_token="t")
