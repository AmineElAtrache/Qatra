from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.database import get_db
from app.domain.models import Farmer, Plot, Recommendation
from app.services.explain import ask_qatra, save_last_stored_state, with_satellite_analysis

router = APIRouter()


class AskIn(BaseModel):
    question: str
    language: Literal["en", "fr", "ar", "darija"] | None = None


@router.post("/{public_id}/ask")
async def ask(
    public_id: str,
    body: AskIn,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> dict:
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
    answer = await ask_qatra(body.question, last_payload=payload, language=body.language)
    return {"answer": answer, "from_recommendation_id": last.id if last else None}
