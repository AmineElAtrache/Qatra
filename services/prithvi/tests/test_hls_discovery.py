import pytest
from app.acquisition import discover_hls, SpatialInputError, build_spatial_grid

POLY={"type":"Polygon","coordinates":[[[-5.98,34.27],[-5.975,34.27],[-5.975,34.275],[-5.98,34.275],[-5.98,34.27]]]}
CFG={"resolution":30,"image_size":224,"patch_size":16,"min_parcel_valid_pct":90,"min_context_valid_pct":90,"max_acquisitions":20,"search_limit":500,"min_reference_acquisitions":3}

class MockEE:
    def __init__(self,rows): self.rows=rows; self.kwargs=None
    def discover(self,**kwargs): self.kwargs=kwargs; return {"scenes":self.rows,"available_scene_count":len(self.rows)}

def row(scene,day,p=90,c=90,bands=None,ts=None):
    return {"scene_id":scene,"date":day,"timestamp_utc":ts or day+"T10:00:00+00:00","bands":bands or ["B2","B3","B4","B8A","B11","B12","Fmask"],"parcel_valid_pixel_pct":p,"context_valid_pixel_pct":c}

def test_inclusive_end_is_forwarded_and_json_grid_returned():
    client=MockEE([row("a","2026-01-02")])
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-02",CFG,client)
    assert client.kwargs["end_date"]=="2026-01-03"
    assert r["requested_date_range"]["end"]=="2026-01-02" and r["spatial_grid"]["grid_id"]==build_spatial_grid(POLY).grid_id
    assert r["execution_status"]=="unavailable" and r["missing_data_reasons"]==["insufficient_acquisitions"]

def test_empty_and_provider_failure_distinguished():
    assert discover_hls("MA-1",POLY,"2026-01-01","2026-01-02",CFG,MockEE([]))["missing_data_reasons"]==["no_scenes_found"]
    class Fail:
        def discover(self,**kw): raise OSError("private path/key")
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-02",CFG,Fail())
    assert r["execution_status"]=="provider_error" and "private path/key" not in str(r)

def test_missing_scene_id_and_nonfinite_quality_are_rejected_as_json_null():
    no_id=row("x","2026-01-01",float("nan"),float("inf")); no_id["scene_id"]=None
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-01",CFG,MockEE([no_id]))
    import json
    json.dumps(r,allow_nan=False)
    assert r["rejected_scenes"][0]["rejection_reason"]=="missing_scene_identifier"
    assert r["rejected_scenes"][0]["parcel_valid_pixel_pct"] is None

def test_quality_eligible_but_unselected_is_not_marked_quality_rejected():
    rows=[row("a","2026-01-01"),row("b","2026-01-02"),row("c","2026-01-03")]
    cfg={**CFG,"max_acquisitions":2}
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-03",cfg,MockEE(rows))
    old=next(x for x in r["rejected_scenes"] if x["scene_id"]=="a")
    assert old["quality_eligible"] is True and old["selection_rejection_reason"]=="superseded_or_outside_recent_limit"
    assert r["provider_search_truncated"] is False and r["acquisition_selection_truncated"] is True

def test_provider_search_truncation_not_claimed_exhaustive():
    client=MockEE([row("a","2026-01-01"),row("b","2026-01-02")])
    client.discover=lambda **kw:{"scenes":client.rows,"available_scene_count":10,"search_truncated":True}
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-02",CFG,client)
    assert r["provider_search_truncated"] is True and r["discovery_exhaustive"] is False

def test_fmask_bits_and_aerosol_reporting():
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-01",CFG,MockEE([]))
    assert r["fmask_bits"]["0"]=="reserved"
    assert r["fmask_bits"]["4"]=="snow/ice" and r["fmask_bits"]["5"]=="water"
    assert "not explicitly filtered" in r["aerosol_handling"]

def test_quality_thresholds_independent_and_exact_ninety_accepted():
    rows=[row("both","2026-01-01",90,90),row("parcel-low","2026-01-02",89.9,100),row("context-low","2026-01-03",100,89.9)]
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-03",CFG,MockEE(rows))
    assert r["eligible_scene_count"]==1
    assert {x["rejection_reason"] for x in r["rejected_scenes"]}=={"parcel_coverage_below_threshold","context_coverage_below_threshold"}

@pytest.mark.parametrize("row_data,reason",[
    (row("missing","2026-01-01",100,100,["B2","Fmask"]),"missing_required_bands"),
    (row("bad","2026-01-01",float("nan"),100),"invalid_quality_percentage"),
    (row("tiny","2026-01-01",None,100),"parcel_has_no_grid_pixel_centers"),
])
def test_scene_rejections(row_data,reason):
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-01",CFG,MockEE([row_data]))
    assert r["rejected_scenes"][0]["rejection_reason"]==reason

def test_duplicate_dates_tie_breaking_recent_limit_and_references():
    rows=[row("old","2026-01-01"),row("tie-low","2026-01-02",95,95),row("tie-z","2026-01-02",95,99),row("tie-a","2026-01-02",95,99),row("target","2026-01-03")]
    cfg={**CFG,"max_acquisitions":2,"min_reference_acquisitions":3}
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-03",cfg,MockEE(rows))
    assert [(x["date"],x["scene_id"]) for x in r["selected_scenes"]]==[("2026-01-02","tie-z"),("2026-01-03","target")]
    assert r["target_date"]=="2026-01-03" and r["historical_reference_dates"]==["2026-01-02"]
    assert r["execution_status"]=="partial"
    assert r["provider_search_truncated"] is False
    assert r["acquisition_selection_truncated"] is True
    assert [(x["date"],x["scene_id"]) for x in r["selected_scenes"]]==[("2026-01-02","tie-z"),("2026-01-03","target")]
    assert r["target_date"]=="2026-01-03"
    assert r["historical_reference_dates"]==["2026-01-02"]

def test_end_date_scenes_are_included_and_no_future_references():
    rows=[row("1","2026-01-01"),row("2","2026-01-02"),row("3","2026-01-03")]
    r=discover_hls("MA-1",POLY,"2026-01-01","2026-01-03",CFG,MockEE(rows))
    assert r["target_date"]=="2026-01-03" and max(r["historical_reference_dates"])<r["target_date"]

def test_spatial_grid_dict_is_json_serializable():
    import json
    grid=build_spatial_grid(POLY)
    decoded=json.loads(json.dumps(grid.to_dict()))
    assert decoded["crs"]==grid.crs and decoded["ee_crs_transform"]==list(grid.ee_crs_transform)

def test_discovery_preserves_geometry_and_effective_quality_configuration():
    geometry=POLY
    cfg={**CFG,"min_parcel_valid_pct":87,"min_context_valid_pct":93,"min_reference_acquisitions":9}
    r=discover_hls("MA-1",geometry,"2026-01-01","2026-01-01",cfg,MockEE([row("scene","2026-01-01")]))
    assert r["geometry"]==geometry
    assert r["minimum_parcel_valid_pixel_pct"]==87
    assert r["minimum_context_valid_pixel_pct"]==93
    assert r["minimum_historical_references"]==9
