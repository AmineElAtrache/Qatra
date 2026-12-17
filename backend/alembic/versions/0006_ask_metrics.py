"""Keep operational measurements separate from conversation content."""

import sqlalchemy as sa
from alembic import op

revision = "0006_ask_metrics"
down_revision = "0005_ask_turns"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ask_metrics",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farmer_id", sa.Integer(), sa.ForeignKey("farmers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plot_id", sa.Integer(), sa.ForeignKey("plots.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.Integer(), sa.ForeignKey("ask_turns.id", ondelete="SET NULL"), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(16)),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("helpful", sa.Boolean()),
    )
    op.create_index("ix_ask_metrics_window", "ask_metrics", ["farmer_id", "plot_id", "created_at"])


def downgrade():
    op.drop_table("ask_metrics")
