"""wallet ledger detail, deposit review fields, trial history, renewals, last activity

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None
BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.add_column("customers", sa.Column("last_name", sa.String(128)))
    op.add_column("customers", sa.Column("last_activity", sa.DateTime(timezone=True)))
    op.add_column("customers", sa.Column("restricted_until", sa.DateTime(timezone=True)))
    op.add_column("plans", sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"))
    op.add_column("subscriptions", sa.Column("display_name", sa.String(64)))
    op.add_column("orders", sa.Column("discount_code", sa.String(32)))
    op.add_column("orders", sa.Column("discount_amount", sa.BigInteger, nullable=False, server_default="0"))
    op.add_column("orders", sa.Column("original_amount", sa.BigInteger))
    op.add_column("orders", sa.Column("kind", sa.String(16), nullable=False, server_default="purchase"))
    op.add_column("orders", sa.Column("renew_subscription_id", sa.BigInteger))
    op.add_column("wallet_transactions", sa.Column("balance_before", sa.BigInteger, nullable=False, server_default="0"))
    op.add_column("wallet_transactions", sa.Column("admin_id", sa.BigInteger))
    op.add_column("topups", sa.Column("receipt_unique_id", sa.String(128)))
    op.add_column("topups", sa.Column("receipt_sha256", sa.String(64)))
    op.add_column("topups", sa.Column("receipt_kind", sa.String(10)))
    op.add_column("topups", sa.Column("duplicate_of", sa.BigInteger))
    op.add_column("topups", sa.Column("reject_reason", sa.String(500)))
    op.add_column("topups", sa.Column("submitted_at", sa.DateTime(timezone=True)))
    op.create_index("ix_topups_receipt_unique", "topups", ["receipt_unique_id"])
    op.execute("UPDATE topups SET status='pending' WHERE status='awaiting_review'")
    op.execute("UPDATE wallet_transactions SET balance_before = balance_after - amount")
    op.create_table(
        "trial_grants",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("order_id", sa.BigInteger),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("reset_at", sa.DateTime(timezone=True)),
        sa.Column("reset_by", sa.BigInteger),
        sa.Column("reset_scope", sa.String(16)),
    )
    op.create_index("ix_trial_grants_tg", "trial_grants", ["telegram_id"])
    op.create_index("uq_trial_one_active", "trial_grants", ["telegram_id"], unique=True,
                    postgresql_where=sa.text("reset_at IS NULL"), sqlite_where=sa.text("reset_at IS NULL"))
    op.create_table("user_restrictions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.String(12), nullable=False), sa.Column("reason", sa.String(300)), sa.Column("until", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.BigInteger), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("lifted_at", sa.DateTime(timezone=True)), sa.Column("lifted_by", sa.BigInteger))
    op.create_index("ix_user_restrictions_tg", "user_restrictions", ["telegram_id"])
    op.create_table("admin_notes",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("admin_id", sa.BigInteger, nullable=False), sa.Column("text", sa.String(1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()))
    op.create_index("ix_admin_notes_tg", "admin_notes", ["telegram_id"])
    op.create_table("discount_codes",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("kind", sa.String(8), nullable=False), sa.Column("value", sa.Integer, nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True)), sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.Column("max_uses", sa.Integer), sa.Column("max_per_user", sa.Integer, nullable=False, server_default="1"),
        sa.Column("allowed_plan_ids", sa.JSON, nullable=False), sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("used_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()))
    op.create_table("discount_redemptions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("code_id", sa.BigInteger, sa.ForeignKey("discount_codes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("telegram_id", sa.BigInteger, nullable=False), sa.Column("order_id", sa.BigInteger, nullable=False, unique=True),
        sa.Column("amount", sa.BigInteger, nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()))
    op.create_index("ix_discount_redemptions_tg", "discount_redemptions", ["telegram_id"])
    op.create_table("gift_codes",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("amount_toman", sa.BigInteger, nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("max_uses", sa.Integer, nullable=False, server_default="1"), sa.Column("used_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()))
    op.create_table("gift_redemptions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("gift_id", sa.BigInteger, sa.ForeignKey("gift_codes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("telegram_id", sa.BigInteger, nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("gift_id", "telegram_id", name="uq_gift_once_per_user"))
    op.create_table("broadcast_jobs",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True), sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("source_chat_id", sa.BigInteger, nullable=False), sa.Column("source_message_id", sa.BigInteger, nullable=False),
        sa.Column("total", sa.Integer, nullable=False, server_default="0"), sa.Column("sent", sa.Integer, nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer, nullable=False, server_default="0"), sa.Column("created_by", sa.BigInteger, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)), sa.Column("finished_at", sa.DateTime(timezone=True)))
    op.create_table("broadcast_recipients",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.BigInteger, sa.ForeignKey("broadcast_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("telegram_id", sa.BigInteger, nullable=False), sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("error", sa.String(100)), sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("job_id", "telegram_id", name="uq_broadcast_recipient"))
    op.create_index("ix_broadcast_recipients_job", "broadcast_recipients", ["job_id"])
    # keep the one-trial-per-user history of customers who already used the trial
    op.execute("INSERT INTO trial_grants (telegram_id, granted_at) SELECT telegram_id, trial_used_at FROM customers WHERE trial_used_at IS NOT NULL")


def downgrade() -> None:
    for t in ("broadcast_recipients", "broadcast_jobs", "gift_redemptions", "gift_codes", "discount_redemptions", "discount_codes", "admin_notes", "user_restrictions"):
        op.drop_table(t)
    op.drop_table("trial_grants")
    op.drop_index("ix_topups_receipt_unique", "topups")
    for t, cols in (("topups", ("submitted_at", "reject_reason", "duplicate_of", "receipt_kind", "receipt_sha256", "receipt_unique_id")), ("wallet_transactions", ("admin_id", "balance_before")),
                    ("orders", ("renew_subscription_id", "kind")), ("customers", ("last_activity", "last_name"))):
        with op.batch_alter_table(t) as b:
            for c in cols:
                b.drop_column(c)
