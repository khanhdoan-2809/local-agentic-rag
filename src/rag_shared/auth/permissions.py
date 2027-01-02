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
    USERS_MANAGE = "users:manage"
    AUDIT_READ = "audit:read"
    USAGE_READ = "usage:read"


_USER_PERMISSIONS = frozenset(
    {Permission.CHAT_USE, Permission.CONVERSATIONS_OWN, Permission.JOBS_OWN}
)

_ADMIN_PERMISSIONS = frozenset(
    {Permission.CORPUS_MANAGE, Permission.USERS_MANAGE, Permission.AUDIT_READ, Permission.USAGE_READ}
)

ROLE_PERMISSIONS = {
    Role.USER: _USER_PERMISSIONS,
    Role.ADMIN: _USER_PERMISSIONS | _ADMIN_PERMISSIONS,
}


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is making this request."""

    user_id: uuid.UUID
    session_id: uuid.UUID
    role: Role

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]
