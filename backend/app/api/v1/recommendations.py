import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.database import get_db
from app.core.geo import centroid_lon_lat, parse_plot_geom
from app.domain.models import Farmer, Message, Plot, Recommendation
from app.services import notification
from app.services.explain import save_last_stored_state, with_satellite_analysis
from app.services.orchestrator import run_recommendation
from app.services.season import plot_season
from app.services.land_suitability import assess_plot_suitability, require_suitable_for_analysis

router = APIRouter()


@router.post("/{public_id}/recommendation")
async def create_recommendation(
    public_id: str,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
    confirm_uncertain_suitability: bool = Query(default=False),
) -> dict:
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")

    geojson = parse_plot_geom(plot.geom)
    suitability = await asyncio.to_thread(assess_plot_suitability, geojson)
    require_suitable_for_analysis(suitability, confirmed_uncertain=confirm_uncertain_suitability)
    center = centroid_lon_lat(geojson)
    lon = center[0] if center else None
    lat = center[1] if center else None

    previous = (
        db.query(Recommendation)
        .filter(Recommendation.plot_id == plot.id)
        .order_by(Recommendation.created_at.desc())
        .first()
    )
    previous_status = previous.status if previous else None

    payload = await run_recommendation(
        plot_id=plot.public_id,
        crop=plot.crop,
        stage=plot.stage,
        irrigation_method=plot.irrigation_method,
        area_ha=plot.area_ha,
        geojson=geojson,
        lat=lat,
        lon=lon,
    )

    if farmer.notify_opt_in and previous_status != payload.get("status"):
        texts = payload.get("texts") or {}
        text = texts.get("fr") or texts.get("darija") or ""
        note = await notification.notify_farmer(
            channel=None,
            telegram_chat_id=farmer.telegram_chat_id,
            recipient_email=farmer.email,
            text=text,
            localized_texts=texts,
        )
        payload["notification"] = note
        db.add(
            Message(
                farmer_id=farmer.id,
                plot_id=plot.id,
                channel=note.get("channel", "web"),
                direction="outbound",
                body=note.get("text", text),
                status=notification.delivery_status(note),
            )
        )

    row = Recommendation(
        plot_id=plot.id,
        engine_version=payload["engine_version"],
        status=payload["status"],
        etc_mm=payload.get("etc_mm"),
        gross_irrigation_mm=payload.get("gross_irrigation_mm"),
        payload=payload,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    save_last_stored_state(with_satellite_analysis(payload, plot.satellite_analysis))
    # Season totals are derived from stored rows, so they are added to the
    # response only, never written into the stored payload (replay stays exact).
    return {"id": row.id, "recommendation": {**payload, "season": plot_season(db, plot).to_dict()}}


@router.get("/{public_id}/recommendations")
def list_recommendations(
    public_id: str,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> list[dict]:
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")
    rows = (
        db.query(Recommendation)
        .filter(Recommendation.plot_id == plot.id)
        .order_by(Recommendation.created_at.desc())
        .all()
    )
    return [{"id": r.id, "status": r.status, "created_at": r.created_at, "payload": r.payload} for r in rows]
