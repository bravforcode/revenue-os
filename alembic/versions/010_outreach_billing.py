"""Tenant-owned recurring outreach subscription intents and mirrors."""
import sqlalchemy as sa

from alembic import op

revision = "010_outreach_billing"
down_revision = "009_auto_post"
branch_labels = None
depends_on = None


def upgrade():
    for name, kind in (
        ("tenant_id", sa.String(64)), ("product_key", sa.String(64)),
        ("stripe_customer_id", sa.String(255)), ("stripe_price_id", sa.String(255)),
        ("checkout_session_id", sa.String(255)), ("checkout_url", sa.Text()),
        ("checkout_success_url", sa.Text()), ("checkout_cancel_url", sa.Text()),
    ):
        op.add_column("revenue_os_subscriptions", sa.Column(name, kind, nullable=True))
    op.create_unique_constraint("uq_outreach_checkout_session", "revenue_os_subscriptions", ["checkout_session_id"])
    op.create_index("uq_outreach_subscription_open", "revenue_os_subscriptions", ["tenant_id", "product_key"], unique=True,
        postgresql_where=sa.text("product_key = 'active_outreach' AND status NOT IN ('canceled','expired','incomplete_expired')"))


def downgrade():
    raise RuntimeError("Billing history is retained: restore the verified backup to roll back migration 010")
