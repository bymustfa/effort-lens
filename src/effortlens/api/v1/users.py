"""Web UI users and their roles."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_session
from effortlens.db.models import AuditLog, Role, User

router = APIRouter(prefix="/users", tags=["users"])

AdminUser = Annotated[User, Depends(require_role(Role.ADMIN))]


class UserRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slack_user_id: str
    name: str
    role: str
    locale: str
    created_at: datetime
    last_login_at: datetime | None


class RoleChange(BaseModel):
    role: str = Field(pattern="^(viewer|lead|admin|developer)$")


@router.get("")
def list_users(user: AdminUser, session: Annotated[Session, Depends(get_session)]) -> list[UserRow]:
    rows = session.scalars(select(User).order_by(User.name, User.id))
    return [UserRow.model_validate(r) for r in rows]


@router.patch("/{user_id}")
def change_role(
    user_id: int,
    body: RoleChange,
    user: AdminUser,
    session: Annotated[Session, Depends(get_session)],
) -> UserRow:
    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(404, "Unknown user")
    if target.id == user.id:
        raise HTTPException(403, "You cannot change your own role")
    mine = Role.rank(user.role)
    if Role.rank(body.role) > mine:
        raise HTTPException(403, "You cannot grant a role higher than your own")
    if Role.rank(target.role) > mine:
        raise HTTPException(403, "You cannot change a user with a higher role than yours")
    if target.role != body.role:
        session.add(
            AuditLog(
                actor=user.slack_user_id[:128],
                action="users.role",
                target=target.slack_user_id,
                before={"role": target.role},
                after={"role": body.role},
            )
        )
        target.role = body.role
    return UserRow.model_validate(target)
