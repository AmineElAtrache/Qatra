from pathlib import Path
from fastapi import FastAPI, HTTPException
from .schemas import AnalysisRequest, AnalysisResponse
from .acquisition import acquire
from .pipeline import run_analysis
import os

ROOT=Path(os.getenv("PRITHVI_DATA_ROOT","/data")).resolve()
CONFIG=Path(os.getenv("PRITHVI_CONFIG","/app/config/prithvi_config.json"))
app=FastAPI(title="Qatra Prithvi Experimental Service",version="1.0.0",docs_url=None,redoc_url=None)
@app.get("/health")
def health(): return {"status":"ok","service":"prithvi","experimental":True}
@app.post("/internal/v1/analysis",response_model=AnalysisResponse)
def analyze(req: AnalysisRequest):
    data=(ROOT/req.plot_id/"input").resolve(); out=(ROOT/req.plot_id/"runs").resolve()
    if ROOT not in data.parents or ROOT not in out.parents: raise HTTPException(400,"invalid_artifact_location")
    try:
        acquire(req.geometry,req.plot_id,req.start_date,req.end_date,data,
                min_parcel_valid_pct=req.min_parcel_valid_pct,min_context_valid_pct=req.min_context_valid_pct,
                max_acquisitions=req.max_acquisitions)
        report=run_analysis(data,out,CONFIG)
        return report
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc
    except Exception as exc: raise HTTPException(503,"analysis_unavailable") from exc
