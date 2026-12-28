from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    USER = "user"
    ADMIN = "admin"


class Permission(StrEnum):
    CHAT_USE = "chat:use"
    CONVERSATIONS_OWN = "conversations:own"
    JOBS_OWN = "jobs:own"
    CORPUS_MANAGE = "corpus:manage"


_USER_PERMISSIONS = frozenset(
    {Permission.CHAT_USE, Permission.CONVERSATIONS_OWN, Permission.JOBS_OWN}
)

ROLE_PERMISSIONS = {
    Role.USER: _USER_PERMISSIONS,
    Role.ADMIN: _USER_PERMISSIONS | {Permission.CORPUS_MANAGE},
}


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is making this request."""

    user_id: uuid.UUID
    session_id: uuid.UUID
    role: Role

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]
