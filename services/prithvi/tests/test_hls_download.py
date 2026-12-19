import io
import json
import numpy as np
import pytest
import rasterio
from rasterio.transform import Affine
from app import acquisition as acq

POLY={"type":"Polygon","coordinates":[[[-5.98,34.27],[-5.975,34.27],[-5.975,34.275],[-5.98,34.275],[-5.98,34.27]]]}

def discovery(tmp_path):
    grid=acq.build_spatial_grid(POLY).to_dict()
    return {"plot_id":"MA-1","geometry":POLY,"spatial_grid":grid,"selected_scenes":[{"scene_id":"tile-a_20260101","date":"2026-01-01","timestamp_utc":"2026-01-01T10:00:00+00:00","context_valid_pixel_pct":100,"parcel_valid_pixel_pct":100}],"target_date":"2026-01-01","minimum_historical_references":8,"minimum_parcel_valid_pixel_pct":90,"minimum_context_valid_pixel_pct":90}

def tif_bytes(grid, *, count=7, crs=None, transform=None, binary=True, descriptions=True, value=0.25, valid_nodata=False, invalid_nodata=False, nan_valid=False, width=None, height=None, invalid_rows=0):
    buf=io.BytesIO(); h=height or grid["height"]; w=width or grid["width"]
    arr=np.full((count,h,w),value,dtype=np.float32)
    if count>=7:
        arr[6]=1 if binary else 2
        if invalid_nodata: arr[6,0,0]=0
        if invalid_rows:
            arr[6,-invalid_rows:,:]=0
            arr[:6,-invalid_rows:,:]=acq.NODATA
    if valid_nodata: arr[0,0,0]=acq.NODATA
    if nan_valid: arr[0,0,0]=np.nan
    with rasterio.open(buf,"w",driver="GTiff",height=h,width=w,count=count,dtype="float32",crs=crs or grid["crs"],transform=transform or Affine(*grid["affine_transform"]),nodata=acq.NODATA,photometric="MINISBLACK") as dst:
        for i in range(count):
            dst.write(arr[i],i+1)
            if descriptions and i<len(acq.DATASET_BANDS): dst.set_band_description(i+1,acq.DATASET_BANDS[i])
    return buf.getvalue()

class FakeImage:
    def select(self,*a): return self
    def bitwiseAnd(self,*a): return self
    def eq(self,*a): return self
    def And(self,*a): return self
    def unmask(self,*a): return self
    def rename(self,*a): return self
    def mask(self): return self
    def reduce(self,*a): return self
    def updateMask(self,*a): return self
    def toFloat(self): return self
    def addBands(self,*a): return self
    def getDownloadURL(self,*a): return "https://signed.invalid/secret"
class FakeEE:
    Reducer=type("R",(),{"min":staticmethod(lambda:None)})
    Image=staticmethod(lambda *a:FakeImage())
class Response:
    status_code=200; headers={}
    def __init__(self,data): self.data=data
    def iter_content(self,chunk_size): yield self.data
    def close(self): pass
class HTTP:
    def __init__(self,data): self.data=data; self.calls=[]
    def get(self,url,**kwargs): self.calls.append((url,kwargs)); return Response(self.data)

def test_download_selected_scene_writes_preprocessing_compatible_raster(tmp_path,monkeypatch):
    report=discovery(tmp_path); payload=tif_bytes(report["spatial_grid"]); http=HTTP(payload)
    monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee: image)
    result=acq.download_selected_scenes(report,tmp_path/"out",FakeEE(),http)
    assert result["downloaded_scenes"], result["failures"]
    assert result["downloaded_scenes"][0]["filename"]=="hls_2026-01-01.tif"
    assert http.calls[0][1]["timeout"]==(10,120)
    with rasterio.open(tmp_path/"out/hls_2026-01-01.tif") as src:
        assert src.count==7 and src.descriptions==tuple(acq.DATASET_BANDS)
        assert src.read(1)[0,0]==pytest.approx(0.25) and set(np.unique(src.read(7)))=={1}
    assert result["downloaded_scenes"][0]["downloaded_context_valid_pixel_pct"]==100
    assert result["downloaded_scenes"][0]["downloaded_parcel_valid_pixel_pct"]==100

@pytest.mark.parametrize("payload,reason",[(b"not a tiff","corrupt_geotiff"),(None,"http_status_500")])
def test_corrupt_or_http_failed_download_does_not_publish_scene(tmp_path,monkeypatch,payload,reason):
    report=discovery(tmp_path); monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    class BadHTTP:
        def get(self,url,**kwargs):
            if payload is None:
                r=Response(b""); r.status_code=500; return r
            return Response(payload)
    result=acq.download_selected_scenes(report,tmp_path/"out",FakeEE(),BadHTTP())
    assert not result["downloaded_scenes"], result["failures"]
    assert not result["downloaded_scenes"] and result["failures"][0]["reason"]==reason
    assert not list((tmp_path/"out").glob("*.tif"))

def test_unsafe_scene_identifier_rejected(tmp_path):
    report=discovery(tmp_path); report["selected_scenes"][0]["scene_id"]="../escape"
    result=acq.download_selected_scenes(report,tmp_path/"out",FakeEE(),HTTP(b""))
    assert result["failures"][0]["reason"]=="invalid_scene_identifier_or_date"

def test_empty_selection_is_explicit_and_does_not_initialize_provider(tmp_path):
    report=discovery(tmp_path); report["selected_scenes"]=[]
    result=acq.download_selected_scenes(report,tmp_path/"out")
    assert result["status"]=="unavailable" and result["missing_data_reasons"]==["no_selected_scenes"]

def test_physical_reflectance_normalizes_with_existing_preprocessor(tmp_path,monkeypatch):
    report=discovery(tmp_path); monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    out=tmp_path/"normalized"; result=acq.download_selected_scenes(report,out,FakeEE(),HTTP(tif_bytes(report["spatial_grid"])))
    cfg=tmp_path/"prithvi_config.json"
    cfg.write_text(json.dumps({"pretrained_cfg":{"img_size":224,"patch_size":[16,16],"in_chans":6,"mean":[5000]*6,"std":[2500]*6}}))
    from app.preprocessing import HLSPreprocessor
    pre=HLSPreprocessor(cfg)
    image,mask,_=pre.load_image(out/result["downloaded_scenes"][0]["filename"])
    tensor=pre.normalize(image,mask)
    assert tensor[0,0,0,0,0].item()==pytest.approx((0.25-0.5)/0.25)

def test_metadata_contract_loads_history_without_reflectance_conversion(tmp_path):
    from app.preprocessing import HLSPreprocessor
    cfg=tmp_path/"prithvi_config.json"
    cfg.write_text(json.dumps({"pretrained_cfg":{"img_size":224,"patch_size":[16,16],"in_chans":6,"mean":[5000]*6,"std":[2500]*6}}))
    grid=acq.build_spatial_grid(POLY).to_dict(); scenes=[]
    for day in ("2026-01-01","2026-01-02"):
        filename=f"hls_{day}.tif"; (tmp_path/filename).write_bytes(tif_bytes(grid))
        scenes.append({"date":day,"filename":filename,"scene_id":"tile."+day})
    metadata={"plot_id":"MA-1","bands":acq.DATASET_BANDS,"scenes":scenes,"target_date":"2026-01-02","historical_reference_dates":["2026-01-01"]}
    (tmp_path/"metadata.json").write_text(json.dumps(metadata))
    history=HLSPreprocessor(cfg).load_history(tmp_path)
    assert history["dates"]==["2026-01-01","2026-01-02"]
    assert history["images"][0][0,0,0]==pytest.approx(0.25)

@pytest.mark.parametrize("mutate,reason",[
    (lambda g:{**g,"crs":"EPSG:32629" if g["crs"]!="EPSG:32629" else "EPSG:32630"},"incorrect_crs"),
    (lambda g:{**g,"affine_transform":[30,0,0,0,-30,0]},"incorrect_transform"),
    (lambda g:{**g,"width":223},"incorrect_dimensions"),
])
def test_grid_contract_rejected_before_provider(tmp_path,mutate,reason):
    report=discovery(tmp_path)
    assert report["spatial_grid"]["crs"]=="EPSG:32630"
    altered=mutate(report["spatial_grid"])
    if reason=="incorrect_crs": assert altered["crs"]!=report["spatial_grid"]["crs"]
    report["spatial_grid"]=altered
    initialized=[]
    monkeypatch=pytest.MonkeyPatch()
    monkeypatch.setattr(acq,"initialize_earth_engine",lambda *a,**k:initialized.append(True))
    http=HTTP(b"")
    try:
        with pytest.raises(acq.SpatialInputError,match="invalid_discovery_grid"):
            acq.download_selected_scenes(report,tmp_path/"bad",FakeEE(),http)
    finally:
        monkeypatch.undo()
    assert initialized==[] and http.calls==[]

def test_unmodified_discovery_grid_is_valid_before_download(tmp_path,monkeypatch):
    report=discovery(tmp_path); initialized=[]
    monkeypatch.setattr(acq,"initialize_earth_engine",lambda *a,**k:initialized.append(True))
    report["selected_scenes"]=[]
    result=acq.download_selected_scenes(report,tmp_path/"valid-grid")
    assert result["status"]=="unavailable" and initialized==[]

@pytest.mark.parametrize("mutation",["geometry_id","grid_id","geometry"])
def test_grid_identity_and_geometry_mismatch_rejected_before_provider(tmp_path,monkeypatch,mutation):
    report=discovery(tmp_path)
    if mutation=="geometry_id": report["spatial_grid"]["geometry_id"]="tampered"
    elif mutation=="grid_id": report["spatial_grid"]["grid_id"]="tampered"
    else:
        report["geometry"]={"type":"Polygon","coordinates":[[[-5.979,34.27],[-5.974,34.27],[-5.974,34.275],[-5.979,34.275],[-5.979,34.27]]]}
    initialized=[]
    monkeypatch.setattr(acq,"initialize_earth_engine",lambda *a,**k:initialized.append(True))
    http=HTTP(b"")
    with pytest.raises(acq.SpatialInputError,match="invalid_discovery_grid"):
        acq.download_selected_scenes(report,tmp_path/("tampered-"+mutation),FakeEE(),http)
    assert initialized==[] and http.calls==[]

def test_duplicate_selected_dates_rejected(tmp_path):
    report=discovery(tmp_path); report["selected_scenes"].append({**report["selected_scenes"][0],"scene_id":"tile-b"})
    with pytest.raises(acq.SpatialInputError,match="duplicate_selected_dates"):
        acq.download_selected_scenes(report,tmp_path/"duplicates",FakeEE(),HTTP(b""))

def test_invalid_quality_limits_and_nonempty_output_rejected(tmp_path):
    report=discovery(tmp_path)
    with pytest.raises(acq.SpatialInputError,match="invalid_quality_tolerance"):
        acq.download_selected_scenes(report,tmp_path/"out",FakeEE(),HTTP(b""),quality_tolerance_pct=float("nan"))
    occupied=tmp_path/"occupied"; occupied.mkdir(); (occupied/"keep").write_text("x")
    with pytest.raises(acq.SpatialInputError,match="output_directory_must_be_empty"):
        acq.download_selected_scenes(report,occupied,FakeEE(),HTTP(b""))

def test_nodata_sentinel_in_valid_pixel_is_rejected(tmp_path):
    report=discovery(tmp_path); path=tmp_path/"nodata.tif"
    path.write_bytes(tif_bytes(report["spatial_grid"],valid_nodata=True))
    with pytest.raises(ValueError,match="nodata_in_valid_spectral_values"):
        acq._validate_geotiff(path,report["spatial_grid"],parcel_geojson=POLY)

@pytest.mark.parametrize("kwargs,reason",[
    ({"crs":"EPSG:32629"},"incorrect_crs"),
    ({"transform":Affine(30,0,1,0,-30,0)},"incorrect_transform"),
    ({"width":223},"incorrect_dimensions"),
    ({"count":6},"incorrect_band_count"),
    ({"binary":False},"nonbinary_valid_mask"),
    ({"nan_valid":True},"nonfinite_valid_spectral_values"),
    ({"invalid_nodata":True},"incorrect_nodata_values"),
])
def test_raster_validation_rejects_invalid_contract(tmp_path,kwargs,reason):
    report=discovery(tmp_path); path=tmp_path/"bad-raster.tif"
    path.write_bytes(tif_bytes(report["spatial_grid"],**kwargs))
    with pytest.raises(ValueError,match=reason): acq._validate_geotiff(path,report["spatial_grid"],parcel_geojson=POLY)

def test_missing_crs_is_rejected_explicitly(tmp_path):
    report=discovery(tmp_path); path=tmp_path/"no-crs.tif"; grid=report["spatial_grid"]
    arr=np.full((7,grid["height"],grid["width"]),0.25,dtype=np.float32); arr[6]=1
    with rasterio.open(path,"w",driver="GTiff",height=grid["height"],width=grid["width"],count=7,dtype="float32",transform=Affine(*grid["affine_transform"]),nodata=acq.NODATA) as dst:
        dst.write(arr)
    with pytest.raises(ValueError,match="missing_crs"): acq._validate_geotiff(path,grid)

def test_wrong_band_descriptions_are_rejected(tmp_path):
    report=discovery(tmp_path); path=tmp_path/"bands.tif"; grid=report["spatial_grid"]
    path.write_bytes(tif_bytes(grid,descriptions=False))
    with rasterio.open(path,"r+") as dst: dst.set_band_description(1,"B3")
    with pytest.raises(ValueError,match="incorrect_band_order"): acq._validate_geotiff(path,grid)

def test_permanent_http_error_not_retried_and_transient_is_bounded(monkeypatch):
    class StatusHTTP:
        def __init__(self,codes): self.codes=iter(codes); self.calls=0
        def get(self,*a,**k):
            self.calls+=1; r=Response(b"ok"); r.status_code=next(self.codes); return r
    permanent=StatusHTTP([404,200])
    with pytest.raises(RuntimeError,match="http_status_404"): acq._download_bytes(permanent,"https://signed.invalid/x")
    assert permanent.calls==1
    transient=StatusHTTP([500,502,503,504])
    with pytest.raises(RuntimeError,match="http_status_504"): acq._download_bytes(transient,"https://signed.invalid/x")
    assert transient.calls==4

def test_interrupted_response_retries_with_a_bound():
    import requests
    class InterruptedHTTP:
        def __init__(self): self.calls=0
        def get(self,*args,**kwargs):
            self.calls+=1
            if self.calls<3:
                class Broken(Response):
                    def iter_content(self,chunk_size): raise requests.ConnectionError("connection interrupted")
                return Broken(b"")
            return Response(b"finished")
    client=InterruptedHTTP()
    assert acq._download_bytes(client,"https://signed.invalid/x")==b"finished"
    assert client.calls==3

def test_oversized_content_length_rejected_without_reading():
    class Large(Response):
        headers={"Content-Length":"999"}
        def iter_content(self,chunk_size): raise AssertionError("body should not be read")
    class Client:
        def get(self,*args,**kwargs): return Large(b"")
    with pytest.raises(RuntimeError,match="download_too_large"):
        acq._download_bytes(Client(),"https://signed.invalid/x",max_bytes=10)

def test_oversize_response_and_temp_cleanup(tmp_path,monkeypatch):
    report=discovery(tmp_path); monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    result=acq.download_selected_scenes(report,tmp_path/"oversize",FakeEE(),HTTP(tif_bytes(report["spatial_grid"])),max_bytes=64)
    assert result["failures"][0]["reason"]=="download_too_large"
    assert not list((tmp_path/"oversize").glob(".*.tmp")) and not list((tmp_path/"oversize").glob(".*.tif"))

def test_quality_failure_precedes_publication_and_internal_session_closes(tmp_path,monkeypatch):
    report=discovery(tmp_path); monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    http=HTTP(tif_bytes(report["spatial_grid"],value=0.25)); http.closed=False
    def close(): http.closed=True
    http.close=close
    monkeypatch.setattr(acq,"_http_session",lambda:http)
    report["selected_scenes"][0]["context_valid_pixel_pct"]=50
    out=tmp_path/"quality"
    result=acq.download_selected_scenes(report,out,FakeEE())
    assert result["failures"][0]["reason"]=="download_context_quality_discrepancy"
    assert not list(out.glob("*.tif")) and http.closed

def test_download_quality_threshold_checked_before_publication(tmp_path,monkeypatch):
    report=discovery(tmp_path); monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    report["minimum_context_valid_pixel_pct"]=99
    payload=tif_bytes(report["spatial_grid"],invalid_rows=10)
    result=acq.download_selected_scenes(report,tmp_path/"below-threshold",FakeEE(),HTTP(payload),quality_tolerance_pct=5.0)
    assert result["failures"][0]["reason"]=="context_coverage_below_threshold"
    assert not list((tmp_path/"below-threshold").glob("*.tif"))

def test_partial_download_failure_keeps_success_and_never_substitutes_target(tmp_path,monkeypatch):
    report=discovery(tmp_path)
    old={**report["selected_scenes"][0],"scene_id":"tile-old","date":"2025-12-31"}
    report["selected_scenes"]=[old,report["selected_scenes"][0]]
    report["historical_reference_dates"]=[old["date"]]; report["minimum_historical_references"]=3
    monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    class PerSceneHTTP:
        def __init__(self): self.calls=0
        def get(self,url,**kwargs):
            self.calls+=1
            if self.calls==2:
                r=Response(b""); r.status_code=404; return r
            return Response(tif_bytes(report["spatial_grid"]))
    result=acq.download_selected_scenes(report,tmp_path/"partial",FakeEE(),PerSceneHTTP())
    assert result["status"]=="partial" and not result["target_downloaded"]
    assert result["target_date"]=="2026-01-01" and result["historical_reference_dates"]==["2025-12-31"]
    assert result["downloaded_scenes"][0]["date"]=="2025-12-31"

def test_malformed_scene_date_isolated_and_reports_do_not_leak_urls(tmp_path,monkeypatch):
    report=discovery(tmp_path)
    good=report["selected_scenes"][0]
    malformed={**good,"scene_id":"tile-bad","date":"not-a-date"}
    report["selected_scenes"]=[malformed,good]
    monkeypatch.setattr(acq,"build_valid_mask",lambda image,ee:image)
    result=acq.download_selected_scenes(report,tmp_path/"malformed",FakeEE(),HTTP(tif_bytes(report["spatial_grid"])))
    serialized=json.dumps(result)
    assert len(result["downloaded_scenes"])==1
    assert result["failures"][0]["reason"]=="invalid_scene_identifier_or_date"
    assert "signed.invalid" not in serialized and "C:\\Users" not in serialized
