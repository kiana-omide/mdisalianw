"""multi-panel, catalog/custom volume, invoices, Stars records, internal credit, tickets, notifications, tutorials

Revision ID: 0004
Revises: 0003
Additive only: no column or table is dropped; existing rows keep their data.
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None
BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
NOW = sa.func.now()


def _ts(name, **kw):
    return sa.Column(name, sa.DateTime(timezone=True), **kw)


def upgrade() -> None:
    # --- existing tables: new nullable / defaulted columns
    op.add_column("customers", sa.Column("language", sa.String(2), nullable=False, server_default="fa"))
    op.add_column("customers", sa.Column("viva_credit", sa.BigInteger, nullable=False, server_default="0"))
    for name, col in [
        ("category", sa.String(48)), ("badge", sa.String(16)), ("devices", sa.Integer), ("image_url", sa.String(300)),
        ("max_per_user", sa.Integer), ("custom_tiers", sa.JSON),
    ]:
        op.add_column("plans", sa.Column(name, col))
    op.add_column("plans", sa.Column("renewable", sa.Boolean, nullable=False, server_default=sa.true()))
    op.add_column("plans", sa.Column("custom_enabled", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("plans", sa.Column("custom_min_gb", sa.Integer, nullable=False, server_default="1"))
    op.add_column("plans", sa.Column("custom_max_gb", sa.Integer, nullable=False, server_default="100"))
    op.add_column("plans", sa.Column("custom_step_gb", sa.Integer, nullable=False, server_default="1"))
    op.add_column("plans", sa.Column("custom_price_per_gb", sa.Integer, nullable=False, server_default="0"))
    op.add_column("plans", sa.Column("custom_days", sa.Integer, nullable=False, server_default="30"))
    op.add_column("plans", sa.Column("failover_allowed", sa.Boolean, nullable=False, server_default=sa.false()))
    op.execute("UPDATE plans SET custom_tiers = '[]' WHERE custom_tiers IS NULL")
    op.add_column("subscriptions", sa.Column("panel_id", sa.BigInteger))
    op.add_column("subscriptions", sa.Column("used_bytes", sa.BigInteger))
    op.add_column("subscriptions", _ts("synced_at"))
    op.add_column("subscriptions", sa.Column("sync_error", sa.String(200)))
    op.create_index("ix_subscriptions_panel_id", "subscriptions", ["panel_id"])
    op.add_column("orders", sa.Column("panel_id", sa.BigInteger))
    op.add_column("orders", sa.Column("service_name", sa.String(64)))
    op.create_index("ix_orders_panel_id", "orders", ["panel_id"])

    # --- panels
    op.create_table(
        "panels",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(48), nullable=False, unique=True), sa.Column("name", sa.String(80), nullable=False),
        sa.Column("dashboard_url", sa.String(300)), sa.Column("api_base_url", sa.String(300), nullable=False),
        sa.Column("api_version", sa.String(32)), sa.Column("adapter", sa.String(24), nullable=False, server_default="pasarguard"),
        sa.Column("secret_env", sa.String(64)), sa.Column("secret_enc", sa.Text),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("sales_enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("priority", sa.Integer, nullable=False, server_default="100"), sa.Column("capacity_limit", sa.Integer),
        sa.Column("timeout_seconds", sa.Integer, nullable=False, server_default="20"),
        sa.Column("max_retries", sa.Integer, nullable=False, server_default="3"),
        sa.Column("health", sa.String(10), nullable=False, server_default="unknown"), _ts("last_checked_at"),
        sa.Column("last_error", sa.String(300)), sa.Column("description", sa.String(300)), sa.Column("tags", sa.JSON, nullable=False),
        sa.Column("expose_name", sa.Boolean, nullable=False, server_default=sa.false()), _ts("created_at", server_default=NOW),
    )
    op.create_table(
        "panel_capabilities",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("panel_id", sa.BigInteger, sa.ForeignKey("panels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("capability", sa.String(32), nullable=False), sa.Column("status", sa.String(12), nullable=False, server_default="unverified"),
        sa.Column("evidence", sa.String(300)), _ts("verified_at"),
        sa.UniqueConstraint("panel_id", "capability", name="uq_panel_capability"),
    )
    op.create_table(
        "panel_events",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("panel_id", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False), sa.Column("operation", sa.String(32)), sa.Column("message", sa.String(300)),
        sa.Column("correlation_id", sa.String(32)), _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_panel_events_panel", "panel_events", ["panel_id"])
    op.create_table(
        "product_panel_assignments",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("plan_id", sa.BigInteger, sa.ForeignKey("plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("panel_id", sa.BigInteger, sa.ForeignKey("panels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_ids", sa.JSON, nullable=False), sa.Column("is_default", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("quota_limit", sa.Integer), sa.UniqueConstraint("plan_id", "panel_id", name="uq_product_panel"),
    )
    op.create_index("ix_product_panel_plan", "product_panel_assignments", ["plan_id"])

    # --- billing
    op.create_table(
        "invoices",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("number", sa.String(24), nullable=False, unique=True),
        sa.Column("order_id", sa.BigInteger, sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("telegram_id", sa.BigInteger, nullable=False), sa.Column("description", sa.String(200), nullable=False),
        sa.Column("traffic_gb", sa.Float, nullable=False, server_default="0"), sa.Column("duration_days", sa.Integer, nullable=False, server_default="0"),
        sa.Column("service_name", sa.String(64)), sa.Column("panel_id", sa.BigInteger), sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False), sa.Column("discount", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("method", sa.String(16), nullable=False), sa.Column("transaction_ref", sa.String(128)),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"), _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_invoices_tg", "invoices", ["telegram_id"])
    op.create_table(
        "star_payments",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("telegram_payment_charge_id", sa.String(128), nullable=False, unique=True), sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("order_id", sa.BigInteger), sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="paid"), _ts("refunded_at"), sa.Column("refunded_by", sa.BigInteger),
        _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_star_payments_tg", "star_payments", ["telegram_id"])
    op.create_table(
        "credit_transactions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False), sa.Column("balance_before", sa.BigInteger, nullable=False),
        sa.Column("balance_after", sa.BigInteger, nullable=False), sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(300)), sa.Column("admin_id", sa.BigInteger),
        sa.Column("idempotency_key", sa.String(96), nullable=False, unique=True), _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_credit_tx_tg", "credit_transactions", ["telegram_id"])

    # --- support
    op.create_table(
        "support_tickets",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("subject", sa.String(120), nullable=False), sa.Column("status", sa.String(16), nullable=False, server_default="waiting_support"),
        sa.Column("priority", sa.String(8), nullable=False, server_default="normal"), sa.Column("assigned_to", sa.BigInteger),
        _ts("created_at", server_default=NOW), _ts("updated_at", server_default=NOW), _ts("closed_at"),
        sa.Column("user_unread", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_tickets_tg", "support_tickets", ["telegram_id"])
    op.create_table(
        "support_messages",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("ticket_id", sa.BigInteger, sa.ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sender", sa.String(8), nullable=False), sa.Column("sender_id", sa.BigInteger, nullable=False),
        sa.Column("text", sa.String(3000)), sa.Column("file_id", sa.String(256)), sa.Column("file_kind", sa.String(10)),
        _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_support_messages_ticket", "support_messages", ["ticket_id"])
    op.create_table(
        "support_ticket_events",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("ticket_id", sa.BigInteger, sa.ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.BigInteger, nullable=False), sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("detail", sa.String(200)), _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_ticket_events_ticket", "support_ticket_events", ["ticket_id"])

    # --- notifications & tutorials
    op.create_table(
        "notifications",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False), sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("dedupe_key", sa.String(96), unique=True), _ts("read_at"), _ts("created_at", server_default=NOW),
    )
    op.create_index("ix_notifications_tg", "notifications", ["telegram_id"])
    op.create_table(
        "tutorials",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("platform", sa.String(12), nullable=False),
        sa.Column("lang", sa.String(2), nullable=False), sa.Column("title", sa.String(120), nullable=False), sa.Column("body", sa.Text, nullable=False),
        sa.Column("media_url", sa.String(300)), sa.Column("source_url", sa.String(300)),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"), _ts("reviewed_at"),
        sa.UniqueConstraint("platform", "lang", name="uq_tutorial_platform_lang"),
    )


def downgrade() -> None:
    for t in ("tutorials", "notifications", "support_ticket_events", "support_messages", "support_tickets", "credit_transactions",
              "star_payments", "invoices", "product_panel_assignments", "panel_events", "panel_capabilities", "panels"):
        op.drop_table(t)
    with op.batch_alter_table("orders") as b:
        b.drop_column("service_name"); b.drop_column("panel_id")
    with op.batch_alter_table("subscriptions") as b:
        for c in ("sync_error", "synced_at", "used_bytes", "panel_id"):
            b.drop_column(c)
    with op.batch_alter_table("plans") as b:
        for c in ("failover_allowed", "custom_days", "custom_price_per_gb", "custom_step_gb", "custom_max_gb", "custom_min_gb", "custom_enabled",
                  "renewable", "custom_tiers", "max_per_user", "image_url", "devices", "badge", "category"):
            b.drop_column(c)
    with op.batch_alter_table("customers") as b:
        b.drop_column("viva_credit"); b.drop_column("language")
