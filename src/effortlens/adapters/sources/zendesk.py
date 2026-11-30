"""Zendesk Support API v2 as a TicketSource.

Status: verified against mocked HTTP responses only, never against a live
Zendesk account. Request and payload shapes follow the public Zendesk Support
API v2 documentation; docs/zendesk.md lists every endpoint and field this
module relies on so they can be checked.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from effortlens.core.errors import (
    ConfigurationError,
    EffortLensError,
    SourceUnavailable,
    TicketNotFound,
)
from effortlens.core.models import (
    AuthorRole,
    Comment,
    PreviousTicket,
    ScoreResult,
    TicketHistory,
)

FIELD_SCORE = "Effort Score"
FIELD_CATEGORY = "Effort Category"
FIELD_CONFIDENCE = "Effort Confidence"
FIELD_TITLES = (FIELD_SCORE, FIELD_CATEGORY, FIELD_CONFIDENCE)

TAG_SCORED = "effortlens_scored"
TAG_HIGH = "effort_high"
TAG_UNCERTAIN = "effort_uncertain"

_REOPEN_FROM = frozenset({"solved", "closed"})
_REOPEN_TO = frozenset({"open", "pending", "new"})
_PREVIOUS_WINDOW = timedelta(days=30)
_PAGE_SIZE = 100
# Safety net: never follow more than this many pages for one listing.
_MAX_PAGES = 200
_SUBDOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

JSON = dict[str, Any]


class ZendeskSource:
    def __init__(
        self,
        *,
        subdomain: str,
        email: str,
        api_token: str,
        high_threshold: float = 5.0,
        client: httpx.Client | None = None,
        max_retry_wait: float = 5.0,
    ) -> None:
        subdomain = subdomain.strip().lower()
        if not _SUBDOMAIN_RE.match(subdomain):
            raise ValueError(
                "Zendesk subdomain must be the bare account name, e.g. 'acme' for acme.zendesk.com"
            )
        self._subdomain = subdomain
        self._base = f"https://{subdomain}.zendesk.com/api/v2"
        self._auth = httpx.BasicAuth(f"{email}/token", api_token)
        self._client = client or httpx.Client(timeout=30.0)
        self._high_threshold = high_threshold
        self._max_retry_wait = max_retry_wait
        self._field_ids_cache: dict[str, int] | None = None
        # Replaced in tests so a 429 retry does not actually sleep.
        self._sleep: Callable[[float], None] = time.sleep

    # -- TicketSource ---------------------------------------------------------

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        tid = _ticket_id(ticket_id)
        ticket = self._get_ticket(tid)

        requester_id = _str_id(ticket.get("requester_id"))
        created_at = _parse_dt(ticket.get("created_at"))
        ticket_channel = _via_channel(ticket)

        comments = [
            _map_comment(c, requester_id, ticket_channel)
            for c in self._paginate(
                f"{self._base}/tickets/{tid}/comments.json",
                "comments",
                {"page[size]": _PAGE_SIZE},
            )
        ]
        comments.sort(key=lambda c: (c.created_at, c.id))

        transfers: list[datetime] = []
        reopens: list[datetime] = []
        for audit in self._paginate(
            f"{self._base}/tickets/{tid}/audits.json", "audits", {"page[size]": _PAGE_SIZE}
        ):
            at = _parse_dt(audit.get("created_at"))
            for event in audit.get("events") or []:
                if event.get("type") != "Change":
                    continue
                field = event.get("field_name")
                if field == "group_id" and _is_transfer(event):
                    transfers.append(at)
                elif field == "status" and _is_reopen(event):
                    reopens.append(at)
        transfers.sort()
        reopens.sort()

        previous = self._previous_tickets(tid, requester_id, created_at) if requester_id else []

        return TicketHistory(
            ticket_id=tid,
            subject=str(ticket.get("subject") or ""),
            status=str(ticket.get("status") or "open"),
            created_at=created_at,
            requester_id=requester_id,
            url=f"https://{self._subdomain}.zendesk.com/agent/tickets/{tid}",
            comments=comments,
            transfers=transfers,
            reopens=reopens,
            previous_tickets=previous,
        )

    def write_score(self, history: TicketHistory, result: ScoreResult) -> None:
        tid = _ticket_id(history.ticket_id)
        fields = self._field_ids()
        ticket = self._get_ticket(tid)

        score = round(result.ces, 2)
        category = result.labels.category.value
        confidence = round(result.labels.confidence, 2)
        high = result.ces >= self._high_threshold

        add = [TAG_SCORED]
        remove: list[str] = []
        (add if high else remove).append(TAG_HIGH)
        (add if result.uncertain else remove).append(TAG_UNCERTAIN)

        current = _custom_field_values(ticket)
        same_score = _same_number(current.get(fields[FIELD_SCORE]), score)
        tags = set(ticket.get("tags") or [])
        if (
            same_score
            and current.get(fields[FIELD_CATEGORY]) == category
            and _same_number(current.get(fields[FIELD_CONFIDENCE]), confidence)
            and all(t in tags for t in add)
            and not any(t in tags for t in remove)
        ):
            return  # Already written exactly like this: nothing to do.

        body: JSON = {
            "custom_fields": [
                {"id": fields[FIELD_SCORE], "value": score},
                {"id": fields[FIELD_CATEGORY], "value": category},
                {"id": fields[FIELD_CONFIDENCE], "value": confidence},
            ],
            "additional_tags": add,
        }
        if remove:
            body["remove_tags"] = remove
        if not same_score:
            body["comment"] = {"body": _score_note(result, high), "public": False}
        self._request("PUT", f"{self._base}/tickets/{tid}.json", json={"ticket": body})

    def write_correction(
        self, ticket_id: str, *, old_score: float, new_score: float, corrected_by: str
    ) -> None:
        tid = _ticket_id(ticket_id)
        fields = self._field_ids()
        high = new_score >= self._high_threshold
        body: JSON = {
            "custom_fields": [{"id": fields[FIELD_SCORE], "value": round(new_score, 2)}],
            "comment": {
                "body": (
                    f"EffortLens: effort score corrected from {_fmt(old_score)} "
                    f"to {_fmt(new_score)} by {corrected_by}."
                ),
                "public": False,
            },
        }
        body["additional_tags" if high else "remove_tags"] = [TAG_HIGH]
        self._request("PUT", f"{self._base}/tickets/{tid}.json", json={"ticket": body})

    def check(self) -> JSON:
        """Probe the connection: who the token is, and whether our custom fields exist.

        Never raises. Returns {"ok", "error", "account", "user", "fields"}; the
        error text names settings and endpoints only, never the token.
        """
        out: JSON = {
            "ok": False,
            "error": None,
            "account": self._subdomain,
            "user": None,
            "fields": dict.fromkeys(FIELD_TITLES, False),
        }
        try:
            me = self._request("GET", f"{self._base}/users/me.json").get("user")
            if isinstance(me, dict):
                out["user"] = str(me.get("name") or "") or None
            for field in self._paginate(f"{self._base}/ticket_fields.json", "ticket_fields"):
                if field.get("title") in FIELD_TITLES:
                    out["fields"][field["title"]] = True
        except EffortLensError as exc:
            out["error"] = str(exc)
            return out
        missing = [title for title, found in out["fields"].items() if not found]
        if missing:
            out["error"] = "Ticket field(s) not found: " + ", ".join(missing)
            return out
        out["ok"] = True
        return out

    # -- Zendesk calls --------------------------------------------------------

    def _get_ticket(self, tid: str) -> JSON:
        ticket = self._request("GET", f"{self._base}/tickets/{tid}.json").get("ticket")
        if not isinstance(ticket, dict):
            raise EffortLensError(f"Unexpected Zendesk response for GET /api/v2/tickets/{tid}.json")
        return ticket

    def _field_ids(self) -> dict[str, int]:
        """Map our field titles to this account's custom field ids (cached)."""
        if self._field_ids_cache is not None:
            return self._field_ids_cache
        found: dict[str, int] = {}
        for field in self._paginate(f"{self._base}/ticket_fields.json", "ticket_fields"):
            title = field.get("title")
            if title in FIELD_TITLES and title not in found and field.get("id") is not None:
                found[title] = int(field["id"])
        missing = [t for t in FIELD_TITLES if t not in found]
        if missing:
            raise ConfigurationError(
                "Zendesk ticket field(s) not found: "
                + ", ".join(f"'{t}'" for t in missing)
                + ". Run scripts/setup_zendesk.py (or create them by hand, see docs/zendesk.md)."
            )
        self._field_ids_cache = found
        return found

    def _previous_tickets(
        self, tid: str, requester_id: str, created_at: datetime
    ) -> list[PreviousTicket]:
        start = created_at - _PREVIOUS_WINDOW
        # Search dates are day-granular: query a slightly wider window, then
        # filter exactly on created_at below.
        query = (
            f"type:ticket requester:{requester_id} "
            f"created>{(start - timedelta(days=1)):%Y-%m-%d} "
            f"created<{(created_at + timedelta(days=1)):%Y-%m-%d}"
        )
        previous: list[PreviousTicket] = []
        for row in self._paginate(f"{self._base}/search.json", "results", {"query": query}):
            row_id = _str_id(row.get("id"))
            if row_id is None or row_id == tid:
                continue
            if row.get("result_type", "ticket") != "ticket":
                continue
            row_created = _parse_dt(row.get("created_at"))
            if not start <= row_created < created_at:
                continue
            previous.append(
                PreviousTicket(
                    id=row_id, subject=str(row.get("subject") or ""), created_at=row_created
                )
            )
        previous.sort(key=lambda p: (p.created_at, p.id))
        return previous

    def _paginate(self, url: str, key: str, params: dict[str, Any] | None = None) -> Iterator[JSON]:
        next_url: str | None = url
        for _ in range(_MAX_PAGES):
            if next_url is None:
                return
            data = self._request("GET", next_url, params=params)
            for item in data.get(key) or []:
                if isinstance(item, dict):
                    yield item
            # Follow-up URLs from Zendesk already carry their own query string.
            params = None
            next_url = _next_page(data)

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: JSON | None = None,
    ) -> JSON:
        endpoint = f"{method} {urlsplit(url).path}"
        for attempt in range(2):
            try:
                resp = self._client.request(method, url, params=params, json=json, auth=self._auth)
            except httpx.TimeoutException as exc:
                raise SourceUnavailable(f"Zendesk timed out on {endpoint}") from exc
            except httpx.TransportError as exc:
                raise SourceUnavailable(
                    f"Could not reach Zendesk for {endpoint} ({type(exc).__name__})"
                ) from exc

            status = resp.status_code
            if status == 429:
                wait = _retry_after(resp)
                if attempt == 0 and wait is not None and wait <= self._max_retry_wait:
                    self._sleep(wait)
                    continue
                raise SourceUnavailable(f"Zendesk rate limit (429) on {endpoint}")
            if status == 404:
                raise TicketNotFound(f"Zendesk returned 404 for {endpoint}")
            if status >= 500:
                raise SourceUnavailable(f"Zendesk returned {status} for {endpoint}")
            if status in (401, 403):
                # Wrong subdomain, e-mail or token: the operator has to fix it.
                raise ConfigurationError(
                    f"Zendesk returned {status} for {endpoint}"
                    " (check ZENDESK_SUBDOMAIN, ZENDESK_EMAIL and ZENDESK_API_TOKEN)"
                )
            if status >= 400:
                raise EffortLensError(f"Zendesk returned {status} for {endpoint}")
            if not resp.content:
                return {}
            try:
                data = resp.json()
            except ValueError as exc:
                raise SourceUnavailable(f"Zendesk returned invalid JSON for {endpoint}") from exc
            return data if isinstance(data, dict) else {}
        raise SourceUnavailable(f"Zendesk rate limit (429) on {endpoint}")  # pragma: no cover


# -- Mapping helpers ----------------------------------------------------------


def _ticket_id(ticket_id: str | int) -> str:
    tid = str(ticket_id).strip()
    if not (tid.isascii() and tid.isdigit()):
        raise TicketNotFound(f"Not a Zendesk ticket id: {tid!r}")
    return tid


def _str_id(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _parse_dt(value: Any) -> datetime:
    if not isinstance(value, str) or not value:
        raise EffortLensError("Zendesk record is missing a created_at timestamp")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _via_channel(record: JSON) -> str | None:
    via = record.get("via")
    if isinstance(via, dict) and via.get("channel") is not None:
        return str(via["channel"])
    return None


def _map_comment(c: JSON, requester_id: str | None, ticket_channel: str | None) -> Comment:
    author = _str_id(c.get("author_id"))
    role = (
        AuthorRole.CUSTOMER
        if requester_id is not None and author == requester_id
        else AuthorRole.AGENT
    )
    # Fall back to the ticket's channel only when the comment carries no `via` at all.
    channel = _via_channel(c) if "via" in c else ticket_channel
    return Comment(
        id=str(c.get("id")),
        author_role=role,
        body=str(c.get("body") or c.get("plain_body") or ""),
        created_at=_parse_dt(c.get("created_at")),
        public=bool(c.get("public", True)),
        channel=channel,
    )


def _is_transfer(event: JSON) -> bool:
    before = _str_id(event.get("previous_value"))
    after = _str_id(event.get("value"))
    return before is not None and after is not None and before != after


def _is_reopen(event: JSON) -> bool:
    before = str(event.get("previous_value") or "").lower()
    after = str(event.get("value") or "").lower()
    return before in _REOPEN_FROM and after in _REOPEN_TO


def _next_page(data: JSON) -> str | None:
    meta = data.get("meta")
    if isinstance(meta, dict) and "has_more" in meta:
        links = data.get("links")
        nxt = links.get("next") if isinstance(links, dict) else None
        return nxt if meta.get("has_more") and isinstance(nxt, str) and nxt else None
    nxt = data.get("next_page")
    return nxt if isinstance(nxt, str) and nxt else None


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def _custom_field_values(ticket: JSON) -> dict[int, Any]:
    values: dict[int, Any] = {}
    for entry in ticket.get("custom_fields") or []:
        if isinstance(entry, dict) and entry.get("id") is not None:
            values[int(entry["id"])] = entry.get("value")
    return values


def _same_number(value: Any, number: float) -> bool:
    if value is None or value == "":
        return False
    try:
        return abs(float(value) - number) < 0.005
    except (TypeError, ValueError):
        return False


def _fmt(score: float) -> str:
    text = f"{score:.2f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def _score_note(result: ScoreResult, high: bool) -> str:
    labels = result.labels
    lines = [
        f"EffortLens: effort score {_fmt(result.ces)} / 7" + (" (high effort)" if high else ""),
        f"Category: {labels.category.value}",
        f"Business impact: {labels.business_impact.value}",
        f"Confidence: {labels.confidence:.2f}"
        + (" (uncertain, will not escalate on its own)" if result.uncertain else ""),
        f"Reason: {labels.reason}",
    ]
    parts = [(name, pts) for name, pts in result.breakdown.items() if pts != 0]
    if parts:
        lines.append("Breakdown:")
        lines.extend(f"- {name}: {pts:+.2f}" for name, pts in parts)
    lines.append(f"Model: {result.model}, prompt {result.prompt_version}")
    return "\n".join(lines)
