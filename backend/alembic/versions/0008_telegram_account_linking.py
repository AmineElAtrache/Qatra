"""Add secure, expiring Telegram account-link tokens."""

import sqlalchemy as sa
from alembic import op

revision = "0008_telegram_account_linking"
down_revision = "0007_prithvi_analyses"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_link_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "farmer_id",
            sa.Integer(),
            sa.ForeignKey("farmers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_telegram_link_tokens_farmer_id", "telegram_link_tokens", ["farmer_id"]
    )
    op.create_index(
        "uq_farmers_telegram_chat_id",
        "farmers",
        ["telegram_chat_id"],
        unique=True,
        postgresql_where=sa.text("telegram_chat_id IS NOT NULL"),
        sqlite_where=sa.text("telegram_chat_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_farmers_telegram_chat_id", table_name="farmers")
    op.drop_index("ix_telegram_link_tokens_farmer_id", table_name="telegram_link_tokens")
    op.drop_table("telegram_link_tokens")
