from __future__ import annotations

import asyncio
import hashlib
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from pydantic import BaseModel, Field

from models import (
    BBoxRequest,
    RegionalGenerateRequest,
    RegionalGenerateResponse,
    RhinoSendRequest,
    RhinoSendResponse,
    SiteAnalysisResponse,
    UsageBreakdownItem,
)
from services.diagram_service import (
    generate_qgis_diagrams,
    parse_ngii_shp_files_to_diagrams,
)
from services.elevation_service import (
    TerrainGrid,
    apply_terrain_mode,
    fetch_elevation_grid,
)
from services.geo import LocalProjection
from services.geometry_builder import (
    SiteMeshModel,
    build_preview_payload,
    build_site_mesh_model,
    export_dxf_bytes,
    export_obj_bytes,
)
from services.hdmap_service import fetch_ngii_hdmap_data
from services.osm_service import OsmSiteData, fetch_osm_data
from services.regional_service import (
    REGIONAL_CACHE,
    _fetch_vworld_water_polygons,
    export_regional_dxf_bytes,
    fetch_site_sea_polygons,
    generate_regional_map,
    list_emd,
    list_sido,
    list_sigungu,
    render_regional_svg,
)
from services.rhino3dm_exporter import export_3dm_bytes
from services.rhino_bridge import EXPORTS_DIR, send_file_to_rhino
from services.satellite_markings import fetch_satellite_image
from services.vworld_service import ParcelItem, fetch_vworld_parcels

app = FastAPI(
    title="SiteCraft 3D Backend API",
    description="OSM + High-Res DEM + VWorld 연속지적도 기반 로컬 3D 대지 모델(.3dm/.obj/.dxf) 생성 API",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@dataclass
class CachedSite:
    site_id: str
    bbox: BBoxRequest
    proj: LocalProjection
    terrain: TerrainGrid
    osm: OsmSiteData
    parcels: List[ParcelItem]
    mesh: SiteMeshModel
    created_at: float


SITE_CACHE: Dict[str, CachedSite] = {}
TILE_CLIENT: Optional[httpx.AsyncClient] = None
DEFAULT_VWORLD_API_KEY = "BC66F4FF-12D6-4CD9-9F97-046A0BAEB7F9"


def _get_tile_client() -> httpx.AsyncClient:
    global TILE_CLIENT
    if TILE_CLIENT is None:
        TILE_CLIENT = httpx.AsyncClient(
            timeout=12.0,
            follow_redirects=True,
            headers={"User-Agent": "SiteCraft3D/2.0 (Local Architectural Site Modeler)"},
        )
    return TILE_CLIENT


def _make_site_id(req: BBoxRequest) -> str:
    has_vw = "1" if (req.vworld_key and req.include_parcels) else "0"
    raw = (
        f"{req.south:.6f},{req.west:.6f},{req.north:.6f},{req.east:.6f}|"
        f"{req.terrain_exaggeration:.2f}|{req.default_building_height:.1f}|"
        f"{req.grid_resolution}|{req.base_thickness:.1f}|{req.contour_interval:.1f}|"
        f"{int(req.clip_to_bounds)}|{int(req.high_res_dem)}|{req.terrain_mode}|"
        f"{req.flatten_slope_deg:.1f}|{int(req.include_road_details)}|"
        f"{int(req.satellite_marking_recovery)}|{has_vw}"
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


async def _get_or_build_site(req: BBoxRequest) -> CachedSite:
    if req.north <= req.south or req.east <= req.west:
        raise HTTPException(status_code=400, detail="유효하지 않은 Bounding Box 좌표입니다.")

    site_id = _make_site_id(req)
    if site_id in SITE_CACHE:
        return SITE_CACHE[site_id]

    proj = LocalProjection.from_bbox(req.south, req.west, req.north, req.east)
    if proj.width_meters > 3000 or proj.depth_meters > 3000:
        raise HTTPException(
            status_code=400,
            detail="선택 영역이 너무 큽니다 (최대 3km × 3km 이하를 권장합니다).",
        )

    try:
        parcel_coro = (
            fetch_vworld_parcels(
                req.south, req.west, req.north, req.east, proj, api_key=req.vworld_key
            )
            if req.include_parcels
            else asyncio.sleep(0, result=[])
        )
        sat_coro = (
            fetch_satellite_image(
                req.south,
                req.west,
                req.north,
                req.east,
                proj.width_meters,
                proj.depth_meters,
                vworld_key=req.vworld_key,
            )
            if (req.include_road_details and req.satellite_marking_recovery)
            else asyncio.sleep(0, result=None)
        )
        hdmap_coro = (
            fetch_ngii_hdmap_data(
                req.south, req.west, req.north, req.east, proj, api_key=req.vworld_key
            )
            if req.include_road_details
            else asyncio.sleep(0, result=None)
        )
        vw_rivers_coro = _fetch_vworld_water_polygons(
            req.south, req.west, req.north, req.east, proj, api_key=req.vworld_key
        )
        vw_sea_coro = fetch_site_sea_polygons(
            req.south, req.west, req.north, req.east, proj, api_key=req.vworld_key
        )
        terrain, osm, parcels, sat_img, hdmap, vw_rivers, vw_sea = await asyncio.gather(
            fetch_elevation_grid(
                req.south,
                req.west,
                req.north,
                req.east,
                proj.width_meters,
                proj.depth_meters,
                resolution=req.grid_resolution,
                high_res_dem=req.high_res_dem,
            ),
            fetch_osm_data(
                req.south,
                req.west,
                req.north,
                req.east,
                proj,
                default_building_height=req.default_building_height,
                vworld_key=req.vworld_key,
            ),
            parcel_coro,
            sat_coro,
            hdmap_coro,
            vw_rivers_coro,
            vw_sea_coro,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"외부 공간 데이터 조회 실패: {exc}")

    terrain = apply_terrain_mode(
        terrain,
        mode=req.terrain_mode,
        flatten_slope_deg=req.flatten_slope_deg,
    )

    mesh = build_site_mesh_model(
        terrain=terrain,
        osm=osm,
        parcels=parcels,
        terrain_exaggeration=req.terrain_exaggeration,
        base_thickness=req.base_thickness,
        contour_interval=req.contour_interval,
        clip_to_bounds=req.clip_to_bounds,
        include_road_details=req.include_road_details,
        terrain_mode=req.terrain_mode,
        satellite_image=sat_img,
        hdmap=hdmap,
        vworld_rivers=vw_rivers,
        vworld_sea=vw_sea,
    )

    cached = CachedSite(
        site_id=site_id,
        bbox=req,
        proj=proj,
        terrain=terrain,
        osm=osm,
        parcels=parcels,
        mesh=mesh,
        created_at=time.time(),
    )
    SITE_CACHE[site_id] = cached

    if len(SITE_CACHE) > 12:
        oldest_key = min(SITE_CACHE, key=lambda k: SITE_CACHE[k].created_at)
        SITE_CACHE.pop(oldest_key, None)

    return cached


@app.get("/api/health")
async def health() -> Dict[str, str]:
    return {"status": "ok", "service": "SiteCraft 3D FastAPI v2"}


@app.get("/api/tiles/{provider}/{z}/{x}/{y}")
async def proxy_map_tile(
    provider: str,
    z: int,
    x: int,
    y: int,
    key: Optional[str] = Query(default=None),
) -> Response:
    vworld_key = (
        key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY
    ).strip()

    if provider == "carto_light":
        sub = "abcd"[(x + y) % 4]
        url = f"https://{sub}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png"
        media = "image/png"
    elif provider == "osm":
        url = f"https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        media = "image/png"
    elif provider == "esri_sat":
        url = f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
        media = "image/jpeg"
    elif provider in ("vworld_white", "vworld_base", "vworld_gray", "vworld_sat"):
        if not vworld_key or vworld_key.startswith("http"):
            raise HTTPException(
                status_code=400,
                detail="유효한 브이월드(VWorld) API 키가 필요합니다.",
            )
        layer_map = {
            "vworld_white": ("white", "png", "image/png"),
            "vworld_base": ("Base", "png", "image/png"),
            "vworld_gray": ("gray", "png", "image/png"),
            "vworld_sat": ("Satellite", "jpeg", "image/jpeg"),
        }
        layer, ext, media = layer_map[provider]
        url = f"https://api.vworld.kr/req/wmts/1.0.0/{vworld_key}/{layer}/{z}/{y}/{x}.{ext}"
    else:
        raise HTTPException(status_code=404, detail=f"지원하지 않는 타일 제공자: {provider}")

    try:
        client = _get_tile_client()
        req_headers = {}
        if provider.startswith("vworld_"):
            req_headers["Referer"] = "http://localhost:5173/"
        resp = await client.get(url, headers=req_headers)
        if resp.status_code != 200:
            raise HTTPException(
                status_code=resp.status_code,
                detail=f"타일 서버 응답 오류 ({resp.status_code})",
            )
        content_type = resp.headers.get("content-type", media)
        if not content_type.startswith("image/"):
            raise HTTPException(
                status_code=502,
                detail="브이월드 인증키 또는 등록 도메인이 유효하지 않습니다.",
            )
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"타일 프록시 실패: {exc}")


@app.post("/api/analyze", response_model=SiteAnalysisResponse)
async def analyze_site(req: BBoxRequest) -> SiteAnalysisResponse:
    cached = await _get_or_build_site(req)
    specs = cached.mesh.building_specs
    site_area = cached.proj.width_meters * cached.proj.depth_meters

    total_fp = sum(b.area_sqm for b in specs)
    b_count = len(specs)
    avg_h = (sum(b.height for b in specs) / b_count) if b_count > 0 else 0.0
    max_h = max((b.height for b in specs), default=0.0)
    bcr = min(100.0, (total_fp / site_area * 100.0) if site_area > 0 else 0.0)

    usage_agg: Dict[str, Dict[str, object]] = {}
    for b in specs:
        cat = b.usage_category
        if cat not in usage_agg:
            usage_agg[cat] = {
                "category": cat,
                "label": b.usage_label,
                "count": 0,
                "area": 0.0,
            }
        usage_agg[cat]["count"] = int(usage_agg[cat]["count"]) + 1
        usage_agg[cat]["area"] = float(usage_agg[cat]["area"]) + b.area_sqm

    breakdown: List[UsageBreakdownItem] = []
    for item in sorted(usage_agg.values(), key=lambda x: int(x["count"]), reverse=True):
        cnt = int(item["count"])
        breakdown.append(
            UsageBreakdownItem(
                category=str(item["category"]),
                label=str(item["label"]),
                count=cnt,
                total_area_sqm=round(float(item["area"]), 1),
                ratio_percent=round((cnt / b_count * 100.0) if b_count > 0 else 0.0, 1),
            )
        )

    top_buildings = sorted(specs, key=lambda x: x.area_sqm, reverse=True)[:8]
    sample_buildings = [
        {
            "id": b.id,
            "name": b.name,
            "usage": b.usage_label,
            "height": round(b.height, 1),
            "levels": b.levels,
            "area_sqm": round(b.area_sqm, 1),
        }
        for b in top_buildings
    ]

    return SiteAnalysisResponse(
        site_id=cached.site_id,
        center_lat=round(cached.proj.center_lat, 6),
        center_lng=round(cached.proj.center_lng, 6),
        width_meters=round(cached.proj.width_meters, 1),
        depth_meters=round(cached.proj.depth_meters, 1),
        site_area_sqm=round(site_area, 1),
        building_count=b_count,
        total_footprint_sqm=round(total_fp, 1),
        building_coverage_ratio=round(bcr, 1),
        avg_building_height=round(avg_h, 1),
        max_building_height=round(max_h, 1),
        road_count=len(cached.osm.roads),
        crosswalk_count=cached.mesh.crosswalk_count,
        hdmap_mark_count=cached.mesh.hdmap_mark_count,
        satellite_recovered_count=cached.mesh.satellite_recovered_count,
        satellite_source=cached.mesh.satellite_source,
        water_count=len(cached.osm.water),
        greenery_count=len(cached.osm.greenery),
        parcel_count=len(cached.mesh.parcel_polylines),
        contour_count=len(cached.mesh.contour_segments),
        min_elevation=round(cached.terrain.min_elevation, 1),
        max_elevation=round(cached.terrain.max_elevation, 1),
        elevation_relief=round(
            cached.terrain.max_elevation - cached.terrain.min_elevation, 1
        ),
        elevation_source=cached.terrain.source,
        usage_breakdown=breakdown,
        sample_buildings=sample_buildings,
        preview_mesh=build_preview_payload(cached.mesh),
    )


@app.get("/api/export/{site_id}/3dm")
async def download_3dm_by_id(site_id: str) -> Response:
    cached = SITE_CACHE.get(site_id)
    if not cached:
        raise HTTPException(status_code=404, detail="캐시된 모델이 없습니다. 먼저 영역을 분석하세요.")
    data = export_3dm_bytes(cached.mesh)
    filename = f"site_{site_id}.3dm"
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/export/{site_id}/obj")
async def download_obj_by_id(site_id: str) -> Response:
    cached = SITE_CACHE.get(site_id)
    if not cached:
        raise HTTPException(status_code=404, detail="캐시된 모델이 없습니다. 먼저 영역을 분석하세요.")
    data = export_obj_bytes(cached.mesh)
    filename = f"site_{site_id}.obj"
    return Response(
        content=data,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/export/{site_id}/dxf")
async def download_dxf_by_id(site_id: str) -> Response:
    cached = SITE_CACHE.get(site_id)
    if not cached:
        raise HTTPException(status_code=404, detail="캐시된 모델이 없습니다. 먼저 영역을 분석하세요.")
    data = export_dxf_bytes(cached.mesh)
    filename = f"site_{site_id}.dxf"
    return Response(
        content=data,
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/send-to-rhino", response_model=RhinoSendResponse)
async def send_to_rhino(req: RhinoSendRequest) -> RhinoSendResponse:
    cached = None
    if req.site_id and req.site_id in SITE_CACHE:
        cached = SITE_CACHE[req.site_id]
    elif req.bbox is not None:
        cached = await _get_or_build_site(req.bbox)

    if cached is None:
        raise HTTPException(status_code=400, detail="먼저 영역을 분석하거나 좌표를 전달하세요.")

    ext = req.format.lower()
    out_path = EXPORTS_DIR / f"site_{cached.site_id}.{ext}"
    if ext == "3dm":
        out_path.write_bytes(export_3dm_bytes(cached.mesh))
    elif ext == "dxf":
        out_path.write_bytes(export_dxf_bytes(cached.mesh))
    else:
        out_path.write_bytes(export_obj_bytes(cached.mesh))

    ok, mode, msg = send_file_to_rhino(out_path)
    return RhinoSendResponse(
        success=ok,
        mode=mode,
        file_path=str(out_path),
        message=msg,
    )


# ── Regional Architectural Line-Art Map Endpoints ──────────────────────────────

@app.get("/api/regional/sido")
async def get_regional_sido() -> List[Dict[str, str]]:
    items = await list_sido()
    return [{"code": i.code, "name": i.name, "full_name": i.full_name} for i in items]


@app.get("/api/regional/sigungu")
async def get_regional_sigungu(sido_code: str = Query(...)) -> List[Dict[str, str]]:
    items = await list_sigungu(sido_code)
    return [{"code": i.code, "name": i.name, "full_name": i.full_name} for i in items]


@app.get("/api/regional/emd")
async def get_regional_emd(sigungu_code: str = Query(...)) -> List[Dict[str, str]]:
    items = await list_emd(sigungu_code)
    return [{"code": i.code, "name": i.name, "full_name": i.full_name} for i in items]


@app.post("/api/regional/generate", response_model=RegionalGenerateResponse)
async def post_regional_generate(req: RegionalGenerateRequest) -> RegionalGenerateResponse:
    try:
        model = await generate_regional_map(
            level=req.level,
            code=req.code,
            show_grid=req.show_grid,
            show_contours=req.show_contours,
            show_water=req.show_water,
            show_roads=req.show_roads,
            show_buildings=req.show_buildings,
            show_parcels=req.show_parcels,
            show_parent=req.show_parent,
        )
        svg = render_regional_svg(model, show_grid=req.show_grid)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"광역지도 생성 실패: {exc}")

    return RegionalGenerateResponse(
        map_id=model.map_id,
        title=model.title,
        level=model.level,
        width_meters=round(model.width_meters, 1),
        depth_meters=round(model.depth_meters, 1),
        area_sqkm=model.area_sqkm,
        road_count=len(model.roads_major) + len(model.roads_mid) + len(model.roads_minor),
        building_count=len(model.building_rings),
        parcel_count=len(model.parcel_rings),
        contour_count=len(model.contour_segments),
        svg=svg,
    )


@app.get("/api/regional/export/{map_id}/svg")
async def export_regional_svg_endpoint(
    map_id: str,
    show_grid: Optional[bool] = Query(default=None),
    road_width_scale: float = Query(default=1.0, ge=0.2, le=4.0),
    uniform_road_width: bool = Query(default=False),
) -> Response:
    model = REGIONAL_CACHE.get(map_id)
    if not model:
        raise HTTPException(status_code=404, detail="캐시된 광역지도가 없습니다.")
    svg = render_regional_svg(
        model,
        show_grid=show_grid,
        road_width_scale=road_width_scale,
        uniform_road_width=uniform_road_width,
    )
    return Response(
        content=svg.encode("utf-8"),
        media_type="image/svg+xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="regional_{map_id}.svg"'},
    )


class DiagramGenerateRequest(BaseModel):
    center_lat: float
    center_lng: float
    radius_meters: float = Field(default=500.0, ge=150.0, le=1500.0)
    vworld_key: Optional[str] = None


@app.post("/api/diagrams/generate")
async def post_diagrams_generate(req: DiagramGenerateRequest) -> Dict[str, Any]:
    try:
        return await generate_qgis_diagrams(
            center_lat=req.center_lat,
            center_lng=req.center_lng,
            radius_meters=req.radius_meters,
            vworld_key=req.vworld_key,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"QGIS 다이어그램 생성 실패: {exc}")


@app.post("/api/diagrams/upload-shp")
async def post_diagrams_upload_shp(
    files: List[UploadFile] = File(...),
    radius_meters: float = Form(default=0.0),
) -> Dict[str, Any]:
    try:
        loaded: List[tuple] = []
        for f in files:
            content = await f.read()
            loaded.append((f.filename or "upload.zip", content))
        return await parse_ngii_shp_files_to_diagrams(loaded, radius_meters=radius_meters)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"SHP 파일 파싱 실패: {exc}")


@app.get("/api/regional/export/{map_id}/dxf")
async def export_regional_dxf_endpoint(map_id: str) -> Response:
    model = REGIONAL_CACHE.get(map_id)
    if not model:
        raise HTTPException(status_code=404, detail="캐시된 광역지도가 없습니다.")
    data = export_regional_dxf_bytes(model)
    return Response(
        content=data,
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="regional_{map_id}.dxf"'},
    )


# ── Production Frontend Static Serving (Docker / Cloud Single-Origin) ──
_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "dist"
if (_FRONTEND_DIST / "index.html").is_file():
    _ASSETS_DIR = _FRONTEND_DIST / "assets"
    if _ASSETS_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_ASSETS_DIR)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (_FRONTEND_DIST / full_path).resolve()
        try:
            candidate.relative_to(_FRONTEND_DIST.resolve())
            if candidate.is_file():
                return FileResponse(str(candidate))
        except ValueError:
            pass
        return FileResponse(str(_FRONTEND_DIST / "index.html"))

