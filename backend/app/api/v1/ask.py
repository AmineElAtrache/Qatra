from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.database import get_db
from app.domain.models import Farmer, Plot, Recommendation
from app.services.ask.orchestrator import AskOrchestrator, clear_orchestrator, get_or_create_orchestrator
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


class AskOut(BaseModel):
    answer: LocalizedAnswer
    from_recommendation_id: int | None = None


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

    session = (get_or_create_orchestrator(farmer.id, public_id) if body.use_context
               else AskOrchestrator(public_id, farmer.id))
    result = await session.ask(
        body.question, language=body.language, payload=payload,
        recommendation_id=last.id if last else None,
    )
    return AskOut(
        answer=LocalizedAnswer.model_validate(result.raw_response),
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

    clear_orchestrator(farmer.id, public_id)
    return {"status": "cleared", "plot_id": public_id}
