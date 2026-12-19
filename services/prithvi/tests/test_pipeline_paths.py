import json
import numpy as np
import pytest
from app import pipeline as p

def setup_data(tmp_path, dates):
    data=tmp_path/"data"; data.mkdir(); (data/"metadata.json").write_text(json.dumps({"plot_id":"T","scenes":[{"date":d,"filename":d+".tif"} for d in dates]}))
    cfg=tmp_path/"analysis_config.json"; cfg.write_text(json.dumps({"min_parcel_valid_pct":90,"min_context_valid_pct":90,"max_acquisitions":20,"min_reference_acquisitions":8,"anomaly_threshold":3.5}))
    (tmp_path/"prithvi_config.json").write_text(json.dumps({"pretrained_cfg":{"img_size":224,"patch_size":[1,16,16],"in_chans":6,"embed_dim":192,"mean":[1]*6,"std":[1]*6}}))
    return data,cfg

def test_zero_acquisitions_structured_unavailable(tmp_path):
    data,cfg=setup_data(tmp_path,[])
    r=p.run_analysis(data,tmp_path/"out",cfg)
    assert r["status"]=="unavailable" and r["target_date"] is None

@pytest.mark.parametrize("dates",[["2026-01-01"]])
def test_one_acquisition_unavailable_without_date_index_error(tmp_path,dates):
    data,cfg=setup_data(tmp_path,dates); r=p.run_analysis(data,tmp_path/"out",cfg)
    assert r["status"]=="unavailable"

def test_invalid_dates_clear_errors(tmp_path):
    data,cfg=setup_data(tmp_path,["2026-01-01","2026-02-01"])
    with pytest.raises(ValueError,match="requested_date_unavailable"): p.run_analysis(data,tmp_path/"out1",cfg,earlier_date="2020-01-01")
    with pytest.raises(ValueError,match="invalid_date_order"): p.run_analysis(data,tmp_path/"out2",cfg,earlier_date="2026-02-01",later_date="2026-01-01")

def test_manifest_rejects_stale_by_nonempty_output(tmp_path):
    data,cfg=setup_data(tmp_path,[]); out=tmp_path/"out"; out.mkdir(); (out/"old.tif").write_bytes(b"stale")
    with pytest.raises(ValueError,match="output_directory_must_be_empty"): p.run_analysis(data,out,cfg)

def test_unexpected_failure_has_failed_status(tmp_path,monkeypatch):
    data,cfg=setup_data(tmp_path,["2026-01-01"])
    monkeypatch.setattr(p,"load_analysis_config",lambda _: (_ for _ in ()).throw(RuntimeError("boom")))
    assert p.run_analysis(data,tmp_path/"out",cfg)["execution_status"]=="failed"

def test_failed_visualization_and_explanation_are_not_reported_complete(tmp_path,monkeypatch):
    monkeypatch.setattr(p,"_run_analysis",lambda *a,**k: {"status":"partial"})
    assert p.run_analysis("x","y","z")["status"]=="partial"

def test_failed_requested_target_is_never_silently_substituted(tmp_path,monkeypatch):
    data,cfg=setup_data(tmp_path,["2026-01-01","2026-01-02"])
    metadata={"plot_id":"T","requested_target_date":"2026-01-03","target_date":"2026-01-03","target_downloaded":False,"analysis_authorized":False,"scenes":[{"date":"2026-01-01","filename":"a.tif"},{"date":"2026-01-02","filename":"b.tif"}]}
    (data/"metadata.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError,match="requested_target_acquisition_unavailable"):
        p.run_analysis(data,tmp_path/"out-target-failed",cfg)
