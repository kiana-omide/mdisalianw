"""Bans and temporary restrictions. Everything is checked against the DATABASE clock, never process memory."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import repositories as repo
from app.database.models import AdminNote, UserRestriction
from app.utils.formatters import aware


@dataclass
class Access:
    state: str            # ok | banned | restricted
    until: datetime | None = None
    reason: str | None = None

    @property
    def allowed(self) -> bool:
        return self.state == "ok"


async def check_access(session: AsyncSession, telegram_id: int) -> Access:
    c = await repo.get_customer(session, telegram_id)
    if c is None:
        return Access("ok")
    now = repo.utcnow()
    if c.is_banned:
        return Access("banned", None, c.ban_reason)
    until = aware(c.restricted_until)
    if until is not None:
        if until > now:
            return Access("restricted", until, c.ban_reason)
        c.restricted_until = None            # expired: lift automatically and keep the history row
        rows = (await session.execute(select(UserRestriction).where(UserRestriction.telegram_id == telegram_id,
                                                                    UserRestriction.kind == "restrict", UserRestriction.lifted_at.is_(None)))).scalars()
        for r in rows:
            r.lifted_at = now
        await session.flush()
    return Access("ok")


async def ban(session: AsyncSession, telegram_id: int, admin_id: int, reason: str | None) -> None:
    c = await repo.get_customer(session, telegram_id)
    reason = (reason or None) and reason[:200]            # customers.ban_reason is VARCHAR(200)
    c.is_banned, c.ban_reason = True, reason
    session.add(UserRestriction(telegram_id=telegram_id, kind="ban", reason=reason, created_by=admin_id))
    await repo.audit(session, admin_id, "ban", f"{telegram_id} {reason or ''}")


async def restrict_until(session: AsyncSession, telegram_id: int, admin_id: int, until: datetime, reason: str | None) -> None:
    c = await repo.get_customer(session, telegram_id)
    reason = (reason or None) and reason[:200]
    c.restricted_until, c.ban_reason = until, reason
    session.add(UserRestriction(telegram_id=telegram_id, kind="restrict", reason=reason, until=until, created_by=admin_id))
    await repo.audit(session, admin_id, "restrict", f"{telegram_id} until {until.isoformat()} {reason or ''}")


async def lift(session: AsyncSession, telegram_id: int, admin_id: int) -> None:
    c = await repo.get_customer(session, telegram_id)
    c.is_banned, c.restricted_until, c.ban_reason = False, None, None
    now = repo.utcnow()
    rows = (await session.execute(select(UserRestriction).where(UserRestriction.telegram_id == telegram_id, UserRestriction.lifted_at.is_(None)))).scalars()
    for r in rows:
        r.lifted_at, r.lifted_by = now, admin_id
    await repo.audit(session, admin_id, "lift_restriction", str(telegram_id))


async def add_note(session: AsyncSession, telegram_id: int, admin_id: int, text: str) -> None:
    session.add(AdminNote(telegram_id=telegram_id, admin_id=admin_id, text=text[:1000]))
    await repo.audit(session, admin_id, "admin_note", str(telegram_id))
