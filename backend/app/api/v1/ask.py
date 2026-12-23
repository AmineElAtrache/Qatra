from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.config import settings
from app.core.database import get_db
from agent_ai_ask.core.models import Intent
from app.domain.models import AskMetric, AskTurn, Farmer, Plot, Recommendation
from app.services.ask.telemetry import observe
from app.services.ask.orchestrator import AskOrchestrator
from app.services.explain import save_last_stored_state, with_satellite_analysis
from app.domain.models.prithvi_analysis import PrithviAnalysis

router = APIRouter()


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    language: Literal["en", "fr", "ar", "darija"] | None = None
    use_context: bool = True

    @field_validator("question")
    @classmethod
    def non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Empty question")
        return value.strip()


class AskSource(BaseModel):
    id: str
    title: str | None = None
    url: str | None = None
    section: str | None = None


class LocalizedAnswer(BaseModel):
    en: str
    fr: str
    ar: str
    darija: str
    answer: str
    language: str
    source: str
    note: str
    provider: Literal["gemini", "grok", "local"] | None = None
    model: str | None = None
    model_lookup: bool | None = None
    evidence: Literal["stored", "unavailable"] | None = None
    sources: list[AskSource] | None = None
    generation_mode: Literal["llm", "template"] | None = None


class AskOut(BaseModel):
    answer: LocalizedAnswer
    from_recommendation_id: int | None = None
    metric_id: int | None = None
    sources: list[AskSource] | None = None
    generation_mode: Literal["llm", "template"] | None = None


class Exchange(BaseModel):
    question: str
    answer: LocalizedAnswer
    metric_id: int | None = None
    helpful: bool | None = None


def _turns(db: Session, farmer_id: int, plot_id: int):
    return db.query(AskTurn).filter_by(farmer_id=farmer_id, plot_id=plot_id)


@router.get("/{public_id}/ask/history")
def history(
    public_id: str,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> list[Exchange]:
    plot = db.query(Plot).filter_by(public_id=public_id, owner_id=farmer.id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")
    rows = _turns(db, farmer.id, plot.id).outerjoin(AskMetric, AskMetric.turn_id == AskTurn.id)
    return [Exchange(question=row.question, answer=row.answer, metric_id=metric_id, helpful=helpful)
            for row, metric_id, helpful in rows.add_columns(AskMetric.id, AskMetric.helpful).order_by(AskTurn.id)]


@router.post("/{public_id}/ask")
async def ask(
    public_id: str,
    body: AskIn,
    request: Request,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> AskOut:
    started = perf_counter()
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")

    last = (
        db.query(Recommendation)
        .filter(Recommendation.plot_id == plot.id)
        .order_by(Recommendation.created_at.desc(), Recommendation.id.desc())
        .first()
    )
    # Explicit empty state prevents falling back to another plot's offline snapshot.
    state = last.payload if last and isinstance(last.payload, dict) else {}
    if last and last.status != "show_dose":
        state = {**state, "status": last.status}
    saved_satellite = plot.satellite_analysis
    if isinstance(saved_satellite, dict) and saved_satellite.get("geometry_staleness") == "stale":
        saved_satellite = None
    payload = with_satellite_analysis(state, saved_satellite)
    # Add only a compact, allowlisted report from the latest completed analysis
    # owned by this farmer for this plot. Failure leaves legacy Ask unchanged.
    if settings.prithvi_enabled:
        client = getattr(request.app.state, "prithvi_client", None)
        latest = (db.query(PrithviAnalysis).filter_by(plot_id=plot.id, requester_id=farmer.id,
                  technical_status="completed", submission_status="accepted")
                  .order_by(PrithviAnalysis.created_at.desc(), PrithviAnalysis.id.desc()).first())
        if client is not None and latest is not None and latest.remote_analysis_id is not None:
            try:
                db.commit()  # do not hold a database transaction across remote HTTP
                report = await client.report(latest.remote_analysis_id)
                payload["prithvi_analysis"] = {
                    "scientific_status": latest.scientific_status,
                    "acquisition_dates": report.acquisition_dates,
                    "change_detection": report.change_detection,
                    "anomaly_detection": report.anomaly_detection,
                    "ndvi_ndmi_comparison": report.ndvi_ndmi_comparison,
                    "spectral_xai": report.spectral_xai,
                    "missing_data_reasons": report.missing_data_reasons,
                    "scientific_limitations": report.scientific_limitations,
                }
            except Exception:
                payload.pop("prithvi_analysis", None)
    if last:
        save_last_stored_state(payload)

    session = AskOrchestrator(public_id, farmer.id)
    turns = _turns(db, farmer.id, plot.id)
    previous_id = None
    if body.use_context:
        for row in turns.order_by(AskTurn.id):
            previous_id = row.id
            session.remember(row.question, Intent(row.topic) if row.topic else None, row.language, row.answer)
    with observe() as stats:
        result = await session.ask(
            body.question, language=body.language, payload=payload,
            recommendation_id=last.id if last else None,
            profile={
                "created_at": last.created_at.isoformat() if last else None,
                "crop": "citrus" if plot.crop == "citrus" else None,
                "stage": plot.stage if plot.stage in ("initial", "flowering", "fruit_growth", "maturity", "dormant") else None,
                "method": plot.irrigation_method if plot.irrigation_method in ("drip", "surface") else None,
            },
        )
    answer = LocalizedAnswer.model_validate(result.raw_response)
    answer.generation_mode = (
        "llm" if answer.source in {"gemini", "grok", "local"} else "template"
    )
    latency_ms = round((perf_counter() - started) * 1000, 2)
    turn = None
    if body.use_context:
        # Serialize only the write, never hold a row lock during provider calls.
        db.query(Plot.id).filter_by(id=plot.id, owner_id=farmer.id).with_for_update().one()
        latest_id = turns.with_entities(AskTurn.id).order_by(AskTurn.id.desc()).limit(1).scalar()
        if latest_id != previous_id:
            raise HTTPException(status_code=409, detail="Conversation changed. Please reload.")
        turn = AskTurn(farmer_id=farmer.id, plot_id=plot.id, question=body.question,
                       answer=answer.model_dump(), language=result.language, topic=session.last_topic)
        db.add(turn)
        db.flush()
    if answer.source == "fallback" and not stats.reason:
        stats.reason = "unknown"
    metric = AskMetric(farmer_id=farmer.id, plot_id=plot.id, turn_id=turn.id if turn else None,
                       latency_ms=latency_ms, source=answer.source, provider=answer.provider, stats=asdict(stats))
    db.add(metric)
    db.flush()
    metric_id = metric.id
    db.commit()
    return AskOut(
        answer=answer,
        metric_id=metric_id,
        from_recommendation_id=result.from_recommendation_id,
        sources=answer.sources,
        generation_mode=answer.generation_mode,
    )


class Rating(BaseModel):
    helpful: StrictBool | None


def _metrics(db: Session, farmer_id: int, public_id: str):
    plot = db.query(Plot).filter_by(public_id=public_id, owner_id=farmer_id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")
    return db.query(AskMetric).filter_by(farmer_id=farmer_id, plot_id=plot.id)


@router.put("/{public_id}/ask/feedback/{metric_id}")
def feedback(public_id: str, metric_id: int, rating: Rating, db: Session = Depends(get_db),
             farmer: Farmer = Depends(get_current_farmer)) -> Rating:
    metric = _metrics(db, farmer.id, public_id).filter_by(id=metric_id).first()
    if not metric:
        raise HTTPException(status_code=404, detail="Response not found")
    metric.helpful = rating.helpful
    db.commit()
    return rating


@router.get("/{public_id}/ask/performance")
def performance(public_id: str, days: Literal["1", "7", "30"] = "7", db: Session = Depends(get_db),
                farmer: Farmer = Depends(get_current_farmer)) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=int(days))
    rows = (_metrics(db, farmer.id, public_id).filter(AskMetric.created_at >= since)
            .order_by(AskMetric.created_at.desc(), AskMetric.id.desc()).limit(501).all())
    return {"truncated": len(rows) > 500, "samples": [
        {"time": row.created_at, "latency_ms": row.latency_ms, "source": row.source,
         "provider": row.provider, "helpful": row.helpful, **row.stats}
        for row in rows[:500]
    ]}


@router.post("/{public_id}/ask/clear")
async def clear_context(
    public_id: str,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> dict:
    """Clear conversation context for this plot."""
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")

    db.query(Plot.id).filter_by(id=plot.id, owner_id=farmer.id).with_for_update().one()
    # SQLite deployments may not enforce ON DELETE SET NULL.
    db.query(AskMetric).filter_by(farmer_id=farmer.id, plot_id=plot.id).filter(
        AskMetric.turn_id.is_not(None)
    ).update({AskMetric.turn_id: None}, synchronize_session=False)
    _turns(db, farmer.id, plot.id).delete(synchronize_session=False)
    db.commit()
    return {"status": "cleared", "plot_id": public_id}
