"""Add local persistence for experimental Prithvi analyses."""

import sqlalchemy as sa
from alembic import op

revision = "0007_prithvi_analyses"
down_revision = "0006_ask_metrics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "prithvi_analyses",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("plot_id", sa.Integer(), nullable=False),
        sa.Column("plot_public_id_snapshot", sa.String(length=64), nullable=False),
        sa.Column("requester_id", sa.Integer(), nullable=False),
        sa.Column("remote_analysis_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("geometry_snapshot", sa.JSON(none_as_null=True), nullable=False),
        sa.Column("geometry_hash", sa.String(length=64), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("min_parcel_valid_pct", sa.Float(), nullable=False),
        sa.Column("min_context_valid_pct", sa.Float(), nullable=False),
        sa.Column("max_acquisitions", sa.Integer(), nullable=False),
        sa.Column("submission_status", sa.String(length=24), nullable=False),
        sa.Column("submission_error_code", sa.String(length=64), nullable=True),
        sa.Column("technical_status", sa.String(length=24), nullable=True),
        sa.Column("current_stage", sa.String(length=24), nullable=True),
        sa.Column("scientific_status", sa.String(length=24), nullable=True),
        sa.Column("safe_error_code", sa.String(length=64), nullable=True),
        sa.Column("missing_data_reasons", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("provider_search_truncated", sa.Boolean(), nullable=True),
        sa.Column("acquisition_selection_truncated", sa.Boolean(), nullable=True),
        sa.Column("report_generated", sa.Boolean(), nullable=True),
        sa.Column("remote_execution_duration_seconds", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("submission_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_revision", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(["plot_id"], ["plots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requester_id"], ["farmers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("remote_analysis_id", name="uq_prithvi_analyses_remote_analysis_id"),
        sa.CheckConstraint(
            "submission_status IN ('pending', 'submitting', 'not_transmitted', 'accepted', 'rejected', 'unknown')",
            name="ck_prithvi_analyses_submission_status",
        ),
        sa.CheckConstraint(
            "technical_status IS NULL OR technical_status IN ('queued', 'running', 'completed', 'failed', 'interrupted')",
            name="ck_prithvi_analyses_technical_status",
        ),
        sa.CheckConstraint(
            "current_stage IS NULL OR current_stage IN ('queued', 'acquiring', 'analyzing', 'completed', 'failed', 'interrupted')",
            name="ck_prithvi_analyses_current_stage",
        ),
        sa.CheckConstraint(
            "scientific_status IS NULL OR scientific_status IN ('complete', 'partial', 'unavailable')",
            name="ck_prithvi_analyses_scientific_status",
        ),
        sa.CheckConstraint("start_date <= end_date", name="ck_prithvi_analyses_date_order"),
        sa.CheckConstraint(
            "min_parcel_valid_pct > 0 AND min_parcel_valid_pct <= 100",
            name="ck_prithvi_analyses_parcel_valid_pct",
        ),
        sa.CheckConstraint(
            "min_context_valid_pct > 0 AND min_context_valid_pct <= 100",
            name="ck_prithvi_analyses_context_valid_pct",
        ),
        sa.CheckConstraint(
            "max_acquisitions >= 2 AND max_acquisitions <= 40",
            name="ck_prithvi_analyses_max_acquisitions",
        ),
        sa.CheckConstraint("length(geometry_hash) = 64", name="ck_prithvi_analyses_geometry_hash_length"),
        sa.CheckConstraint("sync_revision >= 0", name="ck_prithvi_analyses_sync_revision"),
        sa.CheckConstraint(
            "remote_execution_duration_seconds IS NULL OR remote_execution_duration_seconds >= 0",
            name="ck_prithvi_analyses_remote_duration_nonnegative",
        ),
        sa.CheckConstraint(
            "(submission_status = 'accepted' AND remote_analysis_id IS NOT NULL) OR "
            "(submission_status <> 'accepted' AND remote_analysis_id IS NULL)",
            name="ck_prithvi_analyses_submission_remote_id",
        ),
        sa.CheckConstraint(
            "submission_status <> 'accepted' OR technical_status IS NOT NULL",
            name="ck_prithvi_analyses_accepted_has_technical_status",
        ),
        sa.CheckConstraint(
            "technical_status IS NULL OR "
            "(submission_status = 'accepted' AND remote_analysis_id IS NOT NULL)",
            name="ck_prithvi_analyses_technical_requires_acceptance",
        ),
        sa.CheckConstraint(
            "current_stage IS NULL OR technical_status IS NOT NULL",
            name="ck_prithvi_analyses_stage_requires_technical_status",
        ),
        sa.CheckConstraint(
            "scientific_status IS NULL OR "
            "(technical_status IS NOT NULL AND technical_status = 'completed')",
            name="ck_prithvi_analyses_scientific_requires_completion",
        ),
        sa.CheckConstraint(
            "submission_started_at IS NULL OR submitted_at IS NULL OR submitted_at >= submission_started_at",
            name="ck_prithvi_analyses_submission_timestamp_order",
        ),
        sa.CheckConstraint(
            "started_at IS NULL OR finished_at IS NULL OR finished_at >= started_at",
            name="ck_prithvi_analyses_remote_timestamp_order",
        ),
    )
    op.create_index(
        "ix_prithvi_analyses_plot_history",
        "prithvi_analyses",
        ["plot_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_prithvi_analyses_requester_history",
        "prithvi_analyses",
        ["requester_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_prithvi_analyses_submission_recovery",
        "prithvi_analyses",
        ["submission_status", "created_at"],
    )
    op.create_index(
        "ix_prithvi_analyses_remote_sync",
        "prithvi_analyses",
        ["technical_status", "last_synced_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_prithvi_analyses_remote_sync", table_name="prithvi_analyses")
    op.drop_index("ix_prithvi_analyses_submission_recovery", table_name="prithvi_analyses")
    op.drop_index("ix_prithvi_analyses_requester_history", table_name="prithvi_analyses")
    op.drop_index("ix_prithvi_analyses_plot_history", table_name="prithvi_analyses")
    op.drop_table("prithvi_analyses")
