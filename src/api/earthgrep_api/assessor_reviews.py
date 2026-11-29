"""Assessor reviews (migration 0016_assessor_reviews.sql): per account and parcel, a status and a note. Keyed by the
MassGIS parcel id, not by release, so they survive a new release. Clearing a review (status null) deletes it."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

ReviewStatus = Literal["confirmed", "dismissed", "follow_up"]
NOTE_MAX = 2000


@dataclass(frozen=True)
class Review:
    parcel_id: str
    status: ReviewStatus
    note: str
    by: str  # the account's name (or email)
    at: datetime  # last change


class ReviewStore(Protocol):
    async def for_user(self, user_id: str) -> dict[str, Review]:
        """Every review of the account, by parcel id."""
        ...

    async def get(self, user_id: str, parcel_id: str) -> Review | None: ...

    async def put(self, user_id: str, by: str, parcel_id: str, status: ReviewStatus | None, note: str) -> Review | None:
        """Set (or, with status None, clear) the account's review of a parcel."""
        ...


def _row(r: Any) -> Review:
    return Review(parcel_id=r["parcel_id"], status=r["status"], note=r["note"], by=r["by"], at=r["updated_at"])


_SELECT = (
    "SELECT r.parcel_id, r.status, r.note, r.updated_at, coalesce(nullif(u.name, ''), u.email, '') AS by "
    "FROM assessor_reviews r LEFT JOIN users u ON u.id = r.user_id"
)


class PgReviews:
    """ReviewStore on the accounts' asyncpg pool."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def for_user(self, user_id: str) -> dict[str, Review]:
        rows = await self.pool.fetch(f"{_SELECT} WHERE r.user_id = $1", user_id)
        return {r["parcel_id"]: _row(r) for r in rows}

    async def get(self, user_id: str, parcel_id: str) -> Review | None:
        r = await self.pool.fetchrow(f"{_SELECT} WHERE r.user_id = $1 AND r.parcel_id = $2", user_id, parcel_id)
        return _row(r) if r else None

    async def put(self, user_id: str, by: str, parcel_id: str, status: ReviewStatus | None, note: str) -> Review | None:
        if status is None:
            await self.pool.execute(
                "DELETE FROM assessor_reviews WHERE user_id = $1 AND parcel_id = $2", user_id, parcel_id
            )
            return None
        await self.pool.execute(
            "INSERT INTO assessor_reviews (user_id, parcel_id, status, note) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (user_id, parcel_id) DO UPDATE SET status = EXCLUDED.status, note = EXCLUDED.note, "
            "updated_at = now()",
            user_id,
            parcel_id,
            status,
            note,
        )
        return await self.get(user_id, parcel_id)


class MemoryReviews:
    """ReviewStore in a dict: tests and laptop runs without Postgres (reviews are lost on restart)."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Review] = {}

    async def for_user(self, user_id: str) -> dict[str, Review]:
        return {pid: r for (uid, pid), r in self.rows.items() if uid == user_id}

    async def get(self, user_id: str, parcel_id: str) -> Review | None:
        return self.rows.get((user_id, parcel_id))

    async def put(self, user_id: str, by: str, parcel_id: str, status: ReviewStatus | None, note: str) -> Review | None:
        if status is None:
            self.rows.pop((user_id, parcel_id), None)
            return None
        r = Review(parcel_id=parcel_id, status=status, note=note, by=by, at=datetime.now(UTC))
        self.rows[(user_id, parcel_id)] = r
        return r
