"""Persist private Ask conversations until explicitly cleared."""

import sqlalchemy as sa
from alembic import op

revision = "0005_ask_turns"
down_revision = "0004_satellite_analysis"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ask_turns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farmer_id", sa.Integer(), sa.ForeignKey("farmers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plot_id", sa.Integer(), sa.ForeignKey("plots.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.JSON(), nullable=False),
        sa.Column("topic", sa.String(32)),
        sa.Column("language", sa.String(12), nullable=False),
    )
    op.create_index("ix_ask_history", "ask_turns", ["farmer_id", "plot_id", "id"])


def downgrade():
    op.drop_table("ask_turns")
