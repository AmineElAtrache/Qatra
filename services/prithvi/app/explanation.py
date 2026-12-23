"""Spectral and temporal evidence for detected anomaly patches."""
import json
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import transform
from pyproj import Transformer
from shapely.geometry import Polygon, shape
from shapely.ops import transform as transform_geometry

BANDS=("Blue","Green","Red","NIR","SWIR1","SWIR2")
LABELS={1:"Classical only",2:"Prithvi only",3:"Both approaches"}

def _patch_intersects_plot(transform, row, column, patch_size, plot_geometry):
    corners = [transform @ (column * patch_size, row * patch_size),
               transform @ ((column + 1) * patch_size, row * patch_size),
               transform @ ((column + 1) * patch_size, (row + 1) * patch_size),
               transform @ (column * patch_size, (row + 1) * patch_size)]
    return bool(Polygon(corners).intersects(plot_geometry))

def _index(a,b):
    den=a+b; ok=np.isfinite(a)&np.isfinite(b)&(a>=0)&(b>=0)&(den>1e-6)
    return np.divide(a-b,den,out=np.full_like(a,np.nan,dtype=np.float32),where=ok)

def generate_anomaly_evidence(data_dir, results_dir):
    data_dir,root=Path(data_dir).resolve(),Path(results_dir).resolve()
    with (data_dir/"metadata.json").open(encoding="utf-8") as f: meta=json.load(f)
    scenes=sorted(meta["scenes"],key=lambda s:s["date"]); dates=[s["date"] for s in scenes]
    required=root/"comparison/anomaly_comparison.tif"
    if not required.is_file(): return {"status":"unavailable","reason":"comparison_artifact_missing"}
    with rasterio.open(required) as src: categories=src.read(1); tx,crs=src.transform,src.crs; profile=src.profile
    paths={k:root/p for k,p in {"pz":"anomaly/anomaly_zscore.tif","nz":"comparison/ndvi_anomaly_zscore.tif","mz":"comparison/ndmi_anomaly_zscore.tif","coverage":"anomaly/patch_valid_coverage.tif","neighborhood":"anomaly/neighborhood_quality.tif"}.items()}
    arrays={}
    for k,p in paths.items():
        if not p.is_file(): return {"status":"unavailable","reason":"evidence_artifact_missing"}
        with rasterio.open(p) as src:
            if src.shape!=categories.shape or src.crs!=crs or src.transform!=tx: return {"status":"unavailable","reason":"evidence_grid_mismatch"}
            arrays[k]=src.read(1,masked=True).filled(np.nan)
    shared=np.load(root/"shared_valid_mask.npy",allow_pickle=False)
    cube=[]
    for scene in scenes:
        p=(data_dir/scene["filename"]).resolve()
        if data_dir not in p.parents: raise ValueError("unsafe_scene_path")
        with rasterio.open(p) as src: cube.append(src.read().astype(np.float32))
    cube=np.stack(cube); patch=int(meta.get("patch_size",16)); reports=[]
    plot_geometry = None
    try:
        source_geometry = meta.get("geometry")
        if source_geometry:
            plot_geometry = transform_geometry(
                Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform,
                shape(source_geometry.get("geometry", source_geometry)),
            )
    except Exception:
        plot_geometry = None
    if shared.shape!=(cube.shape[2],cube.shape[3]) or categories.shape!=(cube.shape[2]//patch,cube.shape[3]//patch): return {"status":"unavailable","reason":"evidence_dimension_mismatch"}
    for row,col in np.argwhere(np.isin(categories,[1,2,3])):
        r,c=int(row),int(col); sl=np.s_[r*patch:(r+1)*patch,c*patch:(c+1)*patch]
        valid=shared[sl]; block=np.where(valid[None,None],cube[:,:,sl[0],sl[1]],np.nan)
        ndvi=_index(block[:,3],block[:,2]); ndmi=_index(block[:,3],block[:,4])
        iv=np.isfinite(ndvi).all(0)&np.isfinite(ndmi).all(0)&valid
        def series(x): return [float(v) if np.isfinite(v) else None for v in np.nanmean(np.where(iv[None],x,np.nan),axis=(1,2))]
        x,y=tx*(c+.5,r+.5); lon,lat=transform(crs,"EPSG:4326",[x],[y])
        def num(v): return float(v) if np.isfinite(v) else None
        patch_intersects_plot = None
        if plot_geometry is not None:
            patch_intersects_plot = _patch_intersects_plot(tx, r, c, patch, plot_geometry)
        reports.append({"row":r,"column":c,"category":LABELS[int(categories[r,c])],"longitude":num(lon[0]),"latitude":num(lat[0]),"patch_intersects_plot":patch_intersects_plot,"prithvi_zscore":num(arrays["pz"][r,c]),"ndvi_zscore":num(arrays["nz"][r,c]),"ndmi_zscore":num(arrays["mz"][r,c]),"valid_pixel_pct":num(arrays["coverage"][r,c]),"neighborhood_quality_pct":num(arrays["neighborhood"][r,c]),"index_valid_pixel_pct":num(iv.mean()*100),"dates":dates,"ndvi_history":series(ndvi),"ndmi_history":series(ndmi),"spectral_history":{b:[num(v) for v in np.nanmean(block[:,i],axis=(1,2))] for i,b in enumerate(BANDS)}})
    out=root/"explanation"; out.mkdir(parents=True,exist_ok=True)
    (out/"anomaly_explanation.json").write_text(json.dumps(reports,allow_nan=False,indent=2),encoding="utf-8")
    return reports
