"""HLS S30 acquisition on an automatically zoned, aligned context grid."""
from __future__ import annotations
import json, math
from datetime import date, timedelta
from pathlib import Path
import requests
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
import os
import tempfile
import time
from requests.adapters import HTTPAdapter
import numpy as np
import rasterio
from rasterio.transform import Affine
from rasterio.features import geometry_mask
import shapely
from shapely.geometry import shape, box, mapping
from pyproj import CRS as PyCRS
from pyproj import Transformer

BANDS = ["B2", "B3", "B4", "B8A", "B11", "B12"]
SOURCE = "NASA/HLS/HLSS30/v002"
DATASET_BANDS = BANDS + ["valid"]
NODATA = -9999.0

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
    selection_truncated=eligible_dates>max_count
    if provider_truncated:
        if status!="unavailable": status="partial"
        missing.append("provider_search_truncated")
    if selection_truncated:
        if status!="unavailable": status="partial"
        missing.append("acquisition_selection_truncated")
    return {"plot_id":plot_id,"geometry":geojson,"requested_date_range":{"start":start.isoformat(),"end":end.isoformat(),"end_inclusive":True},"spatial_grid":grid.to_dict(),"collection":SOURCE,"spectral_bands":BANDS,"quality_band":"Fmask","quality_mask":"Fmask.bitwiseAnd(31).eq(0) AND all six spectral band masks.","fmask_bits":{"0":"reserved","1":"cloud","2":"adjacent to cloud/shadow","3":"cloud shadow","4":"snow/ice","5":"water","6-7":"aerosol level"},"aerosol_handling":"Aerosol bits 6-7 are not explicitly filtered by the current bitwiseAnd(31) mask.","minimum_parcel_valid_pixel_pct":parcel_min,"minimum_context_valid_pixel_pct":context_min,"minimum_historical_references":min_refs,"available_scene_count":available,"evaluated_scene_count":len(records),"eligible_scene_count":eligible_scene_count,"selected_scene_count":len(selected),"search_limit":search_limit,"provider_search_truncated":provider_truncated,"acquisition_selection_truncated":selection_truncated,"discovery_exhaustive":not provider_truncated,"selection_policy":"recent_first_one_per_UTC_date; maximize context coverage, then parcel coverage, then lexicographically greatest scene_id","rejected_scenes":rejected,"selected_scenes":selected,"target_date":target["date"] if target else None,"historical_reference_dates":[x["date"] for x in references],"execution_status":status,"missing_data_reasons":missing}

def end_exclusive(day): return (day+timedelta(days=1)).isoformat()

def _discovery_empty(plot_id,start,end,grid,status,reason):
    return {"plot_id":plot_id,"geometry":None,"requested_date_range":{"start":start.isoformat(),"end":end.isoformat(),"end_inclusive":True},"spatial_grid":grid.to_dict(),"collection":SOURCE,"spectral_bands":BANDS,"quality_band":"Fmask","available_scene_count":0,"evaluated_scene_count":0,"eligible_scene_count":0,"selected_scene_count":0,"provider_search_truncated":False,"acquisition_selection_truncated":False,"rejected_scenes":[],"selected_scenes":[],"target_date":None,"historical_reference_dates":[],"minimum_historical_references":8,"execution_status":status,"missing_data_reasons":[reason]}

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
            mask=build_valid_mask(image,ee)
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

def build_valid_mask(image, ee):
    """Prototype HLS validity convention; categorical Fmask stays nearest-neighbor."""
    return image.select("Fmask").bitwiseAnd(31).eq(0).And(
        image.select(BANDS).mask().reduce(ee.Reducer.min())
    ).unmask(0,False).rename("valid")

def _scene_filename(day):
    # Dates are validated ISO calendar dates; no provider-controlled identifier enters a path.
    parsed=date.fromisoformat(day)
    return f"hls_{parsed.isoformat()}.tif"

def _http_session():
    session=requests.Session()
    # Retry policy is centralized in _download_bytes so total attempts are bounded.
    session.mount("https://",HTTPAdapter(max_retries=0)); session.mount("http://",HTTPAdapter(max_retries=0))
    return session

def _download_bytes(http,url,*,timeout=(10,120),max_bytes=64*1024*1024):
    if not isinstance(max_bytes,int) or max_bytes<=0: raise ValueError("invalid_max_response_size")
    last_error=None
    for attempt in range(4):
        response=None
        try:
            response=http.get(url,timeout=timeout,stream=True)
            code=int(response.status_code)
            if code>=500 or code==429:
                if attempt<3: time.sleep(.1*(2**attempt)); continue
                raise RuntimeError(f"http_status_{code}")
            if code>=400: raise RuntimeError(f"http_status_{code}")
            length=response.headers.get("Content-Length")
            if length:
                try: length=int(length)
                except (TypeError,ValueError): raise RuntimeError("invalid_content_length")
                if length<0: raise RuntimeError("invalid_content_length")
                if length>max_bytes: raise RuntimeError("download_too_large")
            chunks=[]; total=0
            iterator=response.iter_content(chunk_size=1024*1024) if hasattr(response,"iter_content") else [response.content]
            for chunk in iterator:
                if not chunk: continue
                total+=len(chunk)
                if total>max_bytes: raise RuntimeError("download_too_large")
                chunks.append(chunk)
            return b"".join(chunks)
        except RuntimeError as exc:
            if str(exc).startswith("http_status_4") or str(exc) in {"download_too_large","invalid_content_length"}: raise
            last_error=exc
            if attempt>=3: raise
            time.sleep(.1*(2**attempt))
        except requests.RequestException as exc:
            last_error=exc
            if attempt>=3: raise RuntimeError("download_network_failure") from exc
            time.sleep(.1*(2**attempt))
        finally:
            close=getattr(response,"close",None)
            if close: close()
    raise RuntimeError("download_network_failure") from last_error

def _write_atomic(path,payload):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".hls-",suffix=".tmp",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f: f.write(payload); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def _validate_geotiff(path,grid,*,expected_bands=DATASET_BANDS,parcel_geojson=None):
    try:
        with rasterio.open(path) as src:
            if src.driver!="GTiff": raise ValueError("invalid_geotiff")
            if src.count!=len(expected_bands): raise ValueError("incorrect_band_count")
            if (src.width,src.height)!=(grid["width"],grid["height"]): raise ValueError("incorrect_dimensions")
            if src.crs is None: raise ValueError("missing_crs")
            if src.crs.to_string()!=grid["crs"]: raise ValueError("incorrect_crs")
            expected=Affine(*grid["affine_transform"][:2],grid["affine_transform"][2],*grid["affine_transform"][3:5],grid["affine_transform"][5])
            if not np.allclose(tuple(src.transform)[:6],tuple(expected)[:6],rtol=0,atol=1e-7): raise ValueError("incorrect_transform")
            b=src.bounds; bounds=grid["bounds"]
            if not np.allclose([b.left,b.bottom,b.right,b.top],bounds,rtol=0,atol=1e-6): raise ValueError("incorrect_bounds")
            data=src.read(out_dtype="float32")
            valid=data[6]
            if not np.isfinite(valid).all() or not np.isin(valid,[0,1]).all(): raise ValueError("nonbinary_valid_mask")
            if not np.isfinite(data[:6,valid==1]).all(): raise ValueError("nonfinite_valid_spectral_values")
            if np.any(data[:6,valid==1]==NODATA): raise ValueError("nodata_in_valid_spectral_values")
            if np.any(data[:6,valid==0]!=NODATA): raise ValueError("incorrect_nodata_values")
            if any(src.descriptions) and tuple(src.descriptions)!=tuple(expected_bands): raise ValueError("incorrect_band_order")
            coverage=float(valid.mean()*100)
            parcel_coverage=None
            if parcel_geojson is not None:
                parcel=validate_geometry(parcel_geojson)
                projected=shapely.transform(parcel,Transformer.from_crs("EPSG:4326",grid["crs"],always_xy=True).transform,interleaved=False)
                parcel_mask=geometry_mask([mapping(projected)],out_shape=(grid["height"],grid["width"]),transform=src.transform,invert=True,all_touched=False)
                parcel_pixels=int(parcel_mask.sum())
                parcel_coverage=float(valid[parcel_mask].mean()*100) if parcel_pixels else None
            profile=src.profile.copy()
        return {"context_valid_pixel_pct":coverage,"parcel_valid_pixel_pct":parcel_coverage,"profile":profile}
    except rasterio.errors.RasterioError as exc: raise ValueError("corrupt_geotiff") from exc

def _validate_discovery_grid(discovery_report):
    """Rebuild and compare the grid (resolution 1e-9 m, affine 1e-7 m, bounds 1e-6 m)."""
    grid=discovery_report.get("spatial_grid") or {}
    required=("crs","affine_transform","ee_crs_transform","bounds","width","height","resolution_m","patch_size","geometry_id","grid_id")
    if any(key not in grid for key in required): raise SpatialInputError("invalid_discovery_grid")
    try:
        geometry=discovery_report.get("geometry")
        validate_geometry(geometry)
        if isinstance(grid["width"],bool) or not isinstance(grid["width"],int) or isinstance(grid["height"],bool) or not isinstance(grid["height"],int): raise ValueError
        if isinstance(grid["patch_size"],bool) or not isinstance(grid["patch_size"],int): raise ValueError
        resolution=float(grid["resolution_m"])
        if not math.isfinite(resolution) or resolution<=0: raise ValueError
        expected=build_spatial_grid(geometry,resolution_m=resolution,width=grid["width"],height=grid["height"],patch_size=grid["patch_size"]).to_dict()
        # CRS aliases are accepted semantically; grid identity and dimensions remain exact.
        if PyCRS.from_user_input(grid["crs"]) != PyCRS.from_user_input(expected["crs"]): raise ValueError
        for key in ("geometry_id","grid_id","width","height","patch_size"):
            if grid[key]!=expected[key]: raise ValueError
        if not math.isclose(float(grid["resolution_m"]),float(expected["resolution_m"]),rel_tol=0,abs_tol=1e-9): raise ValueError
        for key in ("affine_transform","ee_crs_transform"):
            if not np.allclose(np.asarray(grid[key],dtype=float),np.asarray(expected[key],dtype=float),rtol=0,atol=1e-7): raise ValueError
        if not np.allclose(np.asarray(grid["bounds"],dtype=float),np.asarray(expected["bounds"],dtype=float),rtol=0,atol=1e-6): raise ValueError
    except Exception:
        raise SpatialInputError("invalid_discovery_grid")
    return grid

def download_selected_scenes(discovery_report, output_dir, ee_client=None, http_client=None, *, max_bytes=64*1024*1024, quality_tolerance_pct=2.0):
    """Download only report-selected HLS scenes into an empty dataset directory."""
    if not isinstance(discovery_report,dict) or not discovery_report.get("plot_id"): raise SpatialInputError("invalid_discovery_report")
    validate_plot_id(discovery_report["plot_id"])
    if isinstance(max_bytes,bool) or not isinstance(max_bytes,int) or max_bytes<=0: raise SpatialInputError("invalid_max_response_size")
    if isinstance(quality_tolerance_pct,bool) or not isinstance(quality_tolerance_pct,(int,float)) or not math.isfinite(float(quality_tolerance_pct)) or not 0<=float(quality_tolerance_pct)<=100: raise SpatialInputError("invalid_quality_tolerance")
    selected=discovery_report.get("selected_scenes",[]); out=Path(output_dir)
    out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()): raise SpatialInputError("output_directory_must_be_empty")
    grid=_validate_discovery_grid(discovery_report)
    try:
        min_parcel=float(discovery_report.get("minimum_parcel_valid_pixel_pct",90))
        min_context=float(discovery_report.get("minimum_context_valid_pixel_pct",90))
        if not all(math.isfinite(x) and 0<=x<=100 for x in (min_parcel,min_context)): raise ValueError
        needed=discovery_report.get("minimum_historical_references",8)
        if isinstance(needed,bool) or not isinstance(needed,int) or needed<3: raise ValueError
    except (TypeError,ValueError,OverflowError): raise SpatialInputError("invalid_discovery_quality_configuration")
    parsed_days=[]
    for scene in selected:
        try: parsed_days.append(date.fromisoformat(scene.get("date")))
        except (TypeError,ValueError,AttributeError): pass
    if len(set(parsed_days))!=len(parsed_days): raise SpatialInputError("duplicate_selected_dates")
    if not selected: return {"status":"unavailable","downloaded_scenes":[],"failures":[],"missing_data_reasons":["no_selected_scenes"]}
    try: ee=initialize_earth_engine(ee_client)
    except Exception: return {"status":"provider_error","downloaded_scenes":[],"failures":[],"missing_data_reasons":["provider_error"]}
    owns_http=http_client is None; http=http_client or _http_session(); downloaded=[]; failures=[]
    for scene in selected:
        if not isinstance(scene,dict):
            failures.append({"scene_id":None,"date":None,"reason":"invalid_scene_metadata"}); continue
        scene_id=scene.get("scene_id"); day=scene.get("date")
        if not isinstance(scene_id,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}",scene_id) or ".." in scene_id or not day:
            failures.append({"scene_id":None,"date":day,"reason":"invalid_scene_identifier_or_date"}); continue
        filename=None; destination=None
        normalized=None; tmp=None
        try:
            parsed_day=date.fromisoformat(day)
            date_range=discovery_report.get("requested_date_range",{})
            if date_range and not (date.fromisoformat(date_range["start"])<=parsed_day<=date.fromisoformat(date_range["end"])): raise ValueError("scene_outside_requested_date_range")
            for key in ("context_valid_pixel_pct","parcel_valid_pixel_pct"):
                quality=scene.get(key)
                if quality is not None and (not isinstance(quality,(int,float)) or not math.isfinite(float(quality)) or not 0<=float(quality)<=100): raise ValueError("invalid_quality_percentage")
            filename=_scene_filename(day); destination=out/filename
            image=ee.Image(f"{SOURCE}/{scene_id}"); valid=build_valid_mask(image,ee)
            spectral=image.select(BANDS).updateMask(valid).unmask(NODATA,False).toFloat()
            export=spectral.addBands(valid.toFloat()).select(DATASET_BANDS)
            url=export.getDownloadURL({"crs":grid["crs"],"crs_transform":grid["ee_crs_transform"],"dimensions":[grid["width"],grid["height"]],"format":"GEO_TIFF"})
            payload=_download_bytes(http,url,max_bytes=max_bytes)
            # Validate a staging raster before atomic publication.
            fd,tmp=tempfile.mkstemp(prefix=".hls-",suffix=".tif",dir=out); os.close(fd)
            try:
                Path(tmp).write_bytes(payload)
                validation=_validate_geotiff(tmp,grid,parcel_geojson=discovery_report.get("geometry"))
                # Normalize metadata (no reflectance changes) to avoid RGB photometric tags on 7-band data.
                fd,normalized=tempfile.mkstemp(prefix=".hls-",suffix=".tif",dir=out); os.close(fd)
                with rasterio.open(tmp) as src:
                    prof=src.profile.copy(); prof.update(driver="GTiff",count=7,photometric="MINISBLACK",interleave="band",nodata=NODATA)
                    with rasterio.open(normalized,"w",**prof) as dst:
                        for band in range(1,8): dst.write(src.read(band),band); dst.set_band_description(band,DATASET_BANDS[band-1])
                post=_validate_geotiff(normalized,grid,parcel_geojson=discovery_report.get("geometry"))
                pct=post["context_valid_pixel_pct"]; parcel_pct=post["parcel_valid_pixel_pct"]
                expected=scene.get("context_valid_pixel_pct"); expected_parcel=scene.get("parcel_valid_pixel_pct")
                discrepancy=abs(pct-float(expected)) if expected is not None else None
                parcel_discrepancy=abs(parcel_pct-float(expected_parcel)) if parcel_pct is not None and expected_parcel is not None else None
                if discrepancy is not None and discrepancy>quality_tolerance_pct: raise ValueError("download_context_quality_discrepancy")
                if parcel_discrepancy is not None and parcel_discrepancy>quality_tolerance_pct: raise ValueError("download_parcel_quality_discrepancy")
                if parcel_pct is None: raise ValueError("parcel_has_no_grid_pixel_centers")
                if pct<min_context: raise ValueError("context_coverage_below_threshold")
                if parcel_pct<min_parcel: raise ValueError("parcel_coverage_below_threshold")
                os.replace(normalized,destination)
            finally:
                for candidate in (tmp,normalized):
                    if candidate and os.path.exists(candidate): os.unlink(candidate)
            downloaded.append({**scene,"filename":filename,"downloaded_context_valid_pixel_pct":pct,"downloaded_parcel_valid_pixel_pct":parcel_pct,"quality_delta_pct":discrepancy,"downloaded_parcel_quality_delta_pct":parcel_discrepancy,"download_status":"validated"})
        except Exception as exc:
            if destination is not None: destination.unlink(missing_ok=True)
            safe_codes={"http_status_400","http_status_401","http_status_403","http_status_404","http_status_429","http_status_500","http_status_502","http_status_503","http_status_504","download_too_large","invalid_content_length","corrupt_geotiff","incorrect_band_count","incorrect_dimensions","missing_crs","incorrect_crs","incorrect_transform","incorrect_bounds","nonbinary_valid_mask","nonfinite_valid_spectral_values","nodata_in_valid_spectral_values","incorrect_nodata_values","incorrect_band_order","download_context_quality_discrepancy","download_parcel_quality_discrepancy","context_coverage_below_threshold","parcel_coverage_below_threshold","parcel_has_no_grid_pixel_centers","invalid_quality_percentage","scene_outside_requested_date_range"}
            message=str(exc)
            reason=message if message in safe_codes else "invalid_scene_identifier_or_date" if isinstance(exc,(ValueError,TypeError)) and (filename is None) else type(exc).__name__
            failures.append({"scene_id":scene_id,"date":day,"reason":reason})
    if owns_http:
        close=getattr(http,"close",None)
        if close: close()
    target=discovery_report.get("target_date"); target_ok=any(x["date"]==target for x in downloaded)
    refs=[x["date"] for x in downloaded if x["date"]<target] if target else []
    complete=len(downloaded)>=2 and len(refs)>=needed and target_ok and not failures and not discovery_report.get("provider_search_truncated") and not discovery_report.get("acquisition_selection_truncated")
    status="complete" if complete else "partial" if downloaded else "unavailable"
    return {"status":status,"downloaded_scenes":downloaded,"failures":failures,"target_date":target,"requested_target_date":target,"target_downloaded":target_ok,"historical_reference_dates":refs,"change_detection_usable":target_ok and len(downloaded)>=2,"temporal_anomaly_usable":target_ok and len(refs)>=needed,"missing_data_reasons":(["target_acquisition_download_failed"] if target and not target_ok else [])+(["insufficient_successful_acquisitions"] if len(downloaded)<2 else [])+(["insufficient_historical_references"] if len(refs)<needed else [])+(discovery_report.get("missing_data_reasons",[]) if discovery_report.get("provider_search_truncated") or discovery_report.get("acquisition_selection_truncated") else [])}

def prepare_hls_dataset(plot_id,geojson,start_date,end_date,config,output_dir,ee_client=None,http_client=None):
    """Discover then download selected HLS scenes, writing preprocessing-compatible metadata."""
    validate_plot_id(plot_id); start,end=validate_date_range(start_date,end_date)
    discovery=discover_hls(plot_id,geojson,start,end,config,ee_client)
    if discovery.get("execution_status")=="provider_error": return {"discovery":discovery,"download":{"status":"provider_error","downloaded_scenes":[],"failures":[],"missing_data_reasons":["provider_error"]}}
    result=download_selected_scenes(discovery,output_dir,ee_client,http_client,quality_tolerance_pct=float(config.get("quality_tolerance_pct",2)))
    grid=discovery["spatial_grid"]
    meta={"plot_id":plot_id,"source":SOURCE,"start_date":start.isoformat(),"end_date":end.isoformat(),"geometry":geojson,"geometry_id":grid.get("geometry_id"),"grid_id":grid.get("grid_id"),"crs":grid["crs"],"transform":grid["affine_transform"],"bounds":grid["bounds"],"width":grid["width"],"height":grid["height"],"resolution":grid["resolution_m"],"bands":DATASET_BANDS,"reflectance_representation":"no conversion or clipping applied; downstream preprocessor expects physical reflectance; live Earth Engine provider scale has not been independently verified","reflectance_conversion_applied":False,"nodata":NODATA,"available_acquisitions":discovery.get("available_scene_count",0),"eligible_acquisitions":discovery.get("eligible_scene_count",0),"selected_acquisitions":len(discovery.get("selected_scenes",[])),"minimum_historical_references":discovery.get("minimum_historical_references",8),"minimum_parcel_valid_pixel_pct":discovery.get("minimum_parcel_valid_pixel_pct"),"minimum_context_valid_pixel_pct":discovery.get("minimum_context_valid_pixel_pct"),"provider_search_truncated":discovery.get("provider_search_truncated",False),"acquisition_selection_truncated":discovery.get("acquisition_selection_truncated",False),"quality_report":discovery.get("rejected_scenes",[])+discovery.get("selected_scenes",[]),"scenes":sorted(result["downloaded_scenes"],key=lambda s:s["date"]),"download_failures":result["failures"],"target_date":result.get("requested_target_date"),"requested_target_date":result.get("requested_target_date"),"target_downloaded":result.get("target_downloaded",False),"analysis_authorized":bool(result.get("target_downloaded")),"historical_reference_dates":result.get("historical_reference_dates",[]),"change_detection_usable":result.get("change_detection_usable",False),"temporal_anomaly_usable":result.get("temporal_anomaly_usable",False),"status":result["status"],"missing_data_reasons":result["missing_data_reasons"]}
    Path(output_dir).mkdir(parents=True,exist_ok=True)
    payload=json.dumps(meta,allow_nan=False,indent=2).encode()
    _write_atomic(Path(output_dir)/"metadata.json",payload)
    return {"discovery":discovery,"download":result,"metadata":meta}


def acquire(geometry: dict, plot_id: str, start_date: date, end_date: date,
            output_dir: Path, *, min_parcel_valid_pct=90, min_context_valid_pct=90,
            max_acquisitions=20, image_size=224, resolution=30) -> dict:
    """Backward-compatible dataset entry point using shared discovery and grid logic."""
    config={"min_parcel_valid_pct":min_parcel_valid_pct,"min_context_valid_pct":min_context_valid_pct,
            "max_acquisitions":max_acquisitions,"search_limit":max(500,max_acquisitions),
            "min_reference_acquisitions":8,"image_size":image_size,"resolution":resolution,"patch_size":16}
    result=prepare_hls_dataset(plot_id,geometry,start_date,end_date,config,output_dir)
    return result.get("metadata",result)
