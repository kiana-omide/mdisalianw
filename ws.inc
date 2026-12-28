"""Support tickets shared by the bot and the admin panel."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Ticket, TicketEvent, TicketMessage

STATUS_LABELS = {"waiting_support": "⏳ در انتظار پاسخ پشتیبانی", "in_review": "🔎 در حال بررسی", "answered": "✅ پاسخ داده‌شده",
                 "waiting_user": "💬 در انتظار پاسخ کاربر", "closed": "🔒 بسته‌شده"}
PRIORITIES = ("low", "normal", "high")
MAX_TEXT = 3000


class TicketError(Exception):
    """Message is customer-safe."""


class TicketService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], hourly_limit: int = 5):
        self._sf, self._limit = session_factory, hourly_limit

    @staticmethod
    def _clean(text: str | None) -> str:
        t = (text or "").strip()
        if not t:
            raise TicketError("متن پیام نمی‌تواند خالی باشد.")
        if len(t) > MAX_TEXT:
            raise TicketError(f"متن پیام نباید بیشتر از {MAX_TEXT} نویسه باشد.")
        return t

    async def create(self, telegram_id: int, subject: str, text: str, file_id: str | None = None, file_kind: str | None = None) -> Ticket:
        subject, text = self._clean(subject)[:120], self._clean(text)
        async with self._sf() as s, s.begin():
            recent = (await s.execute(select(func.count(Ticket.id)).where(Ticket.telegram_id == telegram_id,
                                                                          Ticket.created_at > repo.utcnow() - timedelta(hours=1)))).scalar_one()
            if recent >= self._limit:
                raise TicketError("تعداد تیکت‌های شما در یک ساعت گذشته زیاد بوده است؛ کمی بعد دوباره تلاش کنید.")
            t = Ticket(telegram_id=telegram_id, subject=subject, status="waiting_support")
            s.add(t)
            await s.flush()
            s.add(TicketMessage(ticket_id=t.id, sender="user", sender_id=telegram_id, text=text, file_id=file_id, file_kind=file_kind))
            s.add(TicketEvent(ticket_id=t.id, actor_id=telegram_id, kind="created"))
            await s.flush()
            await s.refresh(t)
            return t

    async def get_for_user(self, s: AsyncSession, telegram_id: int, ticket_id: int) -> Ticket | None:
        """Ownership is part of the query: a user can never read another user's ticket."""
        return (await s.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.telegram_id == telegram_id))).scalar_one_or_none()

    async def list_for_user(self, telegram_id: int, limit: int = 10, offset: int = 0) -> list[Ticket]:
        async with self._sf() as s:
            return list((await s.execute(select(Ticket).where(Ticket.telegram_id == telegram_id).order_by(Ticket.updated_at.desc()).limit(limit).offset(offset))).scalars())

    async def messages(self, ticket_id: int, *, include_notes: bool) -> list[TicketMessage]:
        async with self._sf() as s:
            q = select(TicketMessage).where(TicketMessage.ticket_id == ticket_id).order_by(TicketMessage.id)
            if not include_notes:
                q = q.where(TicketMessage.sender != "note")              # internal notes are never shown to customers
            return list((await s.execute(q)).scalars())

    async def reply_user(self, telegram_id: int, ticket_id: int, text: str, file_id: str | None = None, file_kind: str | None = None) -> Ticket:
        text = self._clean(text)
        async with self._sf() as s, s.begin():
            t = await self.get_for_user(s, telegram_id, ticket_id)
            if t is None:
                raise TicketError("تیکت پیدا نشد.")
            if t.status == "closed":
                raise TicketError("این تیکت بسته شده است؛ برای ادامه تیکت جدید بسازید.")
            s.add(TicketMessage(ticket_id=t.id, sender="user", sender_id=telegram_id, text=text, file_id=file_id, file_kind=file_kind))
            t.status = "waiting_support"
            await s.flush()
            await s.refresh(t)
            return t

    async def reply_admin(self, admin_id: int, ticket_id: int, text: str) -> Ticket:
        text = self._clean(text)
        async with self._sf() as s, s.begin():
            t = await s.get(Ticket, ticket_id)
            if t is None:
                raise TicketError("تیکت پیدا نشد.")
            s.add(TicketMessage(ticket_id=t.id, sender="admin", sender_id=admin_id, text=text))
            t.status, t.user_unread = "answered", True
            s.add(TicketEvent(ticket_id=t.id, actor_id=admin_id, kind="reply"))
            await s.flush()
            await s.refresh(t)
            return t

    async def add_note(self, admin_id: int, ticket_id: int, text: str) -> None:
        text = self._clean(text)
        async with self._sf() as s, s.begin():
            s.add(TicketMessage(ticket_id=ticket_id, sender="note", sender_id=admin_id, text=text))
            s.add(TicketEvent(ticket_id=ticket_id, actor_id=admin_id, kind="note"))

    async def set_status(self, actor_id: int, ticket_id: int, status: str, *, by_user: bool = False) -> Ticket:
        if status not in STATUS_LABELS:
            raise TicketError("وضعیت نامعتبر است.")
        async with self._sf() as s, s.begin():
            t = await (self.get_for_user(s, actor_id, ticket_id) if by_user else s.get(Ticket, ticket_id))
            if t is None:
                raise TicketError("تیکت پیدا نشد.")
            t.status = status
            t.closed_at = repo.utcnow() if status == "closed" else None
            s.add(TicketEvent(ticket_id=t.id, actor_id=actor_id, kind=f"status:{status}"))
            await s.flush()
            await s.refresh(t)
            return t

    async def assign(self, admin_id: int, ticket_id: int, to_admin: int | None) -> None:
        async with self._sf() as s, s.begin():
            t = await s.get(Ticket, ticket_id)
            t.assigned_to = to_admin
            s.add(TicketEvent(ticket_id=ticket_id, actor_id=admin_id, kind="assign", detail=str(to_admin)))

    async def set_priority(self, admin_id: int, ticket_id: int, priority: str) -> None:
        if priority not in PRIORITIES:
            raise TicketError("اولویت نامعتبر است.")
        async with self._sf() as s, s.begin():
            (await s.get(Ticket, ticket_id)).priority = priority
            s.add(TicketEvent(ticket_id=ticket_id, actor_id=admin_id, kind="priority", detail=priority))

    async def admin_list(self, *, status: str | None = None, limit: int = 8, offset: int = 0) -> list[Ticket]:
        async with self._sf() as s:
            q = select(Ticket).order_by(Ticket.updated_at.desc()).limit(limit).offset(offset)
            if status:
                q = q.where(Ticket.status == status)
            return list((await s.execute(q)).scalars())

    async def mark_read(self, telegram_id: int, ticket_id: int) -> None:
        async with self._sf() as s, s.begin():
            t = await self.get_for_user(s, telegram_id, ticket_id)
            if t is not None:
                t.user_unread = False

    async def counts(self) -> dict[str, int]:
        async with self._sf() as s:
            rows = (await s.execute(select(Ticket.status, func.count(Ticket.id)).group_by(Ticket.status))).all()
        return {k: v for k, v in rows}
