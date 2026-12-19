"""HLS S30 acquisition on an automatically zoned, aligned context grid."""
from __future__ import annotations
import json, math
from datetime import date, timedelta
from pathlib import Path
import requests

BANDS = ["B2", "B3", "B4", "B8A", "B11", "B12"]
SOURCE = "NASA/HLS/HLSS30/v002"

def acquire(geometry: dict, plot_id: str, start_date: date, end_date: date,
            output_dir: Path, *, min_parcel_valid_pct=90, min_context_valid_pct=90,
            max_acquisitions=20, image_size=224, resolution=30) -> dict:
    if not plot_id or start_date > end_date or not 1 <= max_acquisitions <= 100:
        raise ValueError("invalid_request")
    try:
        import ee
    except ImportError as exc:
        raise RuntimeError("earth_engine_unavailable") from exc
    from shapely.geometry import shape
    from pyproj import Transformer
    roi_shape = shape(geometry.get("geometry", geometry))
    if roi_shape.geom_type not in {"Polygon", "MultiPolygon"} or not roi_shape.is_valid or roi_shape.is_empty:
        raise ValueError("invalid_geometry")
    ee.Initialize(project=__import__("os").environ["GEE_PROJECT_ID"])
    roi = ee.Geometry(roi_shape.__geo_interface__)
    lon, lat = roi.centroid(1).coordinates().getInfo()
    zone = max(1, min(60, math.floor((lon + 180) / 6) + 1))
    epsg = (32600 if lat >= 0 else 32700) + zone
    crs = f"EPSG:{epsg}"
    x, y = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(lon, lat)
    half = image_size * resolution / 2
    xmin, ymax = math.floor((x-half)/resolution)*resolution, math.ceil((y+half)/resolution)*resolution
    xmax, ymin = xmin + image_size*resolution, ymax - image_size*resolution
    transform = [resolution, 0, xmin, 0, -resolution, ymax]
    context = ee.Geometry.Rectangle([xmin,ymin,xmax,ymax], proj=crs, geodesic=False)
    if not context.contains(roi, 1).getInfo(): raise ValueError("plot_exceeds_context")
    collection = ee.ImageCollection(SOURCE).filterBounds(roi).filterDate(start_date.isoformat(), (end_date+timedelta(days=1)).isoformat())
    count = int(collection.size().getInfo())
    if not count: raise RuntimeError("no_hls_imagery")
    def assess(img):
        spectral=img.select(BANDS); valid=img.select("Fmask").bitwiseAnd(31).eq(0).And(spectral.mask().reduce(ee.Reducer.min())).unmask(0,False)
        parcel=valid.reduceRegion(ee.Reducer.mean(),roi,resolution,crs=crs,crsTransform=transform,maxPixels=1000000).get("constant")
        surrounding=valid.reduceRegion(ee.Reducer.mean(),context,resolution,crs=crs,crsTransform=transform,maxPixels=1000000).get("constant")
        return img.set({"qatra_parcel":parcel,"qatra_context":surrounding})
    evaluated=collection.map(assess)
    rows=evaluated.toList(count).map(lambda img: ee.Dictionary({"id":ee.Image(img).get("system:index"),"date":ee.Image(img).date().format("YYYY-MM-dd"),"parcel":ee.Image(img).get("qatra_parcel"),"context":ee.Image(img).get("qatra_context")})).getInfo()
    quality=[]; daily={}
    for r in rows:
        p=float(r.get("parcel") or 0)*100; c=float(r.get("context") or 0)*100
        ok=p>=min_parcel_valid_pct and c>=min_context_valid_pct
        item={"date":r["date"],"scene_id":r["id"],"parcel_valid_pct":p,"context_valid_pct":c,"eligible":ok}; quality.append(item)
        if ok and (r["date"] not in daily or c>daily[r["date"]]["context_valid_pct"]): daily[r["date"]]=item
    selected=sorted(daily.values(),key=lambda a:a["date"])[-max_acquisitions:]
    if not selected: raise RuntimeError("no_quality_eligible_acquisitions")
    output_dir.mkdir(parents=True,exist_ok=True)
    metadata={"source":SOURCE,"plot_id":plot_id,"geometry":geometry,"start_date":start_date.isoformat(),"end_date":end_date.isoformat(),"crs":crs,"resolution":resolution,"width":image_size,"height":image_size,"bands":BANDS+["valid"],"transform":transform,"bounds":[xmin,ymin,xmax,ymax],"available_acquisitions":count,"eligible_acquisitions":len(daily),"truncated":len(daily)>len(selected),"quality_report":quality,"scenes":[]}
    for s in selected:
        img=ee.Image(f"{SOURCE}/{s['scene_id']}"); mask=img.select("Fmask").bitwiseAnd(31).eq(0).And(img.select(BANDS).mask().reduce(ee.Reducer.min())).unmask(0,False)
        export=img.select(BANDS).updateMask(mask).unmask(-9999,False).toFloat().addBands(mask.toFloat())
        url=export.getDownloadURL({"crs":crs,"crs_transform":transform,"dimensions":[image_size,image_size],"format":"GEO_TIFF"})
        name=f"hls_{s['date']}.tif"; response=requests.get(url,timeout=180); response.raise_for_status(); (output_dir/name).write_bytes(response.content)
        metadata["scenes"].append({**s,"filename":name})
    metadata["status"]="complete" if len(selected)>=2 else "insufficient_acquisitions"
    (output_dir/"metadata.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
    return metadata
