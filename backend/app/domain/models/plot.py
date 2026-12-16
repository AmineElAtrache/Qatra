from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Plot(Base):
    __tablename__ = "plots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("farmers.id"))
    advisor_id: Mapped[int | None] = mapped_column(ForeignKey("farmers.id"), nullable=True, index=True)
    crop: Mapped[str] = mapped_column(String(64), default="citrus")
    stage: Mapped[str] = mapped_column(String(64), default="fruit_growth")
    irrigation_method: Mapped[str] = mapped_column(String(32), default="drip")
    area_ha: Mapped[float] = mapped_column(Float, default=0.0)
    last_irrigation_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # EWKT / GeoJSON text for MVP (works without PostGIS). Upgrade to Geometry later.
    geom: Mapped[str | None] = mapped_column(Text, nullable=True)
    satellite_analysis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owner = relationship("Farmer", back_populates="plots", foreign_keys=[owner_id])
    recommendations = relationship("Recommendation", back_populates="plot")
