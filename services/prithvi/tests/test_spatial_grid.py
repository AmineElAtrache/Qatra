import math
import pytest
from app.acquisition import (SpatialInputError,build_spatial_grid,select_utm_crs,
                             validate_geometry,validate_date_range,validate_plot_id)

POLY={"type":"Polygon","coordinates":[[[-5.98,34.27],[-5.975,34.27],[-5.975,34.275],[-5.98,34.275],[-5.98,34.27]]]}

def test_valid_polygon_multipolygon_and_hole():
    assert validate_geometry(POLY).geom_type=="Polygon"
    multi={"type":"MultiPolygon","coordinates":[POLY["coordinates"],[[[1,1],[1.01,1],[1.01,1.01],[1,1.01],[1,1]]]]}
    assert validate_geometry(multi).geom_type=="MultiPolygon"
    hole={"type":"Polygon","coordinates":[POLY["coordinates"][0], [[-5.979,-34 if False else 34.271],[-5.978,34.271],[-5.978,34.272],[-5.979,34.272],[-5.979,34.271]]]}
    assert len(validate_geometry(hole).interiors)==1

@pytest.mark.parametrize("geom,reason",[
    ({"type":"Polygon","coordinates":[]},"empty_geometry"),
    ({"type":"Point","coordinates":[1,2]},"unsupported_geometry_type"),
    ({"type":"Polygon","coordinates":[[[0,0],[1,1],[1,0],[0,1],[0,0]]]},"invalid_geometry_topology"),
    ({"type":"Polygon","coordinates":[[[0,0],[float('nan'),1],[1,0],[0,0]]]},"nonfinite_coordinate"),
    ({"type":"Polygon","coordinates":[[[181,0],[179,1],[179,0],[181,0]]]},"coordinate_out_of_range"),
    ({"type":"Polygon","coordinates":[[[179,10],[-179,10],[-179,11],[179,10]]]},"antimeridian_unsupported"),
    ({"type":"Polygon","coordinates":[[[0,84],[1,84],[1,83],[0,84]]]},"polar_geometry_unsupported"),
])
def test_reject_invalid_geometry(geom,reason):
    with pytest.raises(SpatialInputError,match=reason): validate_geometry(geom)

def test_utm_hemispheres_and_zone_boundaries():
    assert select_utm_crs(-6,34)=="EPSG:32630"
    assert select_utm_crs(0,-1)=="EPSG:32731"
    assert select_utm_crs(-174,10)=="EPSG:32602"
    assert select_utm_crs(-180,10)=="EPSG:32601"
    assert select_utm_crs(180,10)=="EPSG:32660"
    with pytest.raises(SpatialInputError): select_utm_crs(0,84)

def test_grid_is_deterministic_and_matches_contract():
    a=build_spatial_grid(POLY); b=build_spatial_grid(POLY)
    assert a==b and a.crs=="EPSG:32630"
    assert (a.width,a.height,a.resolution_m)==(224,224,30)
    assert a.bounds[2]-a.bounds[0]==6720 and a.bounds[3]-a.bounds[1]==6720
    assert a.affine_transform==(30.,0.,a.bounds[0],0.,-30.,a.bounds[3])
    assert a.ee_crs_transform==a.affine_transform
    assert (a.patch_size,a.patch_resolution_m)==(16,480)

def test_oversized_polygon_explicitly_rejected():
    big={"type":"Polygon","coordinates":[[[-1,0],[1,0],[1,1],[-1,1],[-1,0]]]}
    with pytest.raises(SpatialInputError,match="unsupported_extent"): build_spatial_grid(big)

@pytest.mark.parametrize("plot_id",["../escape","a/b","", "..", "x"*65])
def test_unsafe_plot_id_rejected(plot_id):
    with pytest.raises(SpatialInputError): validate_plot_id(plot_id)

def test_date_validation_is_independent():
    assert validate_date_range("2026-01-01","2026-01-02")[0].isoformat()=="2026-01-01"
    with pytest.raises(SpatialInputError,match="invalid_date_range"): validate_date_range("2026-02-01","2026-01-01")
    with pytest.raises(SpatialInputError,match="invalid_date"): validate_date_range("bad","2026-01-01")
