"""Cache reviewed Gemini explanations per satellite analysis and language."""

import sqlalchemy as sa
from alembic import op

revision = "0009_satellite_explanations"
down_revision = "0008_telegram_account_linking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "satellite_explanations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "analysis_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("prithvi_analyses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("language", sa.String(length=2), nullable=False),
        sa.Column("report_hash", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "analysis_id",
            "language",
            "report_hash",
            "prompt_version",
            name="uq_satellite_explanations_cache_key",
        ),
    )
    op.create_index(
        "ix_satellite_explanations_analysis_id",
        "satellite_explanations",
        ["analysis_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_satellite_explanations_analysis_id",
        table_name="satellite_explanations",
    )
    op.drop_table("satellite_explanations")
