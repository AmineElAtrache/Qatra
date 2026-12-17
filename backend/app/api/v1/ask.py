from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.database import get_db
from agent_ai_ask.core.models import Intent
from app.domain.models import AskTurn, Farmer, Plot, Recommendation
from app.services.ask.orchestrator import AskOrchestrator
from app.services.explain import save_last_stored_state, with_satellite_analysis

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


class AskOut(BaseModel):
    answer: LocalizedAnswer
    from_recommendation_id: int | None = None


class Exchange(BaseModel):
    question: str
    answer: LocalizedAnswer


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
    return [Exchange(question=row.question, answer=row.answer)
            for row in _turns(db, farmer.id, plot.id).order_by(AskTurn.id)]


@router.post("/{public_id}/ask")
async def ask(
    public_id: str,
    body: AskIn,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> AskOut:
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
    payload = with_satellite_analysis(state, plot.satellite_analysis)
    if last:
        save_last_stored_state(payload)

    session = AskOrchestrator(public_id, farmer.id)
    turns = _turns(db, farmer.id, plot.id)
    previous_id = None
    if body.use_context:
        for row in turns.order_by(AskTurn.id):
            previous_id = row.id
            session.remember(row.question, Intent(row.topic) if row.topic else None, row.language, row.answer)
    result = await session.ask(
        body.question, language=body.language, payload=payload,
        recommendation_id=last.id if last else None,
    )
    answer = LocalizedAnswer.model_validate(result.raw_response)
    if body.use_context:
        # Serialize only the write, never hold a row lock during provider calls.
        db.query(Plot.id).filter_by(id=plot.id, owner_id=farmer.id).with_for_update().one()
        latest_id = turns.with_entities(AskTurn.id).order_by(AskTurn.id.desc()).limit(1).scalar()
        if latest_id != previous_id:
            raise HTTPException(status_code=409, detail="Conversation changed. Please reload.")
        db.add(AskTurn(farmer_id=farmer.id, plot_id=plot.id, question=body.question,
                       answer=answer.model_dump(), language=result.language, topic=session.last_topic))
        db.commit()
    return AskOut(
        answer=answer,
        from_recommendation_id=result.from_recommendation_id,
    )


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
    _turns(db, farmer.id, plot.id).delete(synchronize_session=False)
    db.commit()
    return {"status": "cleared", "plot_id": public_id}
