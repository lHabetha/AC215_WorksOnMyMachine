import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from earthgrep_api import accounts as acc


class MemoryAccounts:
    """AccountStore in a dict, same behaviour as PgAccounts (test_accounts_pg.py runs the same checks on Postgres)."""

    def __init__(self) -> None:
        self.users: dict[str, acc.User] = {}
        self.invites: dict[str, acc.Invite] = {}

    async def count_users(self) -> int:
        return len(self.users)

    async def by_id(self, user_id: str) -> acc.User | None:
        return self.users.get(user_id)

    async def by_email(self, email: str) -> acc.User | None:
        return next((u for u in self.users.values() if u.email == acc.normalize_email(email)), None)

    async def list_users(self) -> list[acc.User]:
        return sorted(self.users.values(), key=lambda u: u.created_at)

    async def create_user(
        self, *, email, name, password_hash, role, only_if_empty=False, verified=True
    ) -> acc.User | None:
        if only_if_empty and self.users:
            return None
        if await self.by_email(email):
            raise acc.EmailTaken(email)
        u = acc.User(
            id=uuid.uuid4().hex,
            email=acc.normalize_email(email),
            name=name,
            role=role,
            status="active",
            session_version=1,
            created_at=datetime.now(UTC),
            email_verified_at=datetime.now(UTC) if verified else None,
            password_hash=password_hash,
        )
        self.users[u.id] = u
        return u

    async def update_user(
        self, user_id, *, role=None, status=None, password_hash=None, email_verified=None
    ) -> acc.User | None:
        u = self.users.get(user_id)
        if u is None:
            return None
        bump = 1 if status is not None or password_hash is not None else 0
        u = replace(
            u,
            role=role or u.role,
            status=status or u.status,
            password_hash=password_hash or u.password_hash,
            session_version=u.session_version + bump,
            email_verified_at=(
                u.email_verified_at
                if email_verified is None
                else (u.email_verified_at or datetime.now(UTC))
                if email_verified
                else None
            ),
        )
        self.users[user_id] = u
        return u

    async def touch_login(self, user_id: str) -> None:
        self.users[user_id] = replace(self.users[user_id], last_login_at=datetime.now(UTC))

    async def create_invite(self, token_hash: str, invite: acc.Invite, created_by: str | None) -> None:
        self.invites[token_hash] = invite

    async def get_invite(self, token_hash: str) -> acc.Invite | None:
        return self.invites.get(token_hash)

    async def claim_invite(self, token_hash: str) -> bool:
        inv = self.invites.get(token_hash)
        if inv is None or not inv.usable():
            return False
        self.invites[token_hash] = replace(inv, used_at=datetime.now(UTC))
        return True


PASSWORD = "open sesame"


def seeded_accounts() -> MemoryAccounts:
    """One admin, ada@example.com, password PASSWORD."""
    a = MemoryAccounts()
    u = acc.User(
        id="u-ada",
        email="ada@example.com",
        name="Ada",
        role="admin",
        status="active",
        session_version=1,
        created_at=datetime.now(UTC),
        email_verified_at=datetime.now(UTC),
        password_hash=acc.hash_password(PASSWORD),
    )
    a.users[u.id] = u
    return a


@pytest.fixture
def accounts() -> MemoryAccounts:
    return seeded_accounts()
