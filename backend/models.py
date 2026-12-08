from __future__ import annotations

from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class BBoxRequest(BaseModel):
    south: float = Field(..., ge=-90, le=90)
    west: float = Field(..., ge=-180, le=180)
    north: float = Field(..., ge=-90, le=90)
    east: float = Field(..., ge=-180, le=180)
    terrain_exaggeration: float = Field(default=1.0, ge=0.0, le=5.0)
    default_building_height: float = Field(default=10.0, ge=2.0, le=100.0)
    grid_resolution: int = Field(default=48, ge=6, le=80)
    base_thickness: float = Field(default=12.0, ge=0.0, le=80.0)
    contour_interval: float = Field(default=2.0, ge=0.5, le=25.0)
    clip_to_bounds: bool = Field(default=True)
    high_res_dem: bool = Field(default=True)
    terrain_mode: str = Field(default="natural", pattern="^(natural|smart_flat|flat)$")
    flatten_slope_deg: float = Field(default=6.0, ge=1.0, le=20.0)
    include_parcels: bool = Field(default=True)
    include_road_details: bool = Field(default=True)
    satellite_marking_recovery: bool = Field(default=True)
    vworld_key: Optional[str] = Field(default=None)


class UsageBreakdownItem(BaseModel):
    category: str
    label: str
    count: int
    total_area_sqm: float
    ratio_percent: float


class SiteAnalysisResponse(BaseModel):
    site_id: str
    center_lat: float
    center_lng: float
    width_meters: float
    depth_meters: float
    site_area_sqm: float
    building_count: int
    total_footprint_sqm: float
    building_coverage_ratio: float
    avg_building_height: float
    max_building_height: float
    road_count: int
    crosswalk_count: int
    hdmap_mark_count: int = 0
    satellite_recovered_count: int = 0
    satellite_source: str = ""
    water_count: int
    greenery_count: int
    parcel_count: int
    contour_count: int
    min_elevation: float
    max_elevation: float
    elevation_relief: float
    elevation_source: str
    usage_breakdown: List[UsageBreakdownItem]
    sample_buildings: List[Dict[str, object]]
    preview_mesh: Optional[Dict[str, object]] = None


class RhinoSendRequest(BaseModel):
    site_id: Optional[str] = None
    bbox: Optional[BBoxRequest] = None
    format: str = Field(default="3dm", pattern="^(3dm|obj|dxf)$")


class RhinoSendResponse(BaseModel):
    success: bool
    mode: str
    file_path: str
    message: str


class RegionalGenerateRequest(BaseModel):
    level: str = Field(..., pattern="^(sido|sigungu|emd)$")
    code: str
    show_grid: bool = True
    show_contours: bool = True
    show_water: bool = True
    show_roads: bool = True
    show_buildings: bool = True
    show_parcels: bool = True
    show_parent: bool = False


class RegionalGenerateResponse(BaseModel):
    map_id: str
    title: str
    level: str
    width_meters: float
    depth_meters: float
    area_sqkm: float
    road_count: int
    building_count: int
    parcel_count: int
    contour_count: int
    svg: str
