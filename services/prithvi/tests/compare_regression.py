"""Compare two completed AGRI-001 runs: metrics and georeferenced raster outputs."""
import argparse,json,math
from pathlib import Path
import numpy as np
import rasterio

def compare(reference,current,rtol=1e-5,atol=1e-6):
    ref,cur=Path(reference),Path(current); checks=[]
    pairs=[("anomaly/anomaly_zscore.tif","anomaly/anomaly_zscore.tif"),("comparison/ndmi_anomaly_zscore.tif","comparison/ndmi_anomaly_zscore.tif"),("comparison/anomaly_comparison.tif","comparison/anomaly_comparison.tif"),("change/prithvi_change_map.tif","change/prithvi_change_map.tif")]
    for a,b in pairs:
        with rasterio.open(ref/a) as x,rasterio.open(cur/b) as y:
            xa,ya=x.read(1),y.read(1); xm,ym=x.dataset_mask()==0,y.dataset_mask()==0
            grid=x.crs==y.crs and x.transform==y.transform and x.width==y.width and x.height==y.height
            checks.append({"raster":a,"values_match":bool(np.allclose(xa,ya,rtol=rtol,atol=atol,equal_nan=True)),"grid_match":bool(grid),"mask_match":bool(np.array_equal(xm,ym)),"crs":str(y.crs),"transform":list(y.transform),"shape":list(ya.shape)})
    with (ref/"anomaly/anomaly_report.json").open() as f: ar=json.load(f)
    with (cur/"anomaly/anomaly_report.json").open() as f: ac=json.load(f)
    with (ref/"change/change_report.json").open() as f: cr=json.load(f)
    with (cur/"change/change_report.json").open() as f: cc=json.load(f)
    with (ref/"comparison/comparison_report.json").open() as f: xr=json.load(f)
    with (cur/"comparison/comparison_report.json").open() as f: xc=json.load(f)
    metrics={}
    for name,a,b in (("shared_valid_pixel_pct",ar,ac),("valid_patches",ar,ac),("anomalous_patches",ar,ac),("max_robust_zscore",ar,ac),("change_score",cr,cc),("prithvi_anomalies",xr,xc),("ndvi_anomalies",xr,xc),("ndmi_anomalies",xr,xc),("common_anomalies",xr,xc)):
        if a.get(name) is not None and b.get(name) is not None:
            metrics[name]={"reference":a[name],"current":b[name],"match":bool(np.isclose(a[name],b[name],rtol=rtol,atol=atol))}
    shape=list(np.load(cur/"temporal_embeddings.npy",mmap_mode="r").shape)
    checks.append({"target_date_match":ac.get("target_date")==ar.get("target_date"),"reference_dates_match":ac.get("reference_dates")==ar.get("reference_dates")})
    with rasterio.open(ref/"anomaly/anomaly_mask.tif") as src: expected_coords=[list(map(int,p)) for p in np.argwhere(src.read(1)==1)]
    with rasterio.open(cur/"anomaly/anomaly_mask.tif") as src: coords=[list(map(int,p)) for p in np.argwhere(src.read(1)==1)]
    checks.append({"prithvi_anomaly_coordinates_match":coords==expected_coords,"reference_coordinates":expected_coords,"current_coordinates":coords,"embedding_shape_match":shape==[20,14,14,192],"embedding_shape":shape})
    passed=all(x.get("values_match",True) and x.get("grid_match",True) and x.get("mask_match",True) and x.get("target_date_match",True) and x.get("reference_dates_match",True) and x.get("prithvi_anomaly_coordinates_match",True) and x.get("embedding_shape_match",True) for x in checks) and all(x["match"] for x in metrics.values())
    return {"raster_checks":checks,"metrics":metrics,"embedding_shape":shape,"passed":passed}
if __name__=="__main__":
    p=argparse.ArgumentParser(); p.add_argument("reference"); p.add_argument("current"); a=p.parse_args(); result=compare(a.reference,a.current); print(json.dumps(result,indent=2)); raise SystemExit(0 if result["passed"] else 1)
