import importlib.util,json
from pathlib import Path
import numpy as np
import rasterio
from rasterio.transform import from_origin
from app.visualization import AnalysisVisualizer

def write_raster(path,array,crs="EPSG:32629",transform=None,nodata=-9999):
    path.parent.mkdir(parents=True,exist_ok=True); a=np.asarray(array,dtype="float32")
    with rasterio.open(path,"w",driver="GTiff",height=a.shape[0],width=a.shape[1],count=1,dtype="float32",crs=crs,transform=transform or from_origin(0,960,480,480),nodata=nodata) as dst: dst.write(a,1)

def test_visualization_synthetic_current_run_artifacts(tmp_path):
    data=tmp_path/"data"; data.mkdir(); results=tmp_path/"run"
    for day in ("2026-01-01","2026-02-01"):
        p=data/f"hls_{day}.tif"; p.parent.mkdir(exist_ok=True)
        with rasterio.open(p,"w",driver="GTiff",height=4,width=4,count=7,dtype="float32",crs="EPSG:32629",transform=from_origin(0,120,30,30)) as dst: dst.write(np.ones((7,4,4),dtype="float32"))
    for rel in ("change/prithvi_change_map.tif","anomaly/anomaly_distance.tif","anomaly/anomaly_zscore.tif","anomaly/patch_valid_coverage.tif","comparison/ndvi_anomaly_zscore.tif","comparison/ndmi_anomaly_zscore.tif","comparison/anomaly_comparison.tif"):
        write_raster(results/rel,np.ones((2,2)))
    report={"plot_id":"SYN","change_detection":{"status":"experimental","earlier_date":"2026-01-01","later_date":"2026-02-01"},"anomaly_detection":{"status":"experimental"}}
    result=AnalysisVisualizer().generate(data,results,report)
    assert Path(result).is_file() and Path(result).stat().st_size>0

def test_visualization_missing_input_reports_relative_artifact(tmp_path):
    import pytest
    data=tmp_path/"data"; data.mkdir(); results=tmp_path/"run"; (results/"change").mkdir(parents=True)
    with pytest.raises(FileNotFoundError) as exc:
        AnalysisVisualizer().generate(data,results,{"plot_id":"S","change_detection":{"status":"experimental","earlier_date":"2026-01-01","later_date":"2026-02-01"},"anomaly_detection":{"status":"experimental"}})
    identifier=str(exc.value)
    assert identifier=="hls_2026-01-01.tif"
    assert not Path(identifier).is_absolute()
    assert str(tmp_path) not in identifier

def load_comparator():
    path=Path(__file__).with_name("compare_regression.py")
    spec=importlib.util.spec_from_file_location("compare_regression",path); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module.compare

def make_run(root,delta=0,crs="EPSG:32629",date="2026-12-13",coord=(5,5)):
    transform=from_origin(0,6720,480,480)
    rasters={"anomaly/anomaly_zscore.tif":np.zeros((14,14)),"comparison/ndmi_anomaly_zscore.tif":np.zeros((14,14)),"comparison/anomaly_comparison.tif":np.zeros((14,14)),"change/prithvi_change_map.tif":np.ones((14,14))*.08,"anomaly/anomaly_mask.tif":np.zeros((14,14))}
    rasters["anomaly/anomaly_zscore.tif"][coord]=5.25+delta; rasters["anomaly/anomaly_mask.tif"][coord]=1
    for rel,a in rasters.items(): write_raster(root/rel,a+delta if rel.endswith("change_map.tif") else a,crs,transform)
    reports={"anomaly/anomaly_report.json":{"target_date":date,"reference_dates":["2026-01-01"],"shared_valid_pixel_pct":99.3,"valid_patches":194,"anomalous_patches":1,"max_robust_zscore":5.25},"change/change_report.json":{"change_score":.08},"comparison/comparison_report.json":{"prithvi_anomalies":1,"ndvi_anomalies":0,"ndmi_anomalies":1,"common_anomalies":0}}
    for rel,obj in reports.items(): p=root/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(obj))
    np.save(root/"temporal_embeddings.npy",np.zeros((20,14,14,192),dtype=np.float32))

def test_comparator_matching_synthetic_fixture(tmp_path):
    a,b=tmp_path/"ref",tmp_path/"cur"; make_run(a); make_run(b)
    assert load_comparator()(a,b)["passed"]

def test_comparator_fails_changed_values_mask_grid_dates_or_coordinates(tmp_path):
    compare=load_comparator(); ref=tmp_path/"ref"; make_run(ref)
    for name,kwargs in (("values",{"delta":1}), ("crs",{"crs":"EPSG:32630"}), ("date",{"date":"2026-12-12"}), ("coordinates",{"coord":(4,5)})):
        cur=tmp_path/name; make_run(cur,**kwargs); assert not compare(ref,cur)["passed"]
    cur=tmp_path/"mask"; make_run(cur)
    with rasterio.open(cur/"anomaly/anomaly_zscore.tif","r+") as ds: ds.write_mask(np.where(np.indices((14,14))[0]==0,0,255).astype("uint8"))
    assert not compare(ref,cur)["passed"]
