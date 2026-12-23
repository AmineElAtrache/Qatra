"""Validated orchestration; scientific component implementations are unchanged."""
from __future__ import annotations
import json, math, uuid
from pathlib import Path
import numpy as np
from .preprocessing import HLSPreprocessor
from .feature_extractor import PrithviFeatureExtractor
from .change_detection import ChangeDetector
from .anomaly_detection import TemporalAnomalyDetector
from .comparison import SpectralComparison
from .visualization import AnalysisVisualizer
from .explanation import generate_anomaly_evidence
from .spectral_xai import generate_spectral_ablation

LIMITATIONS=["Experimental complementary analysis, not an irrigation predictor.","A 480 m patch represents surrounding context, not necessarily the parcel.","Single-frame inference; temporal/location coordinates are not supplied to the model.","Anomaly evidence is not causal attribution; neighborhood quality is not calibrated probability.","Historical baseline is limited and not validated seasonal climatology."]

def load_analysis_config(path):
    c=json.loads(Path(path).read_text(encoding="utf-8")); aliases={"min_valid_pct":"min_valid_pct","min_reference_acquisitions":"min_reference_acquisitions","anomaly_threshold":"anomaly_threshold"}
    for key in ("min_parcel_valid_pct","min_context_valid_pct","max_acquisitions","min_reference_acquisitions","anomaly_threshold"):
        if key not in c: raise ValueError("analysis_config_missing_"+key)
    c["min_valid_pct"]=c["min_valid_pct"] if "min_valid_pct" in c else 90.0
    for k in ("min_parcel_valid_pct","min_context_valid_pct","min_valid_pct"):
        if not math.isfinite(float(c[k])) or not 0<float(c[k])<=100: raise ValueError("invalid_"+k)
    if int(c["max_acquisitions"])<2 or int(c["min_reference_acquisitions"])<3: raise ValueError("invalid_acquisition_limits")
    if not math.isfinite(float(c["anomaly_threshold"])) or float(c["anomaly_threshold"])<=0: raise ValueError("invalid_anomaly_threshold")
    return c

def _safe_manifest(root, paths):
    root=Path(root).resolve(); result=[]
    for item in paths:
        p=Path(item)
        if p.is_symlink(): continue
        resolved=p.resolve()
        if root not in resolved.parents or not resolved.is_file(): continue
        result.append({"artifact_id":resolved.relative_to(root).as_posix(),"size_bytes":resolved.stat().st_size})
    return sorted({x["artifact_id"]:x for x in result}.values(),key=lambda x:x["artifact_id"])

def _run_analysis(data_dir, output_dir, config_path, *, earlier_date=None, later_date=None, model=None,
                 min_valid_pct=None, min_references=None, threshold=None):
    out=Path(output_dir).resolve(); data=Path(data_dir).resolve(); out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()): raise ValueError("output_directory_must_be_empty")
    cfg=load_analysis_config(config_path)
    min_valid_pct = cfg["min_valid_pct"] if min_valid_pct is None else min_valid_pct
    min_references = cfg["min_reference_acquisitions"] if min_references is None else min_references
    threshold = cfg["anomaly_threshold"] if threshold is None else threshold
    try:
        effective_valid_pct=float(min_valid_pct)
        effective_references=float(min_references)
        effective_threshold=float(threshold)
    except (TypeError,ValueError,OverflowError) as exc:
        raise ValueError("invalid_analysis_override") from exc
    if not math.isfinite(effective_valid_pct) or not 0<effective_valid_pct<=100: raise ValueError("invalid_min_valid_pct")
    if not math.isfinite(effective_references) or not effective_references.is_integer() or effective_references<3: raise ValueError("invalid_min_references")
    if not math.isfinite(effective_threshold) or effective_threshold<=0: raise ValueError("invalid_threshold")
    min_valid_pct=effective_valid_pct
    min_references=int(effective_references)
    threshold=effective_threshold
    pre=HLSPreprocessor(str(Path(config_path).with_name("prithvi_config.json")),min_valid_pct)
    meta=json.loads((data/"metadata.json").read_text(encoding="utf-8")); dates=sorted(s["date"] for s in meta.get("scenes",[]))
    # Dynamic acquisition metadata may contain valid historical downloads after
    # the requested target failed. Never silently analyze the earlier last date.
    requested_target=meta.get("requested_target_date",meta.get("target_date"))
    if "analysis_authorized" in meta and not meta["analysis_authorized"]:
        raise ValueError("requested_target_acquisition_unavailable")
    if requested_target is not None and (not meta.get("target_downloaded",True) or not dates or dates[-1]!=requested_target):
        raise ValueError("requested_target_acquisition_unavailable")
    change={"status":"unavailable","reason":"insufficient_acquisitions"}; anomaly={"status":"unavailable","reason":"insufficient_historical_references"}; comparison={"status":"unavailable","reason":"prithvi_anomaly_artifacts_unavailable"}; visual={"status":"unavailable","reason":"analysis_incomplete"}; evidence=[]; spectral_xai={"status":"unavailable","reason":"anomaly_analysis_unavailable"}; generated=[]
    # Validate explicit selections even when there is too little data for a comparison.
    for selected in (earlier_date,later_date):
        if selected is not None and selected not in dates: raise ValueError("requested_date_unavailable")
    insufficient=len(dates)<2
    if insufficient:
        status="unavailable"
        change={"status":"unavailable","reason":"insufficient_acquisitions","available":len(dates),"required":2}
        anomaly={"status":"unavailable","reason":"insufficient_acquisitions","available":len(dates),"required":int(min_references)+1}
        comparison={"status":"unavailable","reason":"insufficient_acquisitions"}
    elif dates:
        later_date=later_date or dates[-1]; earlier_date=earlier_date or dates[0]
        if earlier_date>=later_date: raise ValueError("invalid_date_order")
        # Anomaly target is the final acquired date. Do not let selected change dates redefine it.
        target=dates[-1]; refs=[d for d in dates if d<target]
        history=pre.load_history(data)
        if len(dates)>=2:
            if model is not None and (model.preprocessor.config!=pre.config or model.grid_size!=pre.grid_size): raise ValueError("incompatible_model_preprocessor")
            extractor=model or PrithviFeatureExtractor(pre,device="cpu")
            change=ChangeDetector(pre,extractor).analyze(history,out/"change",earlier_date,later_date)
            shared=pre.shared_mask(history["masks"]); np.save(out/"shared_valid_mask.npy",shared); generated.append(out/"shared_valid_mask.npy")
            if len(refs)<int(min_references): anomaly={"status":"unavailable","reason":"insufficient_historical_references","available":len(refs),"required":int(min_references)}
            elif not pre.valid_patches(shared).any(): anomaly={"status":"unavailable","reason":"no_valid_shared_patches"}
            else:
                cube=extractor.extract_history(history["images"],dates,shared); np.save(out/"temporal_embeddings.npy",cube.numpy()); generated.append(out/"temporal_embeddings.npy")
                anomaly=TemporalAnomalyDetector(pre,threshold=float(threshold),min_reference_acquisitions=int(min_references)).analyze(history,cube,shared,out/"anomaly")
            required=[out/"anomaly"/x for x in ("anomaly_zscore.tif","anomaly_quality_class.tif")]
            if anomaly.get("status")=="experimental" and all(p.is_file() for p in required):
                comparison=SpectralComparison(pre,threshold=float(threshold)).analyze(history,out/"anomaly",out/"comparison")
                try:
                    spectral_xai=generate_spectral_ablation(
                        history,cube,shared,pre,extractor,out/"explanation",
                        threshold=float(threshold),
                    )
                    generated.extend(path for path in (out/"explanation"/"spectral_xai.json",out/"explanation"/"spectral_xai.png") if path.is_file())
                except Exception as exc:
                    spectral_xai={"status":"unavailable","reason":type(exc).__name__}
            if all(x.get("status")=="experimental" for x in (change,anomaly,comparison)):
                try:
                    interim={"plot_id":meta.get("plot_id"),"change_detection":change,"anomaly_detection":anomaly}
                    visual_path=Path(AnalysisVisualizer().generate(data,out,interim))
                    if not visual_path.is_file() or visual_path.stat().st_size==0: raise RuntimeError("visualization_output_empty")
                    visual=str(visual_path); generated.append(visual_path)
                except Exception as exc:
                    detail=str(exc)
                    # Report only a safe relative artifact label, never a host path.
                    missing=next((name for name in ("advanced_satellite_report.json","anomaly/anomaly_zscore.tif","comparison/ndvi_anomaly_zscore.tif","change/prithvi_change_map.tif") if name in detail),None)
                    if missing is None and isinstance(exc,FileNotFoundError):
                        candidate=Path(detail.strip("'\" ")).name
                        if candidate and candidate not in {".",".."}: missing=candidate
                    visual={"status":"failed","reason":type(exc).__name__,"missing_artifact":missing}
                try: evidence=generate_anomaly_evidence(data,out); generated.extend((out/"explanation").glob("*"))
                except Exception as exc: evidence={"status":"failed","reason":type(exc).__name__}
            generated.extend(p for folder in (out/"change",out/"anomaly",out/"comparison") if folder.exists() for p in folder.iterdir())
        components=(change,anomaly,comparison)
        states=[v.get("status") for v in components]
        n=sum(s=="experimental" for s in states)
        status="complete" if n==3 and isinstance(visual,str) and (out/visual).is_file() and (out/visual).stat().st_size>0 and not (isinstance(evidence,dict) and evidence.get("status")=="failed") else "partial" if n or visual.get("status")=="failed" else "unavailable"
    report={"analysis_id":str(uuid.uuid4()),"plot_id":meta.get("plot_id"),"model":"Prithvi-EO-2.0-tiny-TL","model_version":"pretrained","execution_status":status,"status":status,"scientific_maturity":"experimental","acquisition_dates":dates,"target_date":dates[-1] if dates else None,"historical_reference_dates":[d for d in dates if dates and d<dates[-1]],"acquisition_metadata":meta.get("scenes",[]),"quality":meta.get("quality_report",[]),"spatial":{k:meta.get(k) for k in ("crs","transform","bounds","resolution","width","height","bands")},"model_config":{k:pre.config.get(k) for k in ("img_size","patch_size","in_chans","embed_dim","mean","std")} if dates else {},"change_detection":change,"anomaly_detection":anomaly,"ndvi_ndmi_comparison":comparison,"spectral_xai":spectral_xai,"visualization":Path(visual).name if isinstance(visual,str) else visual,"anomaly_evidence":evidence,"artifact_manifest":_safe_manifest(out,generated),"missing_data_reasons":[x["reason"] for x in (change,anomaly,comparison) if x.get("status")=="unavailable"],"scientific_limitations":LIMITATIONS}
    (out/"report.json").write_text(json.dumps(report,allow_nan=False,indent=2),encoding="utf-8")
    return report

def run_analysis(data_dir, output_dir, config_path, **kwargs):
    try:
        return _run_analysis(data_dir,output_dir,config_path,**kwargs)
    except ValueError:
        raise
    except Exception as exc:
        return {"analysis_id":str(uuid.uuid4()),"execution_status":"failed","status":"failed","scientific_maturity":"experimental","failure_reason":type(exc).__name__,"missing_data_reasons":[]}
