"""HLS S30 acquisition on an automatically zoned, aligned context grid."""
from __future__ import annotations
import json, math
from datetime import date, timedelta
from pathlib import Path
import requests
from dataclasses import dataclass, asdict
from datetime import datetime
import hashlib
from shapely.geometry import shape, box, mapping
from shapely.ops import transform as transform_geometry
from pyproj import Transformer

BANDS = ["B2", "B3", "B4", "B8A", "B11", "B12"]
SOURCE = "NASA/HLS/HLSS30/v002"

class SpatialInputError(ValueError):
    """Invalid or unsupported geometry, dates, identifier, or context extent."""

@dataclass(frozen=True)
class SpatialGrid:
    crs: str
    affine_transform: tuple[float, float, float, float, float, float]
    ee_crs_transform: tuple[float, float, float, float, float, float]
    bounds: tuple[float, float, float, float]
    context_geometry: dict
    width: int
    height: int
    resolution_m: float
    centroid_lonlat: tuple[float, float]
    centroid_projected: tuple[float, float]
    plot_area_m2: float
    context_area_m2: float
    patch_size: int
    patch_resolution_m: float
    geometry_id: str
    grid_id: str

def validate_plot_id(plot_id: str) -> str:
    if not isinstance(plot_id,str) or not plot_id or len(plot_id)>64 or plot_id in {".",".."} or not all(c.isalnum() or c in "-_" for c in plot_id):
        raise SpatialInputError("invalid_plot_id")
    return plot_id

def validate_date_range(start_date, end_date):
    def parse(v):
        if isinstance(v,datetime): return v.date()
        if isinstance(v,date): return v
        try: return date.fromisoformat(str(v))
        except (TypeError,ValueError) as exc: raise SpatialInputError("invalid_date") from exc
    start,end=parse(start_date),parse(end_date)
    if start>end: raise SpatialInputError("invalid_date_range")
    return start,end

def validate_geometry(geojson):
    if not isinstance(geojson,dict): raise SpatialInputError("invalid_geometry")
    obj=geojson.get("geometry",geojson)
    if not isinstance(obj,dict) or obj.get("type") not in {"Polygon","MultiPolygon"}: raise SpatialInputError("unsupported_geometry_type")
    coords=obj.get("coordinates")
    if not coords: raise SpatialInputError("empty_geometry")
    def scan(value):
        if isinstance(value,(list,tuple)):
            if len(value)>=2 and all(isinstance(x,(int,float)) for x in value[:2]):
                lon,lat=value[:2]
                if not math.isfinite(lon) or not math.isfinite(lat): raise SpatialInputError("nonfinite_coordinate")
                if not -180<=lon<=180 or not -90<=lat<=90: raise SpatialInputError("coordinate_out_of_range")
                return [(float(lon),float(lat))]
            return [point for child in value for point in scan(child)]
        raise SpatialInputError("invalid_coordinates")
    points=scan(coords)
    if not points: raise SpatialInputError("empty_geometry")
    if max(x for x,_ in points)-min(x for x,_ in points)>180 or any(abs(a[0]-b[0])>180 for a,b in zip(points,points[1:])): raise SpatialInputError("antimeridian_unsupported")
    if max(lat for _,lat in points)>=84 or min(lat for _,lat in points)<=-80: raise SpatialInputError("polar_geometry_unsupported")
    try: geom=shape(obj)
    except Exception as exc: raise SpatialInputError("invalid_geometry") from exc
    if geom.is_empty: raise SpatialInputError("empty_geometry")
    if geom.geom_type not in {"Polygon","MultiPolygon"}: raise SpatialInputError("unsupported_geometry_type")
    if not geom.is_valid: raise SpatialInputError("invalid_geometry_topology")
    return geom

def select_utm_crs(longitude: float, latitude: float) -> str:
    if not math.isfinite(longitude) or not math.isfinite(latitude) or not -180<=longitude<=180 or not -80<latitude<84:
        raise SpatialInputError("utm_location_unsupported")
    zone=max(1,min(60,int(math.floor((longitude+180)/6)+1)))
    return f"EPSG:{32600+zone if latitude>=0 else 32700+zone}"

def build_spatial_grid(geojson, *, resolution_m=30, width=224, height=224, patch_size=16) -> SpatialGrid:
    geom=validate_geometry(geojson)
    if any(not isinstance(v,int) or v<=0 for v in (width,height,patch_size)) or not math.isfinite(float(resolution_m)) or resolution_m<=0 or width%patch_size or height%patch_size:
        raise SpatialInputError("invalid_grid_parameters")
    center=geom.centroid; lon,lat=float(center.x),float(center.y); crs=select_utm_crs(lon,lat)
    project=Transformer.from_crs("EPSG:4326",crs,always_xy=True).transform
    projected=transform_geometry(project,geom); cx,cy=project(lon,lat)
    halfx=width*resolution_m/2; halfy=height*resolution_m/2
    xmin,ymin,xmax,ymax=cx-halfx,cy-halfy,cx+halfx,cy+halfy
    context=box(xmin,ymin,xmax,ymax)
    if not context.covers(projected): raise SpatialInputError("unsupported_extent")
    affine=(float(resolution_m),0.0,float(xmin),0.0,-float(resolution_m),float(ymax))
    geometry_id=hashlib.sha256(geom.wkb).hexdigest()[:16]
    gid=hashlib.sha256(json.dumps([geometry_id,crs,affine,width,height,patch_size],separators=(",",":")).encode()).hexdigest()[:16]
    inverse=Transformer.from_crs(crs,"EPSG:4326",always_xy=True).transform
    return SpatialGrid(crs,affine,affine,(xmin,ymin,xmax,ymax),mapping(transform_geometry(inverse,context)),width,height,float(resolution_m),(lon,lat),(float(cx),float(cy)),float(projected.area),float(context.area),patch_size,float(resolution_m*patch_size),geometry_id,gid)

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
