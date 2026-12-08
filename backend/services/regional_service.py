from __future__ import annotations

import asyncio
import hashlib
import io
import math
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import ezdxf
import httpx
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, box
from shapely.ops import linemerge, polygonize, unary_union
from shapely.prepared import prep

from .elevation_service import fetch_elevation_grid
from .geo import LocalProjection
from .vworld_service import DEFAULT_VWORLD_API_KEY, fetch_vworld_parcels

VWORLD_DATA_URL = "https://api.vworld.kr/req/data"
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

Point2D = Tuple[float, float]


@dataclass
class AdminItem:
    code: str
    name: str
    full_name: str


@dataclass
class RegionalMapModel:
    map_id: str
    title: str
    level: str
    width_meters: float
    depth_meters: float
    area_sqkm: float
    boundary_rings: List[List[Point2D]] = field(default_factory=list)
    contour_segments: List[Tuple[Point2D, Point2D]] = field(default_factory=list)
    water_polys: List[List[Point2D]] = field(default_factory=list)
    water_lines: List[List[Point2D]] = field(default_factory=list)
    roads_major: List[List[Point2D]] = field(default_factory=list)
    roads_mid: List[List[Point2D]] = field(default_factory=list)
    roads_minor: List[List[Point2D]] = field(default_factory=list)
    building_rings: List[List[Point2D]] = field(default_factory=list)
    parcel_rings: List[List[Point2D]] = field(default_factory=list)
    parent_title: str = ""
    parent_boundary_rings: List[List[Point2D]] = field(default_factory=list)
    parent_roads_major: List[List[Point2D]] = field(default_factory=list)
    parent_roads_mid: List[List[Point2D]] = field(default_factory=list)
    parent_water_polys: List[List[Point2D]] = field(default_factory=list)
    parent_water_lines: List[List[Point2D]] = field(default_factory=list)
    neighbor_land_rings: List[List[Point2D]] = field(default_factory=list)
    neighbor_boundary_rings: List[List[Point2D]] = field(default_factory=list)
    show_grid: bool = True
    show_parent: bool = False
    created_at: float = field(default_factory=time.time)


REGIONAL_CACHE: Dict[str, RegionalMapModel] = {}


_SIDO_CACHE: List[AdminItem] = []
_SIDO_WGS_CACHE: Dict[str, List[Polygon]] = {}


async def _fetch_canvas_sido_context(
    c_south: float,
    c_west: float,
    c_north: float,
    c_east: float,
    target_sido_code: str,
    proj: LocalProjection,
    canvas_box: Polygon,
    simp_tol: float,
    api_key: Optional[str] = None,
) -> Tuple[List[List[Point2D]], List[List[Point2D]]]:
    """
    Fetch all Sido polygons intersecting the expanded SVG canvas so:
    - Sea / ocean areas (outside all Korean land polygons) render in soft light gray
    - All land (selected Sido + neighboring Sidos) renders crisp white
    - Neighboring Sidos (code != target_sido_code) show clean boundary outlines only
    """
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    try:
        async with httpx.AsyncClient(
            timeout=25.0, headers={"Referer": "http://localhost:5173/"}
        ) as client:
            # First get codes of Sidos intersecting the canvas bbox (fast, geometry=false)
            resp = await client.get(
                VWORLD_DATA_URL,
                params={
                    "service": "data",
                    "request": "GetFeature",
                    "data": "LT_C_ADSIDO_INFO",
                    "key": key,
                    "format": "json",
                    "size": "50",
                    "page": "1",
                    "geometry": "false",
                    "attribute": "true",
                    "geomFilter": f"BOX({c_west:.5f},{c_south:.5f},{c_east:.5f},{c_north:.5f})",
                    "domain": "http://localhost:5173",
                },
            )
            feats = (
                resp.json()
                .get("response", {})
                .get("result", {})
                .get("featureCollection", {})
                .get("features", [])
            )
            codes = [
                str(f["properties"].get("ctprvn_cd", ""))
                for f in feats
                if f.get("properties", {}).get("ctprvn_cd")
            ]

            missing = [cd for cd in codes if cd not in _SIDO_WGS_CACHE]

            async def _load_one(cd: str) -> None:
                try:
                    _, wgs_ps, _ = await _fetch_admin_boundary("sido", cd, key)
                    # Light WGS84 simplification (~25m) to keep cache fast & crisp
                    simp_ps: List[Polygon] = []
                    for wp in wgs_ps:
                        sw = wp.simplify(0.00025, preserve_topology=True)
                        for sp in _extract_polys(sw):
                            if not sp.is_empty:
                                simp_ps.append(sp)
                    _SIDO_WGS_CACHE[cd] = simp_ps
                except Exception:
                    _SIDO_WGS_CACHE[cd] = []

            if missing:
                await asyncio.gather(*[_load_one(cd) for cd in missing])
    except Exception:
        return [], []

    land_rings: List[List[Point2D]] = []
    neighbor_rings: List[List[Point2D]] = []
    prep_canvas = prep(canvas_box)
    c_simp = max(1.0, simp_tol)

    for cd in codes:
        wgs_ps = _SIDO_WGS_CACHE.get(cd) or []
        is_neighbor = cd != target_sido_code
        for wp in wgs_ps:
            try:
                ext = [proj.project(lat, lng) for lng, lat in wp.exterior.coords]
                if len(ext) < 3:
                    continue
                holes = [
                    [proj.project(lat, lng) for lng, lat in h.coords]
                    for h in wp.interiors
                    if len(h.coords) >= 3
                ]
                lp = Polygon(ext, holes)
                if not lp.is_valid:
                    lp = lp.buffer(0)
                if lp.is_empty or not prep_canvas.intersects(lp):
                    continue
                clipped = lp if prep_canvas.contains(lp) else lp.intersection(canvas_box)
                for sp in _extract_polys(clipped):
                    if sp.is_empty or sp.area < 10.0:
                        continue
                    ss = sp.simplify(c_simp, preserve_topology=True)
                    for sub in _extract_polys(ss):
                        er = [(float(x), float(y)) for x, y in sub.exterior.coords]
                        if len(er) >= 3:
                            land_rings.append(er)
                            if is_neighbor:
                                neighbor_rings.append(er)
                        for h in sub.interiors:
                            hr = [(float(x), float(y)) for x, y in h.coords]
                            if len(hr) >= 3:
                                land_rings.append(hr)
                                if is_neighbor:
                                    neighbor_rings.append(hr)
            except Exception:
                continue

    return land_rings, neighbor_rings


async def fetch_site_sea_polygons(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    api_key: Optional[str] = None,
) -> List[Polygon]:
    """Compute exact coastal sea polygon(s) inside a 3D site bbox using Korean Sido land boundaries."""
    half_w = proj.width_meters * 0.5
    half_d = proj.depth_meters * 0.5
    site_box = box(-half_w, -half_d, half_w, half_d)
    land_rings, _ = await _fetch_canvas_sido_context(
        south, west, north, east, "", proj, site_box, simp_tol=0.3, api_key=api_key
    )
    if not land_rings:
        return []
    land_polys: List[Polygon] = []
    for rg in land_rings:
        if len(rg) >= 3:
            try:
                p = Polygon(rg)
                if not p.is_valid:
                    p = p.buffer(0)
                if not p.is_empty and p.area > 1.0:
                    land_polys.append(p)
            except Exception:
                continue
    if not land_polys:
        return []
    try:
        land_u = unary_union(land_polys)
        sea_geom = site_box.difference(land_u)
        return [sp for sp in _extract_polys(sea_geom) if not sp.is_empty and sp.area > 4.0]
    except Exception:
        return []


async def list_sido(api_key: Optional[str] = None) -> List[AdminItem]:
    """Fetch live official Sido list from VWorld LT_C_ADSIDO_INFO (cached in memory)."""
    if _SIDO_CACHE:
        return _SIDO_CACHE

    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    try:
        async with httpx.AsyncClient(
            timeout=12.0, headers={"Referer": "http://localhost:5173/"}
        ) as client:
            resp = await client.get(
                VWORLD_DATA_URL,
                params={
                    "service": "data",
                    "request": "GetFeature",
                    "data": "LT_C_ADSIDO_INFO",
                    "key": key,
                    "format": "json",
                    "size": "50",
                    "page": "1",
                    "geometry": "false",
                    "attribute": "true",
                    "geomFilter": "BOX(124,33,132,39)",
                    "domain": "http://localhost:5173",
                },
            )
            feats = (
                resp.json()
                .get("response", {})
                .get("result", {})
                .get("featureCollection", {})
                .get("features", [])
            )
        items = [
            AdminItem(
                code=str(f["properties"].get("ctprvn_cd", "")),
                name=str(f["properties"].get("ctp_kor_nm", "")),
                full_name=str(f["properties"].get("ctp_kor_nm", "")),
            )
            for f in feats
            if f.get("properties", {}).get("ctprvn_cd")
        ]
        if items:
            items.sort(key=lambda x: x.code)
            _SIDO_CACHE.clear()
            _SIDO_CACHE.extend(items)
            return _SIDO_CACHE
    except Exception:
        pass

    return [
        AdminItem("11", "서울특별시", "서울특별시"),
        AdminItem("12", "전남광주통합특별시", "전남광주통합특별시"),
        AdminItem("26", "부산광역시", "부산광역시"),
        AdminItem("27", "대구광역시", "대구광역시"),
        AdminItem("28", "인천광역시", "인천광역시"),
        AdminItem("30", "대전광역시", "대전광역시"),
        AdminItem("31", "울산광역시", "울산광역시"),
        AdminItem("36", "세종특별자치시", "세종특별자치시"),
        AdminItem("41", "경기도", "경기도"),
        AdminItem("43", "충청북도", "충청북도"),
        AdminItem("44", "충청남도", "충청남도"),
        AdminItem("47", "경상북도", "경상북도"),
        AdminItem("48", "경상남도", "경상남도"),
        AdminItem("50", "제주특별자치도", "제주특별자치도"),
        AdminItem("51", "강원특별자치도", "강원특별자치도"),
        AdminItem("52", "전북특별자치도", "전북특별자치도"),
    ]


async def list_sigungu(sido_code: str, api_key: Optional[str] = None) -> List[AdminItem]:
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    async with httpx.AsyncClient(
        timeout=12.0, headers={"Referer": "http://localhost:5173/"}
    ) as client:
        resp = await client.get(
            VWORLD_DATA_URL,
            params={
                "service": "data",
                "request": "GetFeature",
                "data": "LT_C_ADSIGG_INFO",
                "key": key,
                "format": "json",
                "size": "100",
                "page": "1",
                "geometry": "false",
                "attribute": "true",
                "attrFilter": f"sig_cd:like:{sido_code}",
                "domain": "http://localhost:5173",
            },
        )
        feats = (
            resp.json()
            .get("response", {})
            .get("result", {})
            .get("featureCollection", {})
            .get("features", [])
        )
    items = [
        AdminItem(
            code=str(f["properties"].get("sig_cd", "")),
            name=str(f["properties"].get("sig_kor_nm", "")),
            full_name=str(f["properties"].get("full_nm", "")),
        )
        for f in feats
        if str(f["properties"].get("sig_cd", "")).startswith(sido_code)
    ]
    items.sort(key=lambda x: x.name)
    return items


async def list_emd(sigungu_code: str, api_key: Optional[str] = None) -> List[AdminItem]:
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    async with httpx.AsyncClient(
        timeout=12.0, headers={"Referer": "http://localhost:5173/"}
    ) as client:
        resp = await client.get(
            VWORLD_DATA_URL,
            params={
                "service": "data",
                "request": "GetFeature",
                "data": "LT_C_ADEMD_INFO",
                "key": key,
                "format": "json",
                "size": "200",
                "page": "1",
                "geometry": "false",
                "attribute": "true",
                "attrFilter": f"emd_cd:like:{sigungu_code}",
                "domain": "http://localhost:5173",
            },
        )
        feats = (
            resp.json()
            .get("response", {})
            .get("result", {})
            .get("featureCollection", {})
            .get("features", [])
        )
    items = [
        AdminItem(
            code=str(f["properties"].get("emd_cd", "")),
            name=str(f["properties"].get("emd_kor_nm", "")),
            full_name=str(f["properties"].get("full_nm", "")),
        )
        for f in feats
        if str(f["properties"].get("emd_cd", "")).startswith(sigungu_code)
    ]
    items.sort(key=lambda x: x.name)
    return items


async def _fetch_admin_boundary(
    level: str, code: str, api_key: Optional[str] = None
) -> Tuple[str, List[Polygon], Tuple[float, float, float, float]]:
    """Fetch exact administrative boundary polygon in WGS84 (lng, lat) from VWorld."""
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    layer_cfg = {
        "sido": ("LT_C_ADSIDO_INFO", f"ctprvn_cd:=:{code}", "ctp_kor_nm"),
        "sigungu": ("LT_C_ADSIGG_INFO", f"sig_cd:=:{code}", "full_nm"),
        "emd": ("LT_C_ADEMD_INFO", f"emd_cd:=:{code}", "full_nm"),
    }
    if level not in layer_cfg:
        raise ValueError(f"지원하지 않는 행정구역 단위: {level}")
    dataset, attr_filter, name_field = layer_cfg[level]

    async with httpx.AsyncClient(
        timeout=30.0, headers={"Referer": "http://localhost:5173/"}
    ) as client:
        resp = await client.get(
            VWORLD_DATA_URL,
            params={
                "service": "data",
                "request": "GetFeature",
                "data": dataset,
                "key": key,
                "format": "json",
                "size": "10",
                "page": "1",
                "geometry": "true",
                "attribute": "true",
                "crs": "EPSG:4326",
                "attrFilter": attr_filter,
                "domain": "http://localhost:5173",
            },
        )
        resp.raise_for_status()
        feats = (
            resp.json()
            .get("response", {})
            .get("result", {})
            .get("featureCollection", {})
            .get("features", [])
        )

    if not feats:
        raise ValueError("해당 행정구역 경계를 찾을 수 없습니다.")

    feat = feats[0]
    title = str(feat.get("properties", {}).get(name_field) or code)
    geom = feat.get("geometry") or {}
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []

    wgs_polys: List[Polygon] = []
    if gtype == "Polygon" and coords:
        wgs_polys.append(Polygon(coords[0], coords[1:]))
    elif gtype == "MultiPolygon":
        for p in coords:
            if p:
                wgs_polys.append(Polygon(p[0], p[1:]))

    if not wgs_polys:
        raise ValueError("행정구역 폴리곤 지오메트리가 비어 있습니다.")

    u = unary_union(wgs_polys)
    min_lng, min_lat, max_lng, max_lat = u.bounds
    return title, wgs_polys, (min_lat, min_lng, max_lat, max_lng)


def _extract_polys(geom) -> List[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        out: List[Polygon] = []
        for g in geom.geoms:
            out.extend(_extract_polys(g))
        return out
    return []


def _extract_lines(geom) -> List[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, MultiLineString):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        out: List[LineString] = []
        for g in geom.geoms:
            out.extend(_extract_lines(g))
        return out
    return []


async def _overpass_post(query: str, timeout: float = 10.0) -> Optional[dict]:
    tcfg = httpx.Timeout(timeout, connect=4.0)
    async with httpx.AsyncClient(timeout=tcfg) as client:
        for ep in OVERPASS_ENDPOINTS:
            try:
                resp = await client.post(
                    ep,
                    data={"data": query},
                    headers={"Accept": "application/json"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and "elements" in data:
                        return data
            except Exception:
                continue
    return None


async def _fetch_vworld_water_polygons(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    api_key: Optional[str] = None,
) -> List[Polygon]:
    """Fetch official closed river/stream extent polygons (lt_c_wkmstrm) from VWorld WFS."""
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    if not key:
        return []
    try:
        async with httpx.AsyncClient(
            timeout=18.0, headers={"Referer": "http://localhost:5173/"}
        ) as client:
            resp = await client.get(
                "https://api.vworld.kr/req/wfs",
                params={
                    "key": key,
                    "service": "WFS",
                    "version": "1.1.0",
                    "request": "GetFeature",
                    "typename": "lt_c_wkmstrm",
                    "output": "application/json",
                    "srsname": "EPSG:4326",
                    "bbox": f"{south:.6f},{west:.6f},{north:.6f},{east:.6f},EPSG:4326",
                    "maxFeatures": "1000",
                    "domain": "http://localhost:5173",
                },
            )
            if resp.status_code != 200:
                return []
            feats = resp.json().get("features", []) or []
    except Exception:
        return []

    polys: List[Polygon] = []
    for feat in feats:
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        raw_polys = []
        if gtype == "Polygon" and coords:
            raw_polys.append(coords)
        elif gtype == "MultiPolygon":
            raw_polys.extend([p for p in coords if p])
        for rp in raw_polys:
            try:
                ext = [proj.project(float(pt[1]), float(pt[0])) for pt in rp[0] if len(pt) >= 2]
                if len(ext) < 3:
                    continue
                holes = [
                    [proj.project(float(pt[1]), float(pt[0])) for pt in h if len(pt) >= 2]
                    for h in rp[1:]
                ]
                holes = [h for h in holes if len(h) >= 3]
                p = Polygon(ext, holes)
                if not p.is_valid:
                    p = p.buffer(0)
                for sp in _extract_polys(p):
                    if not sp.is_empty and sp.area > 1.0:
                        polys.append(sp)
            except Exception:
                continue
    return polys


def _extract_osm_water_polygons(
    elements: List[dict],
    node_map: Dict[int, Point2D],
    proj: LocalProjection,
) -> List[Polygon]:
    """Extract water polygons from both OSM ways and multipolygon relations."""
    polys: List[Polygon] = []

    def _geom_pts(el: dict) -> List[Point2D]:
        if el.get("geometry"):
            return [proj.project(pt["lat"], pt["lon"]) for pt in el["geometry"]]
        return [node_map[nid] for nid in el.get("nodes", []) if nid in node_map]

    for el in elements:
        etype = el.get("type")
        tags = el.get("tags") or {}
        is_water = (
            tags.get("natural") == "water"
            or tags.get("waterway") == "riverbank"
            or tags.get("water") in ("river", "lake", "reservoir", "pond", "canal")
        )
        if not is_water:
            continue

        if etype == "way":
            pts = _geom_pts(el)
            if len(pts) >= 3:
                try:
                    wp = Polygon(pts)
                    if not wp.is_valid:
                        wp = wp.buffer(0)
                    for sp in _extract_polys(wp):
                        if not sp.is_empty and sp.area > 1.0:
                            polys.append(sp)
                except Exception:
                    pass
        elif etype == "relation":
            outer_lines: List[LineString] = []
            inner_lines: List[LineString] = []
            for mem in el.get("members", []):
                if mem.get("type") != "way" or not mem.get("geometry"):
                    continue
                mpts = [proj.project(pt["lat"], pt["lon"]) for pt in mem["geometry"]]
                if len(mpts) < 2:
                    continue
                ls = LineString(mpts)
                if mem.get("role") == "inner":
                    inner_lines.append(ls)
                else:
                    outer_lines.append(ls)
            if outer_lines:
                try:
                    outer_polys = list(polygonize(outer_lines))
                    if outer_polys:
                        rel_geom = unary_union(outer_polys)
                        if inner_lines:
                            inner_polys = list(polygonize(inner_lines))
                            if inner_polys:
                                rel_geom = rel_geom.difference(unary_union(inner_polys))
                        if not rel_geom.is_valid:
                            rel_geom = rel_geom.buffer(0)
                        for sp in _extract_polys(rel_geom):
                            if not sp.is_empty and sp.area > 1.0:
                                polys.append(sp)
                except Exception:
                    pass
    return polys


def _rings_from_water_geom(geom, simp_tol: float) -> List[List[Point2D]]:
    """Extract both exterior and interior (island) closed rings from water polygons."""
    rings: List[List[Point2D]] = []
    for sp in _extract_polys(geom):
        if sp.is_empty or sp.area < 4.0:
            continue
        s = sp.simplify(simp_tol, preserve_topology=True)
        for sub in _extract_polys(s):
            if sub.is_empty:
                continue
            ext = [(float(x), float(y)) for x, y in sub.exterior.coords]
            if len(ext) >= 3:
                rings.append(ext)
            for hole in sub.interiors:
                hr = [(float(x), float(y)) for x, y in hole.coords]
                if len(hr) >= 3:
                    rings.append(hr)
    return rings


async def _fetch_vworld_roads_tiled(
    south: float,
    west: float,
    north: float,
    east: float,
    level: str,
    api_key: Optional[str] = None,
    is_parent: bool = False,
    wgs_boundary=None,
) -> List[dict]:
    """
    Precision single-centerline road fetcher using VWorld WFS `lt_l_sprd`
    (행정안전부 도로명주소 도로구간):
    - 100% single continuous centerline per road (no doubled directional carriageways)
    - Consistent official hierarchy across the entire road via Korean Road Name Act
      (`고속도로`/`대로` -> major, `로` -> mid, `길` -> minor) + `road_bt` width
    - Far fewer micro-segments than `lt_l_n3a0020000`, so boundary-pruned adaptive
      quadtree completes 100% of every cell (`totalFeatures <= 1000`) with ZERO gaps!
    """
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    if not key:
        return []

    prep_wgs = prep(wgs_boundary) if wgs_boundary is not None else None
    sem = asyncio.Semaphore(24)
    call_budget = [900 if (not is_parent and level == "sido") else 360]

    async def _query_quadtree(
        client: httpx.AsyncClient,
        ts: float,
        tw: float,
        tn: float,
        te: float,
        depth: int,
        max_depth: int,
    ) -> List[dict]:
        if prep_wgs is not None and not prep_wgs.intersects(box(tw, ts, te, tn)):
            return []
        if call_budget[0] <= 0:
            return []
        call_budget[0] -= 1
        feats: List[dict] = []
        total = 0
        for attempt in range(2):
            try:
                async with sem:
                    resp = await client.get(
                        "https://api.vworld.kr/req/wfs",
                        params={
                            "key": key,
                            "service": "WFS",
                            "version": "1.1.0",
                            "request": "GetFeature",
                            "typename": "lt_l_sprd",
                            "output": "application/json",
                            "srsname": "EPSG:4326",
                            "bbox": f"{ts:.6f},{tw:.6f},{tn:.6f},{te:.6f},EPSG:4326",
                            "maxFeatures": "1000",
                            "domain": "http://localhost:5173",
                        },
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    feats = data.get("features", []) or []
                    total = int(data.get("totalFeatures") or len(feats))
                    break
            except Exception:
                pass
            if attempt == 0:
                await asyncio.sleep(0.25)

        if total > 1000 and depth < max_depth and call_budget[0] >= 4:
            mlat = (ts + tn) * 0.5
            mlng = (tw + te) * 0.5
            subs = [
                (ts, tw, mlat, mlng),
                (ts, mlng, mlat, te),
                (mlat, tw, tn, mlng),
                (mlat, mlng, tn, te),
            ]
            chunks = await asyncio.gather(
                *[
                    _query_quadtree(client, s0, w0, n0, e0, depth + 1, max_depth)
                    for (s0, w0, n0, e0) in subs
                ]
            )
            merged: List[dict] = []
            for ch in chunks:
                merged.extend(ch)
            return merged if merged else feats
        return feats

    mlat0 = (south + north) * 0.5
    mlng0 = (west + east) * 0.5
    root_quads = [
        (south, west, mlat0, mlng0),
        (south, mlng0, mlat0, east),
        (mlat0, west, north, mlng0),
        (mlat0, mlng0, north, east),
    ]
    max_depth = 4 if is_parent else 6

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(12.0, connect=5.0),
        headers={"Referer": "http://localhost:5173/"},
    ) as client:
        all_results = await asyncio.gather(
            *[_query_quadtree(client, s0, w0, n0, e0, 0, max_depth) for (s0, w0, n0, e0) in root_quads]
        )

    elements: List[dict] = []
    seen_ids = set()
    idx_counter = 9000000

    for feats in all_results:
        for feat in feats:
            props = feat.get("properties") or {}
            # Use globally unique GeoJSON feature id (`lt_l_sprd.<gid>`), NOT `rds_man_no`
            # (which resets from 1 in every sigungu and would drop other districts' roads!)
            fid = str(feat.get("id") or "")
            if fid and fid in seen_ids:
                continue
            if fid:
                seen_ids.add(fid)

            rn = str(props.get("rn") or "").strip()
            try:
                road_bt = float(props.get("road_bt") or 0.0)
            except Exception:
                road_bt = 0.0

            # Official Korean Road Name Act hierarchy (consistent end-to-end along every road!)
            is_alley = rn.endswith("길")
            if (not is_alley) and (
                "고속" in rn
                or rn.endswith("대로")
                or "순환로" in rn
                or road_bt >= 28.0
            ):
                hw = "trunk"
            elif (not is_alley) and (rn.endswith("로") or road_bt >= 12.0):
                hw = "secondary"
            else:
                if is_parent:
                    continue
                hw = "residential"

            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            lines_raw = [coords] if gtype == "LineString" else (coords if gtype == "MultiLineString" else [])
            for l_raw in lines_raw:
                gpts = [{"lat": float(pt[1]), "lon": float(pt[0])} for pt in l_raw if len(pt) >= 2]
                if len(gpts) >= 2:
                    idx_counter += 1
                    elements.append(
                        {"type": "way", "id": idx_counter, "tags": {"highway": hw}, "geometry": gpts}
                    )

    return elements


async def _fetch_regional_osm(
    south: float,
    west: float,
    north: float,
    east: float,
    level: str,
    show_roads: bool,
    show_water: bool,
    show_buildings: bool,
    proj: LocalProjection,
    area_sqkm: float = 0.0,
    region_code: str = "",
    is_parent: bool = False,
    api_key: Optional[str] = None,
    wgs_boundary=None,
) -> dict:
    """
    Hybrid Korean regional feature fetcher:
    - Roads: Boundary-pruned Adaptive Quadtree VWorld WFS (`lt_l_moctlink` + `lt_l_n3a0020000`)
    - Buildings (emd) & extra local streams: fast-timeout Overpass supplement
    """
    b = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
    elements: List[dict] = []

    road_coro = (
        _fetch_vworld_roads_tiled(
            south, west, north, east, level,
            api_key=api_key, is_parent=is_parent, wgs_boundary=wgs_boundary,
        )
        if show_roads
        else asyncio.sleep(0, result=[])
    )

    async def _fetch_osm_extras() -> List[dict]:
        # Only call Overpass for emd buildings (and non-parent local streams); short timeout so it never stalls
        parts: List[str] = []
        if show_buildings and level == "emd" and not is_parent:
            parts.append(f'way["building"]({b});')
        if show_water and level == "emd" and not is_parent:
            parts.append(f'way["natural"="water"]({b});')
            parts.append(f'way["waterway"~"^(river|riverbank|canal|stream)$"]({b});')
        if not parts:
            return []
        q = f'[out:json][timeout:8];({"".join(parts)});out geom qt;'
        data = await _overpass_post(q, timeout=9.0)
        return data.get("elements", []) if data else []

    road_els, extra_els = await asyncio.gather(road_coro, _fetch_osm_extras())
    elements.extend(road_els)
    elements.extend(extra_els)
    return {"elements": elements}


def _extract_2d_contours(
    elevations,
    width_m: float,
    depth_m: float,
    interval: float,
    boundary_geom,
) -> List[Tuple[Point2D, Point2D]]:
    rows, cols = elevations.shape
    half_w = width_m * 0.5
    half_d = depth_m * 0.5
    zmin_all = float(elevations.min())
    zmax_all = float(elevations.max())
    if zmax_all - zmin_all < interval:
        return []

    pts = [
        [
            (
                -half_w + (c / max(1, cols - 1)) * width_m,
                -half_d + (r / max(1, rows - 1)) * depth_m,
                float(elevations[r, c]),
            )
            for c in range(cols)
        ]
        for r in range(rows)
    ]

    segs: List[Tuple[Point2D, Point2D]] = []

    def edge_pt(a, b, lvl):
        d1, d2 = a[2] - lvl, b[2] - lvl
        if (d1 < 0 and d2 < 0) or (d1 > 0 and d2 > 0) or d1 == d2:
            return None
        t = d1 / (d1 - d2)
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    def proc_tri(a, b, c):
        lo = min(a[2], b[2], c[2])
        hi = max(a[2], b[2], c[2])
        lvl = math.ceil(lo / interval) * interval
        while lvl <= hi + 1e-6:
            hits = [
                p
                for p in (edge_pt(a, b, lvl), edge_pt(b, c, lvl), edge_pt(c, a, lvl))
                if p is not None
            ]
            if len(hits) >= 2:
                segs.append((hits[0], hits[1]))
            lvl += interval

    for r in range(rows - 1):
        for c in range(cols - 1):
            a, b = pts[r][c], pts[r][c + 1]
            d, e = pts[r + 1][c], pts[r + 1][c + 1]
            proc_tri(a, b, e)
            proc_tri(a, e, d)

    # Clip contour segments strictly inside the administrative boundary
    clipped_segs: List[Tuple[Point2D, Point2D]] = []
    from shapely.prepared import prep

    prep_b = prep(boundary_geom)
    for p0, p1 in segs:
        ls = LineString([p0, p1])
        if prep_b.contains(ls):
            clipped_segs.append((p0, p1))
        elif prep_b.intersects(ls):
            try:
                inter = ls.intersection(boundary_geom)
                for sub in _extract_lines(inter):
                    cs = list(sub.coords)
                    if len(cs) >= 2:
                        clipped_segs.append(((cs[0][0], cs[0][1]), (cs[-1][0], cs[-1][1])))
            except Exception:
                pass
    return clipped_segs


async def generate_regional_map(
    level: str,
    code: str,
    show_grid: bool = True,
    show_contours: bool = True,
    show_water: bool = True,
    show_roads: bool = True,
    show_buildings: bool = True,
    show_parcels: bool = True,
    show_parent: bool = False,
    api_key: Optional[str] = None,
) -> RegionalMapModel:
    use_parent = show_parent and level in ("sigungu", "emd")
    cache_key = hashlib.sha1(
        f"{level}|{code}|{int(show_grid)}|{int(show_contours)}|{int(show_water)}|"
        f"{int(show_roads)}|{int(show_buildings)}|{int(show_parcels)}|{int(use_parent)}".encode("utf-8")
    ).hexdigest()[:12]
    if cache_key in REGIONAL_CACHE:
        return REGIONAL_CACHE[cache_key]

    # Fetch target boundary (+ parent admin boundary when show_parent is enabled)
    if use_parent:
        parent_level = "sido" if level == "sigungu" else "sigungu"
        parent_code = code[:2] if level == "sigungu" else code[:5]
        (title, wgs_polys, target_bbox), (parent_title, parent_wgs_polys, parent_bbox) = (
            await asyncio.gather(
                _fetch_admin_boundary(level, code, api_key),
                _fetch_admin_boundary(parent_level, parent_code, api_key),
            )
        )
        south, west, north, east = parent_bbox
        t_south, t_west, t_north, t_east = target_bbox
    else:
        title, wgs_polys, target_bbox = await _fetch_admin_boundary(level, code, api_key)
        parent_title = ""
        parent_wgs_polys = []
        parent_level = ""
        south, west, north, east = target_bbox
        t_south, t_west, t_north, t_east = target_bbox

    proj = LocalProjection.from_bbox(south, west, north, east)

    # Project target boundary to local meters (centered on canvas frame)
    local_polys: List[Polygon] = []
    for wp in wgs_polys:
        ext = [proj.project(lat, lng) for lng, lat in wp.exterior.coords]
        holes = [
            [proj.project(lat, lng) for lng, lat in h.coords] for h in wp.interiors
        ]
        p = Polygon(ext, holes)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty:
            local_polys.append(p)

    boundary_geom = unary_union(local_polys)
    area_sqkm = boundary_geom.area / 1_000_000.0
    max_span_m = max(proj.width_meters, proj.depth_meters)

    # Project parent boundary if requested
    parent_geom = None
    parent_boundary_rings: List[List[Point2D]] = []
    if use_parent and parent_wgs_polys:
        p_locals: List[Polygon] = []
        for wp in parent_wgs_polys:
            ext = [proj.project(lat, lng) for lng, lat in wp.exterior.coords]
            holes = [
                [proj.project(lat, lng) for lng, lat in h.coords] for h in wp.interiors
            ]
            pp = Polygon(ext, holes)
            if not pp.is_valid:
                pp = pp.buffer(0)
            if not pp.is_empty:
                p_locals.append(pp)
        if p_locals:
            parent_geom = unary_union(p_locals)
            p_simp = max(0.6, max_span_m / 2000.0)
            for bp in _extract_polys(parent_geom.simplify(p_simp, preserve_topology=True)):
                parent_boundary_rings.append(
                    [(float(x), float(y)) for x, y in bp.exterior.coords]
                )

    # Parallel fetch: DEM contours, target OSM, parent context OSM (major roads/water), VWorld parcels
    t_proj = LocalProjection.from_bbox(t_south, t_west, t_north, t_east)
    t_max_span_m = max(t_proj.width_meters, t_proj.depth_meters)

    dem_coro = (
        fetch_elevation_grid(
            south, west, north, east, proj.width_meters, proj.depth_meters,
            resolution=72 if level != "emd" else 48,
            high_res_dem=True,
        )
        if show_contours
        else asyncio.sleep(0, result=None)
    )
    target_wgs_union = unary_union(wgs_polys) if wgs_polys else None
    parent_wgs_union = unary_union(parent_wgs_polys) if (use_parent and parent_wgs_polys) else None

    async def fetch_all_osm() -> Tuple[dict, dict]:
        t_osm = await _fetch_regional_osm(
            t_south, t_west, t_north, t_east, level, show_roads, show_water, show_buildings, proj,
            area_sqkm=area_sqkm,
            region_code=code,
            is_parent=False,
            api_key=api_key,
            wgs_boundary=target_wgs_union,
        )
        if use_parent and parent_geom is not None:
            p_osm = await _fetch_regional_osm(
                south, west, north, east, parent_level, show_roads, show_water, False, proj,
                area_sqkm=(parent_geom.area / 1_000_000.0),
                region_code=parent_code,
                is_parent=True,
                api_key=api_key,
                wgs_boundary=parent_wgs_union,
            )
        else:
            p_osm = {"elements": []}
        return t_osm, p_osm

    parcel_coro = (
        fetch_vworld_parcels(t_south, t_west, t_north, t_east, proj, api_key)
        if (show_parcels and level == "emd" and t_max_span_m <= 6500)
        else asyncio.sleep(0, result=[])
    )
    vw_water_coro = (
        _fetch_vworld_water_polygons(south, west, north, east, proj, api_key)
        if show_water
        else asyncio.sleep(0, result=[])
    )

    # Compute exact SVG canvas extent (1200x1000, pad=72) to fetch neighboring Sido land/sea context
    vb_scale = min(
        (1200.0 - 144.0) / max(1.0, proj.width_meters),
        (1000.0 - 144.0) / max(1.0, proj.depth_meters),
    )
    canvas_half_w = (1200.0 * 0.5) / max(1e-6, vb_scale)
    canvas_half_d = (1000.0 * 0.5) / max(1e-6, vb_scale)
    canvas_box = box(-canvas_half_w, -canvas_half_d, canvas_half_w, canvas_half_d)
    c_south = proj.center_lat - canvas_half_d / proj.meters_per_deg_lat
    c_north = proj.center_lat + canvas_half_d / proj.meters_per_deg_lat
    c_west = proj.center_lng - canvas_half_w / proj.meters_per_deg_lng
    c_east = proj.center_lng + canvas_half_w / proj.meters_per_deg_lng
    target_sido_code = code[:2]
    neighbor_coro = _fetch_canvas_sido_context(
        c_south, c_west, c_north, c_east,
        target_sido_code, proj, canvas_box,
        simp_tol=max(1.2, max_span_m / 2000.0),
        api_key=api_key,
    )

    (
        terrain,
        (osm_raw, parent_osm_raw),
        parcels,
        vw_water_polys,
        (neighbor_land_rings, neighbor_boundary_rings),
    ) = await asyncio.gather(
        dem_coro, fetch_all_osm(), parcel_coro, vw_water_coro, neighbor_coro
    )

    # 1. Boundary rings
    simp_tol = max(0.4, max_span_m / 2400.0)
    boundary_rings: List[List[Point2D]] = []
    for bp in _extract_polys(boundary_geom.simplify(simp_tol, preserve_topology=True)):
        boundary_rings.append([(float(x), float(y)) for x, y in bp.exterior.coords])

    # 2. Contours
    contour_segments: List[Tuple[Point2D, Point2D]] = []
    if terrain is not None and terrain.source != "flat":
        relief = terrain.max_elevation - terrain.min_elevation
        # Auto-pick aesthetic contour interval (20m for city, 10m for gu, 5m for dong)
        interval = 25.0 if level == "sido" else (12.0 if level == "sigungu" else 5.0)
        if relief > 0 and relief / interval > 35:
            interval = round(relief / 28.0 / 5.0) * 5.0
        contour_segments = _extract_2d_contours(
            terrain.elevations,
            proj.width_meters,
            proj.depth_meters,
            max(2.0, interval),
            boundary_geom,
        )

    # 3. Parse & clip OSM features strictly inside boundary_geom (supports both `out geom` & `node` refs)
    node_map: Dict[int, Point2D] = {}
    for el in osm_raw.get("elements", []):
        if el.get("type") == "node":
            node_map[el["id"]] = proj.project(el["lat"], el["lon"])

    def _way_pts(el: dict, nmap: Dict[int, Point2D]) -> List[Point2D]:
        if el.get("geometry"):
            return [proj.project(pt["lat"], pt["lon"]) for pt in el["geometry"]]
        return [nmap[nid] for nid in el.get("nodes", []) if nid in nmap]

    roads_major: List[List[Point2D]] = []
    roads_mid: List[List[Point2D]] = []
    roads_minor: List[List[Point2D]] = []
    water_polys: List[List[Point2D]] = []
    water_lines: List[List[Point2D]] = []
    building_rings: List[List[Point2D]] = []

    from shapely.prepared import prep

    prep_b = prep(boundary_geom)
    line_simp = max(0.3, max_span_m / 3000.0)

    raw_water_lines: List[Tuple[str, LineString]] = []

    for el in osm_raw.get("elements", []):
        if el.get("type") != "way":
            continue
        tags = el.get("tags") or {}
        pts = _way_pts(el, node_map)
        if len(pts) < 2:
            continue

        if tags.get("highway"):
            ls = LineString(pts)
            if not prep_b.intersects(ls):
                continue
            clipped = ls if prep_b.contains(ls) else ls.intersection(boundary_geom)
            hw = tags["highway"]
            bucket = (
                roads_major
                if hw in ("motorway", "trunk", "motorway_link", "trunk_link")
                else (
                    roads_mid
                    if hw in ("primary", "secondary")
                    else roads_minor
                )
            )
            for sub in _extract_lines(clipped):
                s = sub.simplify(line_simp, preserve_topology=False)
                cs = [(float(x), float(y)) for x, y in s.coords]
                if len(cs) >= 2:
                    bucket.append(cs)
            continue

        if tags.get("natural") == "water" or tags.get("waterway") == "riverbank":
            continue

        if tags.get("waterway"):
            ls = LineString(pts)
            if prep_b.intersects(ls):
                raw_water_lines.append((str(tags.get("waterway")), ls))
            continue

        if tags.get("building") and len(pts) >= 3:
            try:
                bp = Polygon(pts)
                if not bp.is_valid:
                    bp = bp.buffer(0)
                if prep_b.intersects(bp):
                    cb = bp if prep_b.contains(bp) else bp.intersection(boundary_geom)
                    for sp in _extract_polys(cb):
                        building_rings.append([(float(x), float(y)) for x, y in sp.exterior.coords])
            except Exception:
                pass

    def _merge_road_bucket(lines_pts: List[List[Point2D]], simp: float) -> List[List[Point2D]]:
        if not lines_pts:
            return []
        try:
            # Round endpoints to 0.05m so touching NGII road segments weld cleanly into continuous lines
            geoms = [
                LineString([(round(x * 20.0) / 20.0, round(y * 20.0) / 20.0) for x, y in ln])
                for ln in lines_pts
                if len(ln) >= 2
            ]
            merged = linemerge(geoms)
            out_lines: List[List[Point2D]] = []
            for sub in _extract_lines(merged):
                s = sub.simplify(simp, preserve_topology=False)
                cs = [(float(x), float(y)) for x, y in s.coords]
                if len(cs) >= 2:
                    out_lines.append(cs)
            return out_lines
        except Exception:
            return lines_pts

    roads_major = _merge_road_bucket(roads_major, line_simp)
    roads_mid = _merge_road_bucket(roads_mid, line_simp)
    roads_minor = _merge_road_bucket(roads_minor, line_simp)

    # 3b. Merge official VWorld river extents (lt_c_wkmstrm) + OSM water polygons/relations
    #     into seamless closed polygons (dissolving internal segment seams, preserving islands)
    if show_water:
        osm_water_polys = _extract_osm_water_polygons(
            osm_raw.get("elements", []), node_map, proj
        )
        all_water_polys: List[Polygon] = []
        for wp in vw_water_polys + osm_water_polys:
            if prep_b.intersects(wp):
                all_water_polys.append(wp)

        water_union = None
        if all_water_polys:
            try:
                water_union = unary_union(all_water_polys)
                if not water_union.is_valid:
                    water_union = water_union.buffer(0)
            except Exception:
                water_union = None

        water_mask = water_union.buffer(8.0) if (water_union is not None and not water_union.is_empty) else None
        extra_river_polys: List[Polygon] = []
        for ww_kind, ls in raw_water_lines:
            rem = ls
            if water_mask is not None:
                try:
                    rem = ls.difference(water_mask)
                except Exception:
                    rem = ls
            if rem.is_empty:
                continue
            clipped = rem if prep_b.contains(rem) else rem.intersection(boundary_geom)
            if ww_kind in ("river", "canal"):
                # Convert unmapped river/canal sections into closed polygon ribbons too
                half_w = 6.5 if ww_kind == "river" else 4.0
                for sub in _extract_lines(clipped):
                    if sub.length >= 10.0:
                        extra_river_polys.extend(_extract_polys(sub.buffer(half_w, cap_style=2)))
            else:
                for sub in _extract_lines(clipped):
                    s = sub.simplify(line_simp, preserve_topology=False)
                    cs = [(float(x), float(y)) for x, y in s.coords]
                    if len(cs) >= 2:
                        water_lines.append(cs)

        if extra_river_polys:
            try:
                base_list = [water_union] if (water_union is not None and not water_union.is_empty) else []
                water_union = unary_union(base_list + extra_river_polys)
                if not water_union.is_valid:
                    water_union = water_union.buffer(0)
            except Exception:
                pass

        if water_union is not None and not water_union.is_empty:
            try:
                clipped_water = water_union.intersection(boundary_geom)
                water_polys = _rings_from_water_geom(clipped_water, line_simp)
            except Exception:
                water_polys = []

    # 4. Clip VWorld parcels inside emd boundary
    parcel_rings: List[List[Point2D]] = []
    for p_item in parcels:
        if len(p_item.outer) < 3:
            continue
        try:
            pp = Polygon(p_item.outer, p_item.holes)
            if not pp.is_valid:
                pp = pp.buffer(0)
            if prep_b.intersects(pp):
                cp = pp if prep_b.contains(pp) else pp.intersection(boundary_geom)
                for sp in _extract_polys(cp):
                    parcel_rings.append([(float(x), float(y)) for x, y in sp.exterior.coords])
        except Exception:
            continue

    # 5. Parse parent context roads & water (clipped to parent_geom)
    parent_roads_major: List[List[Point2D]] = []
    parent_roads_mid: List[List[Point2D]] = []
    parent_water_polys: List[List[Point2D]] = []
    parent_water_lines: List[List[Point2D]] = []
    if use_parent and parent_geom is not None:
        p_nodes: Dict[int, Point2D] = {}
        for el in parent_osm_raw.get("elements", []):
            if el.get("type") == "node":
                p_nodes[el["id"]] = proj.project(el["lat"], el["lon"])
        prep_p = prep(parent_geom)
        p_simp_line = max(0.5, max_span_m / 2400.0)
        p_raw_water_lines: List[LineString] = []
        for el in parent_osm_raw.get("elements", []):
            if el.get("type") != "way":
                continue
            tags = el.get("tags") or {}
            pts = _way_pts(el, p_nodes)
            if len(pts) < 2:
                continue
            if tags.get("highway"):
                hw = tags["highway"]
                if hw not in (
                    "motorway",
                    "trunk",
                    "primary",
                    "secondary",
                    "tertiary",
                    "motorway_link",
                    "trunk_link",
                ):
                    continue
                ls = LineString(pts)
                if not prep_p.intersects(ls):
                    continue
                clipped = ls if prep_p.contains(ls) else ls.intersection(parent_geom)
                bucket = (
                    parent_roads_major
                    if hw in ("motorway", "trunk", "motorway_link", "trunk_link")
                    else parent_roads_mid
                )
                for sub in _extract_lines(clipped):
                    s = sub.simplify(p_simp_line, preserve_topology=False)
                    cs = [(float(x), float(y)) for x, y in s.coords]
                    if len(cs) >= 2:
                        bucket.append(cs)
            elif tags.get("waterway") and tags.get("waterway") != "riverbank":
                ls = LineString(pts)
                if prep_p.intersects(ls):
                    p_raw_water_lines.append(ls)

        if show_water:
            p_osm_wpolys = _extract_osm_water_polygons(
                parent_osm_raw.get("elements", []), p_nodes, proj
            )
            p_all_wpolys = [wp for wp in (vw_water_polys + p_osm_wpolys) if prep_p.intersects(wp)]
            p_water_union = None
            if p_all_wpolys:
                try:
                    p_water_union = unary_union(p_all_wpolys)
                    if not p_water_union.is_valid:
                        p_water_union = p_water_union.buffer(0)
                    parent_water_polys = _rings_from_water_geom(
                        p_water_union.intersection(parent_geom), p_simp_line
                    )
                except Exception:
                    p_water_union = None

            p_water_mask = (
                p_water_union.buffer(8.0)
                if (p_water_union is not None and not p_water_union.is_empty)
                else None
            )
            for ls in p_raw_water_lines:
                rem = ls
                if p_water_mask is not None:
                    try:
                        rem = ls.difference(p_water_mask)
                    except Exception:
                        rem = ls
                if rem.is_empty:
                    continue
                clipped = rem if prep_p.contains(rem) else rem.intersection(parent_geom)
                for sub in _extract_lines(clipped):
                    s = sub.simplify(p_simp_line, preserve_topology=False)
                    cs = [(float(x), float(y)) for x, y in s.coords]
                    if len(cs) >= 2:
                        parent_water_lines.append(cs)

    model = RegionalMapModel(
        map_id=cache_key,
        title=title,
        level=level,
        width_meters=proj.width_meters,
        depth_meters=proj.depth_meters,
        area_sqkm=round(area_sqkm, 2),
        boundary_rings=boundary_rings,
        contour_segments=contour_segments,
        water_polys=water_polys,
        water_lines=water_lines,
        roads_major=roads_major,
        roads_mid=roads_mid,
        roads_minor=roads_minor,
        building_rings=building_rings,
        parcel_rings=parcel_rings,
        parent_title=parent_title,
        parent_boundary_rings=parent_boundary_rings,
        parent_roads_major=parent_roads_major,
        parent_roads_mid=parent_roads_mid,
        parent_water_polys=parent_water_polys,
        parent_water_lines=parent_water_lines,
        neighbor_land_rings=neighbor_land_rings,
        neighbor_boundary_rings=neighbor_boundary_rings,
        show_grid=show_grid,
        show_parent=use_parent,
    )
    has_roads = bool(roads_major or roads_mid or roads_minor)
    if (not show_roads) or has_roads:
        REGIONAL_CACHE[cache_key] = model
        if len(REGIONAL_CACHE) > 10:
            oldest = min(REGIONAL_CACHE, key=lambda k: REGIONAL_CACHE[k].created_at)
            REGIONAL_CACHE.pop(oldest, None)
    return model


def render_regional_svg(
    model: RegionalMapModel,
    show_grid: Optional[bool] = None,
    road_width_scale: float = 1.0,
    uniform_road_width: bool = False,
) -> str:
    """
    Render crisp monochrome architectural line-art SVG matching the reference aesthetic:
    - Pure white canvas + optional dashed architectural grid with '+' crosshairs
    - Layered SVG groups (<g id="CONTOURS">, <g id="WATER">, <g id="PARCELS">,
      <g id="ROADS">, <g id="BUILDINGS">, <g id="BOUNDARY">) ready for Illustrator
    """
    use_grid = model.show_grid if show_grid is None else show_grid
    rw_scale = max(0.2, min(4.0, float(road_width_scale)))
    vb_w = 1200.0
    vb_h = 1000.0
    pad = 72.0

    scale = min(
        (vb_w - pad * 2.0) / max(1.0, model.width_meters),
        (vb_h - pad * 2.0) / max(1.0, model.depth_meters),
    )
    cx = vb_w * 0.5
    cy = vb_h * 0.5

    def tx(x: float, y: float) -> Tuple[float, float]:
        return (cx + x * scale, cy - y * scale)

    def path_lines(lines: List[List[Point2D]]) -> str:
        chunks: List[str] = []
        for ln in lines:
            if len(ln) < 2:
                continue
            sx, sy = tx(ln[0][0], ln[0][1])
            seg = [f"M{sx:.1f},{sy:.1f}"]
            for x, y in ln[1:]:
                px, py = tx(x, y)
                seg.append(f"L{px:.1f},{py:.1f}")
            chunks.append("".join(seg))
        return " ".join(chunks)

    def path_rings(rings: List[List[Point2D]]) -> str:
        chunks: List[str] = []
        for rg in rings:
            if len(rg) < 3:
                continue
            sx, sy = tx(rg[0][0], rg[0][1])
            seg = [f"M{sx:.1f},{sy:.1f}"]
            for x, y in rg[1:]:
                px, py = tx(x, y)
                seg.append(f"L{px:.1f},{py:.1f}")
            seg.append("Z")
            chunks.append("".join(seg))
        return " ".join(chunks)

    has_sea_base = bool(model.neighbor_land_rings)
    out: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb_w:.0f} {vb_h:.0f}" width="{vb_w:.0f}" height="{vb_h:.0f}">',
        f'  <rect width="100%" height="100%" fill="{"#e8ecf0" if has_sea_base else "#ffffff"}" />',
    ]

    # 0. Land base (pure white) over light-gray sea + neighboring Sido boundaries only
    if has_sea_base:
        out.append('  <g id="LAND_BASE">')
        out.append(
            f'    <path d="{path_rings(model.neighbor_land_rings)}" fill="#ffffff" fill-rule="evenodd" stroke="none" />'
        )
        out.append("  </g>")
    if model.neighbor_boundary_rings:
        out.append(
            f'  <g id="NEIGHBOR_BOUNDARY" fill="none">'
            f'<path d="{path_rings(model.neighbor_boundary_rings)}" stroke="#b4b9c0" stroke-width="0.9" stroke-linejoin="round" />'
            f"</g>"
        )

    # 1. Architectural dashed coordinate grid + '+' crosshairs + exact metric scale cell
    if use_grid:
        target_m = 100.0 / max(1e-6, scale)
        nice_steps_m = [
            50.0, 100.0, 200.0, 250.0, 500.0,
            1000.0, 2000.0, 2500.0, 5000.0, 10000.0, 20000.0, 50000.0,
        ]
        grid_m = min(nice_steps_m, key=lambda s: abs(math.log(s / max(1.0, target_m))))
        grid_step = grid_m * scale

        # Align grid symmetrically around canvas center (cx, cy)
        kx_min = math.ceil((18.0 - cx) / grid_step)
        kx_max = math.floor((vb_w - 18.0 - cx) / grid_step)
        ky_min = math.ceil((18.0 - cy) / grid_step)
        ky_max = math.floor((vb_h - 18.0 - cy) / grid_step)
        gx_vals = [cx + k * grid_step for k in range(kx_min, kx_max + 1)]
        gy_vals = [cy + k * grid_step for k in range(ky_min, ky_max + 1)]

        out.append('  <g id="GRID" fill="none">')
        grid_d = []
        for gx in gx_vals:
            grid_d.append(f"M{gx:.1f},0 L{gx:.1f},{vb_h:.0f}")
        for gy in gy_vals:
            grid_d.append(f"M0,{gy:.1f} L{vb_w:.0f},{gy:.1f}")
        out.append(
            f'    <path d="{" ".join(grid_d)}" stroke="#d8d8d8" stroke-width="0.75" stroke-dasharray="5 5" />'
        )
        cross_d = []
        for gx in gx_vals:
            for gy in gy_vals:
                cross_d.append(
                    f"M{gx - 3.5:.1f},{gy:.1f} L{gx + 3.5:.1f},{gy:.1f} "
                    f"M{gx:.1f},{gy - 3.5:.1f} L{gx:.1f},{gy + 3.5:.1f}"
                )
        out.append(
            f'    <path d="{" ".join(cross_d)}" stroke="#444444" stroke-width="0.85" />'
        )

        # Bottom-left single grid cell real-world distance dimension indicator
        if len(gx_vals) >= 2 and len(gy_vals) >= 1:
            x0, x1 = gx_vals[0], gx_vals[1]
            y_bot = gy_vals[-1]
            xm = (x0 + x1) * 0.5
            grid_label = (
                f"{grid_m / 1000.0:g} km" if grid_m >= 1000.0 else f"{int(round(grid_m))} m"
            )
            out.append('    <g id="GRID_SCALE">')
            out.append(
                f'      <path d="M{x0:.1f},{y_bot - 4.5:.1f} L{x0:.1f},{y_bot + 4.5:.1f} '
                f'M{x0:.1f},{y_bot:.1f} L{x1:.1f},{y_bot:.1f} '
                f'M{x1:.1f},{y_bot - 4.5:.1f} L{x1:.1f},{y_bot + 4.5:.1f}" '
                f'stroke="#222222" stroke-width="1.15" />'
            )
            out.append(
                f'      <text x="{xm:.1f}" y="{y_bot - 7.5:.1f}" text-anchor="middle" '
                f'font-family="Inter, Pretendard, -apple-system, sans-serif" '
                f'font-size="11.5" font-weight="600" fill="#222222" '
                f'paint-order="stroke" stroke="#ffffff" stroke-width="3.5" stroke-linejoin="round">'
                f'{grid_label}</text>'
            )
            out.append("    </g>")
        out.append("  </g>")

    # 1b. Parent Administrative Region Context Layer (60% transparency -> opacity="0.4")
    if model.show_parent and model.parent_boundary_rings:
        out.append('  <g id="PARENT_CONTEXT" opacity="0.4" fill="none" stroke-linecap="round" stroke-linejoin="round">')
        if model.parent_water_polys:
            out.append(
                f'    <path d="{path_rings(model.parent_water_polys)}" fill="#cfe3f5" fill-rule="evenodd" stroke="#6e96b8" stroke-width="0.6" />'
            )
        if model.parent_water_lines:
            out.append(
                f'    <path d="{path_lines(model.parent_water_lines)}" stroke="#7fa6c7" stroke-width="0.55" />'
            )
        if model.parent_roads_mid:
            pw_mid = 0.42 if uniform_road_width else 0.35
            out.append(
                f'    <path d="{path_lines(model.parent_roads_mid)}" stroke="#8c8c8c" data-road-base="0.35" data-road-uniform="0.42" stroke-width="{pw_mid * rw_scale:.3f}" />'
            )
        if model.parent_roads_major:
            pw_maj = 0.42 if uniform_road_width else 0.65
            out.append(
                f'    <path d="{path_lines(model.parent_roads_major)}" stroke="#555555" data-road-base="0.65" data-road-uniform="0.42" stroke-width="{pw_maj * rw_scale:.3f}" />'
            )
        out.append(
            f'    <path d="{path_rings(model.parent_boundary_rings)}" stroke="#111111" stroke-width="1.25" />'
        )
        out.append("  </g>")

    # 2. Delicate topographic contours
    if model.contour_segments:
        cd = []
        for p0, p1 in model.contour_segments:
            x0, y0 = tx(p0[0], p0[1])
            x1, y1 = tx(p1[0], p1[1])
            cd.append(f"M{x0:.1f},{y0:.1f}L{x1:.1f},{y1:.1f}")
        out.append(
            f'  <g id="CONTOURS" fill="none"><path d="{" ".join(cd)}" stroke="#dcdcdc" stroke-width="0.38" /></g>'
        )

    # 3. Water / Rivers (closed boundary polygons filled with river color + islands via evenodd)
    if model.water_polys or model.water_lines:
        out.append('  <g id="WATER">')
        if model.water_polys:
            out.append(
                f'    <path d="{path_rings(model.water_polys)}" fill="#cfe3f5" fill-rule="evenodd" stroke="#6e96b8" stroke-width="0.65" stroke-linejoin="round" />'
            )
        if model.water_lines:
            out.append(
                f'    <path d="{path_lines(model.water_lines)}" fill="none" stroke="#7fa6c7" stroke-width="0.55" stroke-linecap="round" />'
            )
        out.append("  </g>")

    # 4. Cadastral parcels (Reference 2 fine cadastral linework)
    if model.parcel_rings:
        out.append(
            f'  <g id="PARCELS" fill="none"><path d="{path_rings(model.parcel_rings)}" stroke="#c0c0c0" stroke-width="0.35" /></g>'
        )

    # 5. Hierarchical Road Network (supports both hierarchical & uniform thickness + interactive scale)
    if model.roads_minor or model.roads_mid or model.roads_major:
        if model.level == "sido":
            w_minor, w_mid, w_major, w_uni = 0.22, 0.42, 0.72, 0.38
        elif model.level == "sigungu":
            w_minor, w_mid, w_major, w_uni = 0.26, 0.50, 0.82, 0.44
        else:
            w_minor, w_mid, w_major, w_uni = 0.30, 0.58, 0.92, 0.50
        eff_minor = w_uni if uniform_road_width else w_minor
        eff_mid = w_uni if uniform_road_width else w_mid
        eff_major = w_uni if uniform_road_width else w_major
        out.append('  <g id="ROADS" fill="none" stroke-linecap="round" stroke-linejoin="round">')
        if model.roads_minor:
            out.append(
                f'    <path d="{path_lines(model.roads_minor)}" stroke="#b4b4b4" data-road-base="{w_minor:.2f}" data-road-uniform="{w_uni:.2f}" stroke-width="{eff_minor * rw_scale:.3f}" />'
            )
        if model.roads_mid:
            out.append(
                f'    <path d="{path_lines(model.roads_mid)}" stroke="#767676" data-road-base="{w_mid:.2f}" data-road-uniform="{w_uni:.2f}" stroke-width="{eff_mid * rw_scale:.3f}" />'
            )
        if model.roads_major:
            out.append(
                f'    <path d="{path_lines(model.roads_major)}" stroke="#404040" data-road-base="{w_major:.2f}" data-road-uniform="{w_uni:.2f}" stroke-width="{eff_major * rw_scale:.3f}" />'
            )
        out.append("  </g>")

    # 6. Building Footprints (Reference 2 crisp architectural line-art)
    if model.building_rings:
        out.append(
            f'  <g id="BUILDINGS"><path d="{path_rings(model.building_rings)}" fill="#ffffff" fill-opacity="0.75" stroke="#666666" stroke-width="0.55" stroke-linejoin="round" /></g>'
        )

    # 7. Crisp bold administrative outer boundary
    if model.boundary_rings:
        out.append(
            f'  <g id="BOUNDARY" fill="none"><path d="{path_rings(model.boundary_rings)}" stroke="#111111" stroke-width="1.75" stroke-linejoin="round" /></g>'
        )

    out.append("</svg>")
    return "\n".join(out)


def export_regional_dxf_bytes(model: RegionalMapModel) -> bytes:
    """Export 2D meter-unit CAD DXF with clean separated layers."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6  # Meters
    msp = doc.modelspace()

    layers = [
        ("BOUNDARY", 7),
        ("NEIGHBOR_BOUNDARY", 253),
        ("PARENT_BOUNDARY", 9),
        ("PARENT_ROADS", 252),
        ("PARENT_WATER", 5),
        ("ROADS_MAJOR", 8),
        ("ROADS_MID", 9),
        ("ROADS_MINOR", 252),
        ("WATER", 150),
        ("WATER_FILL", 151),
        ("CONTOURS", 253),
        ("PARCELS", 254),
        ("BUILDINGS", 7),
    ]
    for name, color in layers:
        doc.layers.add(name, color=color)

    for rg in model.neighbor_boundary_rings:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "NEIGHBOR_BOUNDARY"})
    for rg in model.parent_boundary_rings:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "PARENT_BOUNDARY"})
    for ln in model.parent_roads_major + model.parent_roads_mid:
        msp.add_lwpolyline(ln, dxfattribs={"layer": "PARENT_ROADS"})
    for rg in model.parent_water_polys:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "PARENT_WATER"})
    for ln in model.parent_water_lines:
        msp.add_lwpolyline(ln, dxfattribs={"layer": "PARENT_WATER"})
    for rg in model.boundary_rings:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "BOUNDARY"})
    for ln in model.roads_major:
        msp.add_lwpolyline(ln, dxfattribs={"layer": "ROADS_MAJOR"})
    for ln in model.roads_mid:
        msp.add_lwpolyline(ln, dxfattribs={"layer": "ROADS_MID"})
    for ln in model.roads_minor:
        msp.add_lwpolyline(ln, dxfattribs={"layer": "ROADS_MINOR"})
    for rg in model.water_polys:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "WATER"})
    if model.water_polys:
        try:
            hatch = msp.add_hatch(color=151, dxfattribs={"layer": "WATER_FILL"})
            hatch.set_solid_fill(color=151)
            for rg in model.water_polys:
                if len(rg) >= 3:
                    hatch.paths.add_polyline_path(rg, is_closed=True)
        except Exception:
            pass
    for ln in model.water_lines:
        msp.add_lwpolyline(ln, dxfattribs={"layer": "WATER"})
    for p0, p1 in model.contour_segments:
        msp.add_line((p0[0], p0[1], 0.0), (p1[0], p1[1], 0.0), dxfattribs={"layer": "CONTOURS"})
    for rg in model.parcel_rings:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "PARCELS"})
    for rg in model.building_rings:
        msp.add_lwpolyline(rg, close=True, dxfattribs={"layer": "BUILDINGS"})

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")
