from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Customer, Order, OrderStatus
from app.services import settings_service as cfg, wallet_service
from sqlalchemy import func, or_, select, update
from app.services import catalog_service, invoice_service
from app.services.panel_registry import NoPanelAvailable


class _NoPlan:          # stand-in when an order has no Plan row (trials / deleted plans)
    id = None
    price_stars = 0


class OrderError(Exception):
    """Message is customer-safe Persian text."""


class OrderService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], panels=None):
        self._sf = session_factory
        self._panels = panels

    async def sales_state(self, session: AsyncSession) -> tuple[bool, bool]:
        enabled = (await repo.get_setting(session, "sales_enabled", "0")) == "1"
        maintenance = (await repo.get_setting(session, "maintenance", "0")) == "1"
        return enabled, maintenance

    async def create_order(self, telegram_user_id: int, plan_id: int, *, bypass_sales_gate: bool = False) -> Order:
        async with self._sf() as session, session.begin():
            enabled, maintenance = await self.sales_state(session)
            if maintenance and not bypass_sales_gate:
                raise OrderError("🛠️ ربات در حال به‌روزرسانی است. لطفاً کمی بعد دوباره تلاش کنید.")
            if not enabled and not bypass_sales_gate:
                raise OrderError("⛔ فروش موقتاً متوقف است.")
            plan = await repo.get_plan(session, plan_id)
            if plan is None or not plan.is_active:
                raise OrderError("این پلن در حال حاضر موجود نیست.")
            if not plan.panel_group_ids:
                raise OrderError("این پلن هنوز کامل تنظیم نشده است.")
            if not plan.price_stars or plan.price_stars <= 0:
                raise OrderError("پرداخت با Stars برای این پلن فعال نیست.")
            eligible = None
            rate = (await cfg.get(session, "stars_to_toman_rate")).strip()
            if rate.isdigit() and int(rate) > 0:
                eligible = plan.price_stars * int(rate)   # Toman-equivalent snapshot, only from an explicit rate
            order = await repo.create_order(session, telegram_user_id, plan, eligible_amount_toman=eligible)
            await self._assign_panel(session, order, plan.id)
            await invoice_service.create_invoice(session, order, method="stars")
            return order

    async def _assign_panel(self, session, order, plan_id: int) -> None:
        """Pick the panel (per allocation policy) and freeze ITS group ids into the order snapshot."""
        try:
            choice = await self._panels.allocate(session, plan_id)
        except NoPanelAvailable:
            raise OrderError("در حال حاضر امکان ارائه‌ی این سرویس وجود ندارد. لطفاً کمی بعد دوباره تلاش کنید.")
        snap = dict(order.plan_snapshot)
        snap["panel_group_ids"] = choice.group_ids
        order.plan_snapshot, order.panel_id = snap, choice.panel.id

    async def pay_with_wallet(self, telegram_user_id: int, plan_id: int, *, bypass_sales_gate: bool = False, custom_gb: int | None = None,
                              service_name: str | None = None, coupon_code: str | None = None) -> Order:
        """Debit the wallet and create a PAID order atomically; delivery is triggered by the caller."""
        from app.utils.usernames import new_public_order_id
        async with self._sf() as session, session.begin():
            enabled, maintenance = await self.sales_state(session)
            if maintenance and not bypass_sales_gate:
                raise OrderError(await cfg.get(session, "maintenance_message"))
            if not enabled and not bypass_sales_gate:
                raise OrderError("⛔ فروش موقتاً متوقف است.")
            plan = await repo.get_plan(session, plan_id)
            if plan is None or not plan.is_active:
                raise OrderError("این پلن در حال حاضر موجود نیست.")
            if plan.max_per_user:
                owned = (await session.execute(select(func.count(Order.id)).where(Order.telegram_user_id == telegram_user_id, Order.plan_id == plan.id,
                                                                                   Order.status.in_([OrderStatus.PAID, OrderStatus.PROCESSING, OrderStatus.DELIVERED])))).scalar_one()
                if owned >= plan.max_per_user:
                    raise OrderError("سقف خرید این سرویس برای شما تکمیل شده است.")
            if service_name:
                try:
                    service_name = catalog_service.validate_service_name(service_name, max_len=await cfg.get_int(session, "service_name_max", 32))
                except catalog_service.CatalogError as exc:
                    raise OrderError(str(exc))
                if (await cfg.get(session, "service_name_unique")) == "1" and await catalog_service.name_is_taken(session, telegram_user_id, service_name):
                    raise OrderError("شما قبلاً سرویسی با این نام دارید؛ نام دیگری انتخاب کنید.")
            coupon = None
            try:
                base = await catalog_service.quote(session, plan, custom_gb=custom_gb)
                if coupon_code:
                    coupon = await catalog_service.get_discount(session, coupon_code, telegram_user_id, plan.id, base.total)
                q = await catalog_service.quote(session, plan, custom_gb=custom_gb, coupon=coupon)
            except catalog_service.CatalogError as exc:
                raise OrderError(str(exc))
            if q.total <= 0:
                raise OrderError("مبلغ سفارش نامعتبر است.")
            snap = repo.plan_snapshot(plan)
            snap.update({"traffic_gb": q.traffic_gb, "duration_days": q.days, "price_toman": q.total, "custom": custom_gb is not None,
                         "price_breakdown": q.breakdown, "original_total": base.total})
            # Debit FIRST (atomic, never below zero): a refused payment must not leave any order row behind.
            public_id = new_public_order_id()
            res = await wallet_service.apply(session, telegram_user_id, -int(q.total), "purchase", f"orderpay:{public_id}", reference=public_id)
            if res.status != "ok":
                raise OrderError("💰 موجودی کیف پول شما کافی نیست.")
            order = await repo.create_order(session, telegram_user_id, plan, payment_method="wallet", amount=q.total, currency="IRT",
                                            eligible_amount_toman=q.total, status=OrderStatus.PENDING, public_id=public_id, snapshot=snap)
            order.service_name, order.original_amount = service_name, base.total
            order.discount_code, order.discount_amount = (coupon.code if coupon else None), q.coupon_discount
            await self._assign_panel(session, order, plan.id)
            if coupon is not None:
                await catalog_service.redeem_discount(session, coupon, telegram_user_id, order.id, q.coupon_discount)
            order.status, order.paid_at = OrderStatus.PAID, repo.utcnow()
            await invoice_service.create_invoice(session, order, method="wallet")
            return order

    async def pay_renewal(self, telegram_user_id: int, sub_id: int, *, bypass_sales_gate: bool = False) -> Order:
        """Wallet-paid renewal. The order stores ABSOLUTE target values so panel retries are idempotent."""
        from datetime import timedelta
        from app.database.models import Plan, Subscription
        from app.services.user_service import traffic_bytes
        from app.utils.formatters import aware
        from app.utils.usernames import new_public_order_id
        async with self._sf() as session, session.begin():
            enabled, maintenance = await self.sales_state(session)
            if maintenance and not bypass_sales_gate:
                raise OrderError(await cfg.get(session, "maintenance_message"))
            if not enabled and not bypass_sales_gate:
                raise OrderError("⛔ فروش موقتاً متوقف است.")
            sub = await repo.get_user_subscription(session, sub_id, telegram_user_id)      # ownership enforced
            if sub is None:
                raise OrderError("سرویس پیدا نشد.")
            if sub.expires_at is None:
                raise OrderError("این سرویس نامحدود است و نیازی به تمدید ندارد.")
            base_order = await repo.get_order(session, sub.order_id)
            snap = dict(base_order.plan_snapshot)
            if base_order.payment_method == "trial":
                raise OrderError("سرویس تست قابل تمدید نیست؛ لطفاً یک سرویس جدید بخرید.")
            plan = await session.get(Plan, base_order.plan_id) if base_order.plan_id else None
            price = int((plan.price_toman if plan and plan.is_active and plan.price_toman else snap.get("price_toman")) or 0)
            if price <= 0:
                raise OrderError("برای این سرویس تمدید فعال نیست.")
            traffic_gb, days = float(snap.get("traffic_gb") or 0), int(snap.get("duration_days") or 0)
            now = repo.utcnow()
            base = max(aware(sub.expires_at), now)
            target_expire = (base + timedelta(days=days)) if days else None
            snap.update({"renewal": True, "sub_id": sub.id, "target_expire": target_expire.isoformat() if target_expire else None,
                         "target_limit": traffic_bytes(traffic_gb), "price_toman": price})
            public_id = new_public_order_id()
            res = await wallet_service.apply(session, telegram_user_id, -price, "renewal", f"orderpay:{public_id}", reference=public_id)
            if res.status != "ok":
                raise OrderError("💰 موجودی کیف پول شما کافی نیست.")
            order = await repo.create_order(session, telegram_user_id, plan or _NoPlan, payment_method="wallet", amount=price, currency="IRT",
                                            eligible_amount_toman=price, status=OrderStatus.PENDING, snapshot=snap, public_id=public_id)
            order.kind, order.renew_subscription_id, order.panel_id = "renewal", sub.id, sub.panel_id
            await invoice_service.create_invoice(session, order, method="wallet", description=f"تمدید {snap.get('name', '')}")
            order.plan_id = base_order.plan_id
            order.status, order.paid_at = OrderStatus.PAID, repo.utcnow()
            return order

    async def create_trial_order(self, telegram_user_id: int) -> Order:
        """One free trial per policy period: the grant row (partial unique index) and the order share one transaction."""
        from sqlalchemy.exc import IntegrityError
        from app.database.models import Subscription, TrialGrant
        async with self._sf() as session, session.begin():
            if (await cfg.get(session, "trial_enabled")) != "1":
                raise OrderError("سرویس تست در حال حاضر فعال نیست.")
            gids = [int(x) for x in (await cfg.get(session, "trial_group_ids")).split(",") if x.strip().isdigit()]
            if not gids:
                raise OrderError("سرویس تست هنوز تنظیم نشده است.")
            max_active = await cfg.get_int(session, "trial_max_active", 0)
            if max_active:
                now = repo.utcnow()
                active = (await session.execute(select(func.count(Subscription.id)).join(Order, Order.id == Subscription.order_id)
                                                .where(Order.payment_method == "trial", Subscription.status == "active",
                                                       or_(Subscription.expires_at.is_(None), Subscription.expires_at > now)))).scalar_one()
                if active >= max_active:
                    raise OrderError("ظرفیت سرویس تست فعلاً تکمیل است. بعداً دوباره تلاش کنید.")
            grant = TrialGrant(telegram_id=telegram_user_id)
            try:
                async with session.begin_nested():
                    session.add(grant)
                    await session.flush()
            except IntegrityError:
                raise OrderError("شما قبلاً سرویس تست خود را دریافت کرده‌اید.")
            snap = {"name": await cfg.get(session, "trial_name") or "VIVA TEST", "traffic_gb": float(await cfg.get(session, "trial_traffic_gb") or 1),
                    "duration_days": await cfg.get_int(session, "trial_days", 1), "price_stars": 0, "price_toman": 0, "panel_group_ids": gids}
            order = await repo.create_order(session, telegram_user_id, _NoPlan, payment_method="trial", amount=0, currency="IRT",
                                            snapshot=snap, status=OrderStatus.PAID)
            order.paid_at = repo.utcnow()
            grant.order_id = order.id
            tp = (await cfg.get(session, "trial_panel_id")).strip()
            order.panel_id = int(tp) if tp.isdigit() else (await self._panels.default()).panel_id
            await invoice_service.create_invoice(session, order, method="trial")
            return order

    async def cancel_stale_pending(self, older_than: timedelta = timedelta(hours=1)) -> int:
        async with self._sf() as session, session.begin():
            stale = await repo.stale_pending_orders(session, older_than)
            for o in stale:
                o.status = OrderStatus.CANCELLED
            return len(stale)
