"""Persistence model for Qatra's experimental Prithvi analyses."""

from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    desc,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class PrithviAnalysis(Base):
    """A local record for one experimental Prithvi analysis request.

    Geometry validation, deterministic hashing, snapshot immutability, and
    state transition enforcement belong to the persistence layer added later.
    """

    __tablename__ = "prithvi_analyses"
    __table_args__ = (
        UniqueConstraint("remote_analysis_id", name="uq_prithvi_analyses_remote_analysis_id"),
        CheckConstraint(
            "submission_status IN ('pending', 'submitting', 'not_transmitted', 'accepted', 'rejected', 'unknown')",
            name="ck_prithvi_analyses_submission_status",
        ),
        CheckConstraint(
            "technical_status IS NULL OR technical_status IN ('queued', 'running', 'completed', 'failed', 'interrupted')",
            name="ck_prithvi_analyses_technical_status",
        ),
        CheckConstraint(
            "current_stage IS NULL OR current_stage IN ('queued', 'acquiring', 'analyzing', 'completed', 'failed', 'interrupted')",
            name="ck_prithvi_analyses_current_stage",
        ),
        CheckConstraint(
            "scientific_status IS NULL OR scientific_status IN ('complete', 'partial', 'unavailable')",
            name="ck_prithvi_analyses_scientific_status",
        ),
        CheckConstraint("start_date <= end_date", name="ck_prithvi_analyses_date_order"),
        CheckConstraint(
            "min_parcel_valid_pct > 0 AND min_parcel_valid_pct <= 100",
            name="ck_prithvi_analyses_parcel_valid_pct",
        ),
        CheckConstraint(
            "min_context_valid_pct > 0 AND min_context_valid_pct <= 100",
            name="ck_prithvi_analyses_context_valid_pct",
        ),
        CheckConstraint(
            "max_acquisitions >= 2 AND max_acquisitions <= 40",
            name="ck_prithvi_analyses_max_acquisitions",
        ),
        CheckConstraint("length(geometry_hash) = 64", name="ck_prithvi_analyses_geometry_hash_length"),
        CheckConstraint("sync_revision >= 0", name="ck_prithvi_analyses_sync_revision"),
        CheckConstraint(
            "remote_execution_duration_seconds IS NULL OR remote_execution_duration_seconds >= 0",
            name="ck_prithvi_analyses_remote_duration_nonnegative",
        ),
        CheckConstraint(
            "(submission_status = 'accepted' AND remote_analysis_id IS NOT NULL) OR "
            "(submission_status <> 'accepted' AND remote_analysis_id IS NULL)",
            name="ck_prithvi_analyses_submission_remote_id",
        ),
        CheckConstraint(
            "submission_status <> 'accepted' OR technical_status IS NOT NULL",
            name="ck_prithvi_analyses_accepted_has_technical_status",
        ),
        CheckConstraint(
            "technical_status IS NULL OR "
            "(submission_status = 'accepted' AND remote_analysis_id IS NOT NULL)",
            name="ck_prithvi_analyses_technical_requires_acceptance",
        ),
        CheckConstraint(
            "current_stage IS NULL OR technical_status IS NOT NULL",
            name="ck_prithvi_analyses_stage_requires_technical_status",
        ),
        CheckConstraint(
            "scientific_status IS NULL OR "
            "(technical_status IS NOT NULL AND technical_status = 'completed')",
            name="ck_prithvi_analyses_scientific_requires_completion",
        ),
        CheckConstraint(
            "submission_started_at IS NULL OR submitted_at IS NULL OR submitted_at >= submission_started_at",
            name="ck_prithvi_analyses_submission_timestamp_order",
        ),
        CheckConstraint(
            "started_at IS NULL OR finished_at IS NULL OR finished_at >= started_at",
            name="ck_prithvi_analyses_remote_timestamp_order",
        ),
        Index(
            "ix_prithvi_analyses_plot_history",
            "plot_id",
            desc("created_at"),
            desc("id"),
        ),
        Index(
            "ix_prithvi_analyses_requester_history",
            "requester_id",
            desc("created_at"),
            desc("id"),
        ),
        Index("ix_prithvi_analyses_submission_recovery", "submission_status", "created_at"),
        Index("ix_prithvi_analyses_remote_sync", "technical_status", "last_synced_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    plot_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plots.id", ondelete="RESTRICT"), nullable=False
    )
    # Preserves the public identity used in the original remote request even
    # if Plot.public_id changes later; required for durable request correlation.
    plot_public_id_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    requester_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("farmers.id", ondelete="RESTRICT"), nullable=False
    )
    remote_analysis_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    # JSON(none_as_null=True) makes Python None SQL NULL. A database JSON null
    # can still be supplied explicitly; structural validation is application work.
    geometry_snapshot: Mapped[dict] = mapped_column(JSON(none_as_null=True), nullable=False)
    geometry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    min_parcel_valid_pct: Mapped[float] = mapped_column(Float, nullable=False, default=90)
    min_context_valid_pct: Mapped[float] = mapped_column(Float, nullable=False, default=90)
    max_acquisitions: Mapped[int] = mapped_column(Integer, nullable=False, default=20)

    submission_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    submission_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    technical_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    current_stage: Mapped[str | None] = mapped_column(String(24), nullable=True)
    scientific_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    safe_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    missing_data_reasons: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    provider_search_truncated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    acquisition_selection_truncated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    report_generated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    remote_execution_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    submission_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remote_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sync_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    plot = relationship("Plot", foreign_keys=[plot_id])
    requester = relationship("Farmer", foreign_keys=[requester_id])

