"""Web UI sign-in: "Sign in with Slack" (OpenID Connect) and roles.

The session cookie holds only the user's id. The role is read from the
database on every request, so a role change takes effect at once.

Write requests under /api/v1 must carry the `X-EffortLens-CSRF` header. A
cross-site form or image cannot set a custom header, and the API sends no
CORS headers, so a foreign page cannot make a signed-in browser write.

`EFFORTLENS_DEV_LOGIN=1` adds a password-less sign-in for local work and
end-to-end tests. `effortlens serve` refuses to bind anything but loopback
with it set.
"""

from __future__ import annotations

import base64
import json
import secrets as pysecrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.api.deps import get_config, get_secrets, get_session
from effortlens.config import AppConfig, Secrets
from effortlens.db.models import AuditLog, Role, User
from effortlens.settings_store import effective_config

CSRF_HEADER = "X-EffortLens-CSRF"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SESSION_MAX_AGE = 7 * 24 * 3600

SLACK_AUTHORIZE_URL = "https://slack.com/openid/connect/authorize"
SLACK_TOKEN_URL = "https://slack.com/api/openid.connect.token"
SLACK_USERINFO_URL = "https://slack.com/api/openid.connect.userInfo"
SLACK_TEAM_CLAIM = "https://slack.com/team_id"
SLACK_USER_CLAIM = "https://slack.com/user_id"

LOCALES = ("en", "tr")

router = APIRouter(prefix="/auth", tags=["auth"])


# ---------------------------------------------------------------- dependencies


def require_csrf(request: Request) -> None:
    if request.method not in SAFE_METHODS and not request.headers.get(CSRF_HEADER):
        raise HTTPException(403, f"Missing {CSRF_HEADER} header")


def current_user(request: Request, session: Annotated[Session, Depends(get_session)]) -> User:
    uid = request.session.get("uid")
    user = session.get(User, uid) if isinstance(uid, int) else None
    if user is not None and request.session.get("epoch") != user.session_epoch:
        user = None  # signed out elsewhere, or a cookie from before the epoch existed
    if user is None:
        request.session.clear()
        raise HTTPException(401, "Not signed in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(min_role: str) -> Callable[[User], User]:
    """A dependency that lets through users with at least `min_role`."""
    if min_role not in Role.ORDER:
        raise ValueError(f"Unknown role {min_role!r}")

    def check(user: CurrentUser) -> User:
        if Role.rank(user.role) < Role.rank(min_role):
            raise HTTPException(403, f"Needs role {min_role}")
        return user

    return check


def error_for(user: User, error: str | None) -> str | None:
    """Stored error text, which can quote internal exceptions, for admins only.

    Others still see that something failed from the row's status.
    """
    return error if Role.rank(user.role) >= Role.rank(Role.ADMIN) else None


# ---------------------------------------------------------------- schemas


class UserOut(BaseModel):
    id: int
    slack_user_id: str
    name: str
    role: str
    locale: str


class Me(BaseModel):
    user: UserOut
    mode: str


class AuthOptions(BaseModel):
    slack: bool
    dev_login: bool


class MeUpdate(BaseModel):
    locale: str = Field(pattern="^(en|tr)$")


class DevLogin(BaseModel):
    slack_user_id: str = Field(default="UDEV", min_length=1, max_length=64)
    name: str = Field(default="Developer", min_length=1, max_length=256)
    role: str = Field(default=Role.DEVELOPER, pattern="^(viewer|lead|admin|developer)$")


def user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        slack_user_id=user.slack_user_id,
        name=user.name,
        role=user.role,
        locale=user.locale,
    )


# ---------------------------------------------------------------- helpers


def slack_configured(secrets: Secrets) -> bool:
    return bool(secrets.slack_client_id and secrets.slack_client_secret and secrets.slack_team_id)


def _redirect_uri(config: AppConfig) -> str:
    return f"{config.ui.base_url.rstrip('/')}/api/v1/auth/slack/callback"


def _safe_next(value: str | None) -> str:
    """Only same-site paths: "/x" but not "//host" or "/\\host"."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")):
        return "/"
    return value


def _jwt_claims(token: str) -> dict[str, Any]:
    """The payload of a JWT, unverified.

    Safe here: the token came straight from Slack's token endpoint over TLS
    (OpenID Connect Core 3.1.3.7, rule 6).
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError) as exc:
        raise HTTPException(400, "Malformed id_token from Slack") from exc
    if not isinstance(claims, dict):
        raise HTTPException(400, "Malformed id_token from Slack")
    return claims


def sign_in(request: Request, session: Session, *, slack_user_id: str, name: str) -> User:
    """Create or update the user and start a fresh session for them."""
    user = session.scalars(select(User).where(User.slack_user_id == slack_user_id)).first()
    now = datetime.now(UTC)
    if user is None:
        user = User(slack_user_id=slack_user_id, name=name[:256], role=Role.VIEWER, locale="en")
        session.add(user)
    else:
        user.name = name[:256]
    user.last_login_at = now
    session.flush()
    request.session.clear()  # no fixation: new session content on every sign-in
    request.session["uid"] = user.id
    request.session["epoch"] = user.session_epoch
    return user


def _me(request: Request, session: Session, user: User) -> Me:
    config = effective_config(session, request.app.state.config)
    return Me(user=user_out(user), mode=config.mode)


# ---------------------------------------------------------------- routes


@router.get("/options")
def options(
    secrets: Annotated[Secrets, Depends(get_secrets)],
) -> AuthOptions:
    """Which sign-in buttons the login page should show. Public."""
    return AuthOptions(slack=slack_configured(secrets), dev_login=secrets.effortlens_dev_login)


@router.get("/slack/login")
def slack_login(
    request: Request,
    config: Annotated[AppConfig, Depends(get_config)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
    next: str | None = None,
) -> RedirectResponse:
    if not slack_configured(secrets):
        raise HTTPException(503, "Slack sign-in is not configured")
    state = pysecrets.token_urlsafe(24)
    nonce = pysecrets.token_urlsafe(24)
    request.session["oidc"] = {"state": state, "nonce": nonce, "next": _safe_next(next)}
    query = urlencode(
        {
            "response_type": "code",
            "scope": "openid profile",
            "client_id": secrets.slack_client_id,
            "state": state,
            "nonce": nonce,
            "redirect_uri": _redirect_uri(config),
            "team": secrets.slack_team_id,
        }
    )
    return RedirectResponse(f"{SLACK_AUTHORIZE_URL}?{query}", status_code=302)


@router.get("/slack/callback")
def slack_callback(
    request: Request,
    config: Annotated[AppConfig, Depends(get_config)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
    session: Annotated[Session, Depends(get_session)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    if not slack_configured(secrets):
        raise HTTPException(503, "Slack sign-in is not configured")
    pending = request.session.pop("oidc", None)
    if error:
        raise HTTPException(400, "Slack sign-in was cancelled")
    if (
        not isinstance(pending, dict)
        or not code
        or not state
        or not pysecrets.compare_digest(str(pending.get("state", "")), state)
    ):
        raise HTTPException(400, "Sign-in expired or was tampered with; try again")

    try:
        with httpx.Client(timeout=10.0) as client:
            token = client.post(
                SLACK_TOKEN_URL,
                data={
                    "client_id": secrets.slack_client_id,
                    "client_secret": secrets.slack_client_secret,
                    "code": code,
                    "redirect_uri": _redirect_uri(config),
                },
            ).json()
            if not token.get("ok") or not token.get("access_token"):
                raise HTTPException(400, "Slack refused the sign-in code")
            claims = _jwt_claims(str(token.get("id_token", "")))
            if claims.get("nonce") != pending.get("nonce") or claims.get("aud") != (
                secrets.slack_client_id
            ):
                raise HTTPException(400, "Slack sign-in token does not match this request")
            info = client.post(
                SLACK_USERINFO_URL,
                headers={"Authorization": f"Bearer {token['access_token']}"},
            ).json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Could not reach Slack") from exc

    if not info.get("ok"):
        raise HTTPException(400, "Slack did not return the user")
    if info.get(SLACK_TEAM_CLAIM) != secrets.slack_team_id:
        raise HTTPException(403, "This Slack workspace may not sign in")
    slack_user_id = info.get(SLACK_USER_CLAIM) or info.get("sub")
    if not isinstance(slack_user_id, str) or not slack_user_id:
        raise HTTPException(400, "Slack did not return a user id")
    sign_in(request, session, slack_user_id=slack_user_id, name=str(info.get("name") or ""))
    return RedirectResponse(str(pending.get("next") or "/"), status_code=302)


@router.post("/dev-login")
def dev_login(
    request: Request,
    body: DevLogin,
    secrets: Annotated[Secrets, Depends(get_secrets)],
    session: Annotated[Session, Depends(get_session)],
) -> Me:
    """Sign in without Slack. Only with EFFORTLENS_DEV_LOGIN=1."""
    if not secrets.effortlens_dev_login:
        raise HTTPException(404, "Not found")
    user = sign_in(request, session, slack_user_id=body.slack_user_id, name=body.name)
    if user.role != body.role:
        session.add(
            AuditLog(
                actor=f"dev-login:{user.slack_user_id}",
                action="users.role",
                target=user.slack_user_id,
                before={"role": user.role},
                after={"role": body.role},
            )
        )
        user.role = body.role
    return _me(request, session, user)


@router.post("/logout", status_code=204)
def logout(request: Request, session: Annotated[Session, Depends(get_session)]) -> None:
    """End this session and revoke every other one of the same user.

    Sessions are signed cookies, so the only way to invalidate a copied cookie is
    to bump the user's session_epoch: this signs the user out on all devices.
    """
    uid = request.session.get("uid")
    user = session.get(User, uid) if isinstance(uid, int) else None
    if user is not None:
        user.session_epoch += 1
    request.session.clear()


@router.get("/me")
def me(
    user: CurrentUser, request: Request, session: Annotated[Session, Depends(get_session)]
) -> Me:
    return _me(request, session, user)


@router.patch("/me")
def update_me(body: MeUpdate, user: CurrentUser) -> UserOut:
    user.locale = body.locale
    return user_out(user)
