import json
import numpy as np
import pytest
from app.pipeline import load_analysis_config, _safe_manifest

def test_config_validation(tmp_path):
    p=tmp_path/"config.json"; p.write_text(json.dumps({"min_parcel_valid_pct":90,"min_context_valid_pct":90,"max_acquisitions":20,"min_reference_acquisitions":8,"anomaly_threshold":3.5}))
    assert load_analysis_config(p)["min_valid_pct"]==90
    p.write_text('{"min_parcel_valid_pct":0,"min_context_valid_pct":90,"max_acquisitions":20,"min_reference_acquisitions":8,"anomaly_threshold":3.5}')
    with pytest.raises(ValueError): load_analysis_config(p)

def test_manifest_is_current_run_only(tmp_path):
    root=tmp_path/"run"; root.mkdir(); a=root/"new.tif"; a.write_bytes(b"new")
    stale=root/"stale.tif"; stale.write_bytes(b"old")
    outside=tmp_path/"outside"; outside.write_bytes(b"no")
    got=_safe_manifest(root,[a,outside,root/"missing",a])
    assert got==[{"artifact_id":"new.tif","size_bytes":3}]
    link=root/"escape"; link.symlink_to(outside)
    assert _safe_manifest(root,[link])==[]

def test_config_original_keys_separate_quality_gates(tmp_path):
    p=tmp_path/"c.json"; p.write_text(json.dumps({"min_parcel_valid_pct":91,"min_context_valid_pct":92,"max_acquisitions":20,"min_reference_acquisitions":8,"anomaly_threshold":3.5}))
    c=load_analysis_config(p)
    assert (c["min_parcel_valid_pct"],c["min_context_valid_pct"],c["min_valid_pct"])==(91,92,90)

def test_preprocessor_shared_mask_and_coverage():
    from app.preprocessing import HLSPreprocessor
    p=object.__new__(HLSPreprocessor); p.image_size=224; p.patch_size=16; p.grid_size=14
    a=np.ones((224,224),bool); b=a.copy(); b[0,0]=False
    shared=p.shared_mask([a,b]); assert shared.sum()==224*224-1
    assert p.patch_coverage(shared).shape==(14,14)

def test_raster_artifact_refuses_wrong_shape(tmp_path):
    from app.raster_utils import save_patch_raster
    with pytest.raises(ValueError): save_patch_raster(tmp_path/"x.tif",np.ones((2,3)),{"crs":"EPSG:32629","transform":None},16,np.ones((14,14),bool))
