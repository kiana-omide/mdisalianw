"""Persistent broadcasts: recipients live in the database, so a restart resumes instead of resending or losing the list."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import BroadcastJob, BroadcastRecipient, Customer, Order, OrderStatus, Subscription, TrialGrant

log = logging.getLogger(__name__)
AUDIENCES = {"all": "همه‌ی کاربران", "buyers": "خریداران", "non_buyers": "بدون خرید", "trial": "دریافت‌کنندگان تست",
             "active": "دارندگان سرویس فعال", "expired": "دارندگان سرویس منقضی"}


async def audience_ids(s: AsyncSession, audience: str) -> list[int]:
    q = select(Customer.telegram_id).where(Customer.is_banned.is_(False))
    now = repo.utcnow()
    if audience == "buyers":
        q = q.where(Customer.telegram_id.in_(select(Order.telegram_user_id).where(Order.status == OrderStatus.DELIVERED, Order.payment_method != "trial")))
    elif audience == "non_buyers":
        q = q.where(Customer.telegram_id.not_in(select(Order.telegram_user_id).where(Order.status == OrderStatus.DELIVERED, Order.payment_method != "trial")))
    elif audience == "trial":
        q = q.where(Customer.telegram_id.in_(select(TrialGrant.telegram_id)))
    elif audience == "active":
        q = q.where(Customer.telegram_id.in_(select(Subscription.telegram_user_id).where(Subscription.status == "active",
                                                                                         (Subscription.expires_at.is_(None)) | (Subscription.expires_at > now))))
    elif audience == "expired":
        q = q.where(Customer.telegram_id.in_(select(Subscription.telegram_user_id).where(Subscription.expires_at < now)))
    elif audience != "all":
        raise ValueError(audience)
    return list((await s.execute(q.order_by(Customer.id))).scalars())


class BroadcastService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], delay: float = 0.06):
        self._sf, self._delay = session_factory, delay
        self._tasks: dict[int, asyncio.Task] = {}

    async def create(self, admin_id: int, audience: str, src_chat_id: int, src_message_id: int, kind: str = "copy", direct_user: int | None = None) -> BroadcastJob:
        async with self._sf() as s, s.begin():
            ids = [direct_user] if audience == "direct" and direct_user else await audience_ids(s, audience)
            job = BroadcastJob(kind=("direct" if audience == "direct" else kind), source_chat_id=src_chat_id, source_message_id=src_message_id,
                               total=len(ids), created_by=admin_id)
            s.add(job)
            await s.flush()
            for uid in ids:
                s.add(BroadcastRecipient(job_id=job.id, telegram_id=uid))
            await repo.audit(s, admin_id, "broadcast_created", f"job {job.id} audience={audience} total={len(ids)}")
            return job

    def start(self, job_id: int, bot: Bot) -> None:
        if job_id not in self._tasks or self._tasks[job_id].done():
            self._tasks[job_id] = asyncio.create_task(self.run(job_id, bot), name=f"broadcast-{job_id}")

    async def stop(self, job_id: int, admin_id: int) -> None:
        async with self._sf() as s, s.begin():
            await s.execute(update(BroadcastJob).where(BroadcastJob.id == job_id, BroadcastJob.status.in_(["pending", "sending"])).values(status="stopped"))
            await repo.audit(s, admin_id, "broadcast_stopped", str(job_id))

    async def resume_unfinished(self, bot: Bot) -> int:
        async with self._sf() as s:
            ids = list((await s.execute(select(BroadcastJob.id).where(BroadcastJob.status.in_(["pending", "sending"])))).scalars())
        for jid in ids:
            self.start(jid, bot)
        return len(ids)

    async def run(self, job_id: int, bot: Bot) -> None:
        async with self._sf() as s, s.begin():
            job = await s.get(BroadcastJob, job_id)
            if job is None or job.status not in ("pending", "sending"):
                return
            job.status, job.started_at = "sending", job.started_at or repo.utcnow()
            kind, src_chat, src_msg = job.kind, job.source_chat_id, job.source_message_id
        while True:
            async with self._sf() as s:
                status = (await s.get(BroadcastJob, job_id)).status
                batch = list((await s.execute(select(BroadcastRecipient).where(BroadcastRecipient.job_id == job_id, BroadcastRecipient.status == "pending")
                                              .order_by(BroadcastRecipient.id).limit(25))).scalars())
            if status != "sending" or not batch:
                break
            for r in batch:
                result, err = await self._send_one(bot, kind, r.telegram_id, src_chat, src_msg)
                async with self._sf() as s, s.begin():
                    row = await s.get(BroadcastRecipient, r.id)
                    row.status, row.error, row.sent_at = result, err, repo.utcnow()
                    job = await s.get(BroadcastJob, job_id)
                    if result == "sent":
                        job.sent += 1
                    else:
                        job.failed += 1
                await asyncio.sleep(self._delay)
        async with self._sf() as s, s.begin():
            job = await s.get(BroadcastJob, job_id)
            pending = (await s.execute(select(func.count(BroadcastRecipient.id)).where(BroadcastRecipient.job_id == job_id, BroadcastRecipient.status == "pending"))).scalar_one()
            if job.status == "sending" and pending == 0:
                job.status, job.finished_at = "done", repo.utcnow()

    async def _send_one(self, bot: Bot, kind: str, uid: int, src_chat: int, src_msg: int) -> tuple[str, str | None]:
        for _ in range(3):
            try:
                if kind == "forward":
                    await bot.forward_message(uid, src_chat, src_msg)
                else:
                    await bot.copy_message(uid, src_chat, src_msg)          # works for text, photo, video, documents...
                return "sent", None
            except TelegramRetryAfter as exc:
                await asyncio.sleep(min(exc.retry_after + 1, 60))
            except TelegramForbiddenError:
                return "failed", "blocked"
            except TelegramAPIError as exc:
                return "failed", type(exc).__name__[:90]
        return "failed", "retry_after_exhausted"

    async def retry_failed(self, job_id: int, bot: Bot) -> int:
        async with self._sf() as s, s.begin():
            res = await s.execute(update(BroadcastRecipient).where(BroadcastRecipient.job_id == job_id, BroadcastRecipient.status == "failed",
                                                                   BroadcastRecipient.error != "blocked").values(status="pending", error=None))
            n = res.rowcount
            if n:
                job = await s.get(BroadcastJob, job_id)
                job.failed = max(job.failed - n, 0)
                job.status, job.finished_at = "sending", None
        if n:
            self.start(job_id, bot)
        return n
