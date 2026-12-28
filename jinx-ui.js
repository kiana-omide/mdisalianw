from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Invoice, Order
from app.utils.usernames import new_public_order_id


async def create_invoice(session: AsyncSession, order: Order, *, method: str, description: str | None = None) -> Invoice:
    snap = order.plan_snapshot or {}
    inv = Invoice(
        number=f"INV-{datetime.utcnow():%Y%m%d}-{new_public_order_id()[:6].upper()}", order_id=order.id, telegram_id=order.telegram_user_id,
        description=(description or f"{snap.get('name', 'VIVA')}")[:200], traffic_gb=float(snap.get("traffic_gb") or 0),
        duration_days=int(snap.get("duration_days") or 0), service_name=order.service_name, panel_id=order.panel_id,
        amount=int(order.amount), currency=order.currency, discount=int(order.discount_amount or 0), method=method,
        transaction_ref=order.telegram_payment_charge_id or order.public_order_id, status=order.status,
    )
    session.add(inv)
    await session.flush()
    return inv


async def sync_status(session: AsyncSession, order: Order) -> None:
    inv = (await session.execute(select(Invoice).where(Invoice.order_id == order.id))).scalar_one_or_none()
    if inv is not None:
        inv.status = order.status
        if order.telegram_payment_charge_id:
            inv.transaction_ref = order.telegram_payment_charge_id
