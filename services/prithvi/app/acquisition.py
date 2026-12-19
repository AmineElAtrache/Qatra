"""HLS S30 acquisition on an automatically zoned, aligned context grid."""
from __future__ import annotations
import json, math
from datetime import date, timedelta
from pathlib import Path
import requests
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import shapely
from shapely.geometry import shape, box, mapping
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

    def to_dict(self):
        return {k:(list(v) if isinstance(v,tuple) else v) for k,v in self.__dict__.items()}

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
    projected=shapely.transform(geom,project,interleaved=False); cx,cy=project(lon,lat)
    halfx=width*resolution_m/2; halfy=height*resolution_m/2
    xmin,ymin,xmax,ymax=cx-halfx,cy-halfy,cx+halfx,cy+halfy
    context=box(xmin,ymin,xmax,ymax)
    if not context.covers(projected): raise SpatialInputError("unsupported_extent")
    affine=(float(resolution_m),0.0,float(xmin),0.0,-float(resolution_m),float(ymax))
    geometry_id=hashlib.sha256(geom.wkb).hexdigest()[:16]
    gid=hashlib.sha256(json.dumps([geometry_id,crs,affine,width,height,patch_size],separators=(",",":")).encode()).hexdigest()[:16]
    inverse=Transformer.from_crs(crs,"EPSG:4326",always_xy=True).transform
    return SpatialGrid(crs,affine,affine,(xmin,ymin,xmax,ymax),mapping(shapely.transform(context,inverse,interleaved=False)),width,height,float(resolution_m),(lon,lat),(float(cx),float(cy)),float(projected.area),float(context.area),patch_size,float(resolution_m*patch_size),geometry_id,gid)

def initialize_earth_engine(client=None, *, project_id=None):
    """Initialize non-interactively, or return an injected provider for tests."""
    if client is not None: return client
    import os
    project_id=project_id or os.environ.get("GEE_PROJECT_ID")
    if not project_id: raise RuntimeError("earth_engine_project_not_configured")
    try: import ee
    except ImportError as exc: raise RuntimeError("earth_engine_dependency_unavailable") from exc
    try:
        # Initialize is non-interactive and preserves the SDK's configured
        # credential chain; repeated calls reuse the process session.
        ee.Initialize(project=project_id)
        return ee
    except Exception as exc: raise RuntimeError("earth_engine_initialization_failed") from exc

def discover_hls(plot_id, geojson, start_date, end_date, config, ee_client=None):
    """Discover/assess HLS S30 scenes. Injected clients implement ``discover``.

    Returns a JSON-compatible report; this phase does not download imagery.
    """
    plot_id=validate_plot_id(plot_id); start,end=validate_date_range(start_date,end_date)
    grid=build_spatial_grid(geojson,resolution_m=float(config.get("resolution",30)),width=int(config.get("image_size",224)),height=int(config.get("image_size",224)),patch_size=int(config.get("patch_size",16)))
    parcel_min=float(config.get("min_parcel_valid_pct",90)); context_min=float(config.get("min_context_valid_pct",90))
    max_count=int(config.get("max_acquisitions",20)); search_limit=int(config.get("search_limit",500)); min_refs=int(config.get("min_reference_acquisitions",8))
    if not (0<parcel_min<=100 and 0<context_min<=100 and 1<=max_count<=100 and max_count<=search_limit<=2000 and min_refs>=3): raise SpatialInputError("invalid_discovery_configuration")
    try:
        client=initialize_earth_engine(ee_client)
        if hasattr(client,"discover"):
            response=client.discover(context_geometry=grid.context_geometry,grid=grid.to_dict(),start_date=start,end_date=end_exclusive(end),source=SOURCE,bands=BANDS+ ["Fmask"],limit=search_limit)
            records=list(response.get("scenes",[])); available=int(response.get("available_scene_count",len(records))); truncated=bool(response.get("search_truncated",available>len(records)))
        else:
            records,available,truncated=_discover_ee(client,grid,geojson,start,end,search_limit)
    except SpatialInputError: raise
    except RuntimeError as exc:
        return _discovery_empty(plot_id,start,end,grid,"provider_error",str(exc))
    except Exception as exc:
        return _discovery_empty(plot_id,start,end,grid,"provider_error",type(exc).__name__)
    provider_truncated=bool(truncated and available>len(records))
    normalized=[]; rejected=[]
    for row in records:
        reason=None; timestamp=None
        try:
            day=str(row["date"]); date.fromisoformat(day)
            if not row.get("scene_id") or not isinstance(row.get("scene_id"),str): reason="missing_scene_identifier"
            elif not start.isoformat()<=day<=end.isoformat(): reason="outside_requested_date_range"
            timestamp=row.get("timestamp_utc")
            if timestamp is not None:
                parsed=datetime.fromisoformat(str(timestamp).replace("Z","+00:00"))
                if parsed.tzinfo is None: reason=reason or "invalid_scene_metadata"
                else: timestamp=parsed.astimezone(timezone.utc).isoformat()
            else: reason=reason or "invalid_scene_metadata"
            bands=set(row.get("bands",BANDS+["Fmask"]))
            missing=[b for b in BANDS+["Fmask"] if b not in bands]
            if missing and reason is None: reason="missing_required_bands"
            p=row.get("parcel_valid_pixel_pct"); c=row.get("context_valid_pixel_pct")
            if reason is None:
                if p is None: reason="parcel_has_no_grid_pixel_centers"
                elif c is None: reason="context_quality_unavailable"
                elif not math.isfinite(float(p)) or not math.isfinite(float(c)) or not 0<=float(p)<=100 or not 0<=float(c)<=100: reason="invalid_quality_percentage"
                elif float(p)<parcel_min: reason="parcel_coverage_below_threshold"
                elif float(c)<context_min: reason="context_coverage_below_threshold"
        except Exception: reason="invalid_scene_metadata"
        p=row.get("parcel_valid_pixel_pct"); c=row.get("context_valid_pixel_pct")
        p=float(p) if isinstance(p,(int,float)) and math.isfinite(float(p)) else None
        c=float(c) if isinstance(c,(int,float)) and math.isfinite(float(c)) else None
        item={"date":row.get("date"),"timestamp_utc":timestamp,"scene_id":row.get("scene_id"),"source":SOURCE,"properties":row.get("properties",{}),"bands":row.get("bands",[]),"parcel_valid_pixel_pct":p,"context_valid_pixel_pct":c,"quality_eligible":reason is None,"selected":False}
        if reason: item["rejection_reason"]=reason; rejected.append(item)
        else: normalized.append(item)
    # One per UTC date: highest context coverage, then parcel coverage, then lexical scene ID.
    by_date={}
    for item in normalized:
        key=item["date"]; score=(float(item["context_valid_pixel_pct"]),float(item["parcel_valid_pixel_pct"]),str(item["scene_id"] or ""))
        if key not in by_date or score>by_date[key][0]: by_date[key]=(score,item)
    ranked=[v[1] for v in sorted(by_date.values(),key=lambda x:(x[1]["date"],x[1]["scene_id"] or ""),reverse=True)]
    eligible_scene_count=len(normalized); eligible_dates=len(ranked); selected=list(reversed(ranked[:max_count])); truncated=truncated or eligible_dates>max_count
    selected_ids={x["scene_id"] for x in selected}
    selected=[{**x,"selected":True} for x in selected]
    for item in normalized:
        if item["scene_id"] not in selected_ids:
            item={**item,"selected":False,"selection_rejection_reason":"superseded_or_outside_recent_limit"}; rejected.append(item)
    references=selected[:-1] if selected else []; target=selected[-1] if selected else None
    if not records: status="unavailable"; missing=["no_scenes_found"]
    elif not normalized: status="unavailable"; missing=["no_eligible_scenes"]
    elif len(selected)<2: status="unavailable"; missing=["insufficient_acquisitions"]
    elif len(references)<min_refs: status="partial"; missing=["insufficient_historical_references"]
    else: status="complete"; missing=[]
    return {"plot_id":plot_id,"requested_date_range":{"start":start.isoformat(),"end":end.isoformat(),"end_inclusive":True},"spatial_grid":grid.to_dict(),"collection":SOURCE,"spectral_bands":BANDS,"quality_band":"Fmask","quality_mask":"Fmask.bitwiseAnd(31).eq(0) AND all six spectral band masks.","fmask_bits":{"0":"reserved","1":"cloud","2":"adjacent to cloud/shadow","3":"cloud shadow","4":"snow/ice","5":"water","6-7":"aerosol level"},"aerosol_handling":"Aerosol bits 6-7 are not explicitly filtered by the current bitwiseAnd(31) mask.","available_scene_count":available,"evaluated_scene_count":len(records),"eligible_scene_count":eligible_scene_count,"selected_scene_count":len(selected),"search_limit":search_limit,"provider_search_truncated":provider_truncated,"acquisition_selection_truncated":eligible_dates>max_count,"discovery_exhaustive":not provider_truncated,"selection_policy":"recent_first_one_per_UTC_date; maximize context coverage, then parcel coverage, then lexicographically greatest scene_id","rejected_scenes":rejected,"selected_scenes":selected,"target_date":target["date"] if target else None,"historical_reference_dates":[x["date"] for x in references],"execution_status":status,"missing_data_reasons":missing}

def end_exclusive(day): return (day+timedelta(days=1)).isoformat()

def _discovery_empty(plot_id,start,end,grid,status,reason):
    return {"plot_id":plot_id,"requested_date_range":{"start":start.isoformat(),"end":end.isoformat(),"end_inclusive":True},"spatial_grid":grid.to_dict(),"collection":SOURCE,"spectral_bands":BANDS,"quality_band":"Fmask","available_scene_count":0,"evaluated_scene_count":0,"eligible_scene_count":0,"selected_scene_count":0,"search_truncated":False,"rejected_scenes":[],"selected_scenes":[],"target_date":None,"historical_reference_dates":[],"execution_status":status,"missing_data_reasons":[reason]}

def _discover_ee(ee,grid,geojson,start,end,limit):
    parcel_geometry=ee.Geometry(validate_geometry(geojson).__geo_interface__)
    context=ee.Geometry.Rectangle(list(grid.bounds),proj=grid.crs,geodesic=False)
    col=ee.ImageCollection(SOURCE).filterBounds(context).filterDate(start.isoformat(),end_exclusive(end)).sort("system:index").sort("system:time_start",False)
    available=int(col.size().getInfo()); limited=col.limit(limit)
    def summarize(image):
        image=ee.Image(image); names=image.bandNames(); required=ee.List(BANDS+["Fmask"])
        missing=required.removeAll(names)
        base={"scene_id":image.get("system:index"),"timestamp":image.get("system:time_start"),"date":image.date().format("YYYY-MM-dd"),"bands":names,"missing":missing}
        def summarize(_):
            # Fmask bits 0-4 invalidate; water bit 5 alone remains usable.
            mask=image.select("Fmask").bitwiseAnd(31).eq(0).And(image.select(BANDS).mask().reduce(ee.Reducer.min())).unmask(0,False).rename("valid")
            reducer=ee.Reducer.mean().unweighted()
            parcel=mask.reduceRegion(reducer,parcel_geometry,crs=grid.crs,crsTransform=list(grid.ee_crs_transform),maxPixels=1000000).get("valid")
            context_pct=mask.reduceRegion(reducer,context,crs=grid.crs,crsTransform=list(grid.ee_crs_transform),maxPixels=1000000).get("valid")
            return ee.Feature(None,ee.Dictionary(base).combine({"parcel":parcel,"context":context_pct}))
        def absent(_): return ee.Feature(None,ee.Dictionary(base).combine({"parcel":None,"context":None}))
        return ee.Feature(ee.Algorithms.If(missing.size().gt(0),absent(None),summarize(None)))
    features=limited.map(summarize).getInfo().get("features",[]); rows=[]
    for f in features:
        p=f.get("properties",{}); ts=p.get("timestamp"); rows.append({"scene_id":p.get("scene_id"),"date":p.get("date"),"timestamp_utc":datetime.fromtimestamp(ts/1000,timezone.utc).isoformat() if ts is not None else None,"bands":p.get("bands",[]),"parcel_valid_pixel_pct":None if p.get("parcel") is None else float(p["parcel"])*100,"context_valid_pixel_pct":None if p.get("context") is None else float(p["context"])*100,"properties":{"missing_bands":p.get("missing",[])}})
    return rows,available,available>len(rows)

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
