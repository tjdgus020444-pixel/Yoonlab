from __future__ import annotations

import asyncio
import base64
import csv
import io
import math
import os
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple
import httpx
from PIL import Image
import shapefile
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from .diagram_analytics import (
    build_korean_wind_rose,
    compute_dem_panels,
    compute_env_performance_panels,
    compute_road_network_panels,
    extract_tree_canopy_from_satellite,
)
from .elevation_service import fetch_elevation_grid
from .geo import LocalProjection
from .satellite_markings import fetch_satellite_image
from .vworld_service import DEFAULT_VWORLD_API_KEY, fetch_vworld_parcels

# Korean Building Act usability code prefix -> architectural diagram category
def _classify_vworld_usability(code_raw: Any, bld_nm: str = "") -> str:
    code = str(code_raw or "").strip()
    prefix = code[:2] if len(code) >= 2 else ""
    if prefix in ("01", "02"):
        return "residential"
    if prefix in ("03", "04", "07", "15", "16"):
        return "commercial"
    if prefix in ("14",):
        return "office"
    if prefix in ("05", "06", "08", "09", "10", "11", "12", "13", "23", "24"):
        return "public"
    if prefix in ("17", "18", "19", "20", "21", "22"):
        return "industrial"
    nm = (bld_nm or "").lower()
    if any(k in nm for k in ("아파트", "빌라", "주택", "오피스텔", "맨션")):
        return "residential"
    if any(k in nm for k in ("학교", "대학", "병원", "교회", "성당", "구청", "주민센터", "도서관")):
        return "public"
    if any(k in nm for k in ("상가", "마트", "호텔", "타워", "프라자", "빌딩")):
        return "commercial"
    return "other"


def _classify_zoning(ucode: str, uname: str) -> Tuple[str, str]:
    uc = (ucode or "").upper()
    un = (uname or "").strip()
    if uc.startswith("UQA13") or "준주거" in un:
        return ("res_semi", "준주거지역")
    if uc.startswith("UQA1") or "주거" in un:
        return ("res", "주거지역")
    if uc.startswith("UQA2") or "상업" in un:
        return ("com", "상업지역")
    if uc.startswith("UQA3") or "공업" in un:
        return ("ind", "공업지역")
    if uc.startswith("UQA4") or "녹지" in un:
        return ("green", "녹지지역")
    if uc.startswith("UQB") or "관리" in un:
        return ("mgmt", "관리지역")
    if uc.startswith("UQC") or "농림" in un:
        return ("agri", "농림지역")
    if uc.startswith("UQD") or "자연환경" in un:
        return ("nat", "자연환경보전")
    return ("other", un or "기타 용도지역")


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


def _poly_to_svg_path(poly: Polygon, cx: float, cy: float, scale: float) -> str:
    """
    Convert local-meter Shapely Polygon (with holes) into compact 1000x1000 SVG path `d`.
    Orients exterior rings CCW and interior courtyard holes CW so `fill-rule="nonzero"`
    fills overlapping buildings solidly without turning overlaps into white holes!
    """
    poly = orient(poly, sign=1.0)
    parts: List[str] = []

    def _ring_d(coords) -> str:
        pts = list(coords)
        if len(pts) < 3:
            return ""
        sx = cx + pts[0][0] * scale
        sy = cy - pts[0][1] * scale
        seg = [f"M{sx:.1f},{sy:.1f}"]
        for x, y in pts[1:]:
            seg.append(f"L{cx + x * scale:.1f},{cy - y * scale:.1f}")
        seg.append("Z")
        return "".join(seg)

    ext_d = _ring_d(poly.exterior.coords)
    if not ext_d:
        return ""
    parts.append(ext_d)
    for hole in poly.interiors:
        hd = _ring_d(hole.coords)
        if hd:
            parts.append(hd)
    return " ".join(parts)


async def _fetch_wfs_quad(
    client: httpx.AsyncClient,
    layer: str,
    south: float,
    west: float,
    north: float,
    east: float,
    key: str,
    grid_n: int = 2,
) -> List[dict]:
    dlat = (north - south) / grid_n
    dlng = (east - west) / grid_n
    quads = [
        (south + r * dlat, west + c * dlng, south + (r + 1) * dlat, west + (c + 1) * dlng)
        for r in range(grid_n)
        for c in range(grid_n)
    ]

    async def _one(tb: Tuple[float, float, float, float]) -> List[dict]:
        ts, tw, tn, te = tb
        try:
            r = await client.get(
                "https://api.vworld.kr/req/wfs",
                params={
                    "key": key,
                    "service": "WFS",
                    "version": "1.1.0",
                    "request": "GetFeature",
                    "typename": layer,
                    "output": "application/json",
                    "srsname": "EPSG:4326",
                    "bbox": f"{ts:.6f},{tw:.6f},{tn:.6f},{te:.6f},EPSG:4326",
                    "maxFeatures": "1000",
                    "domain": "http://localhost:5173",
                },
            )
            if r.status_code == 200 and r.text.startswith("{"):
                return r.json().get("features", []) or []
        except Exception:
            pass
        return []

    chunks = await asyncio.gather(*[_one(q) for q in quads])
    merged: List[dict] = []
    seen = set()
    for ch in chunks:
        for f in ch:
            fid = str(f.get("id") or "")
            if fid and fid in seen:
                continue
            if fid:
                seen.add(fid)
            merged.append(f)
    return merged


async def generate_qgis_diagrams(
    center_lat: float,
    center_lng: float,
    radius_meters: float = 500.0,
    vworld_key: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate circular QGIS-style architectural urban analysis diagram data centered at
    (center_lat, center_lng) with radius `radius_meters`:
      01 Aerial (VWorld satellite base64 JPEG)
      02 Buildings (Figure-Ground)
      03 Building Use (주거/상업/업무/공공/산업/기타)
      04 Building Age (준공연대별)
      05 Building Height (높이별 그라데이션)
      06 High-Rise (고층 하이라이트 - 클라이언트 실시간 기준 조정)
      07 Low-Rise (저층 하이라이트 - 클라이언트 실시간 기준 조정)
      08 Zoning (용도지역 + 도로 화이트 컷아웃)
    """
    key = (vworld_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    radius_m = max(150.0, min(1500.0, float(radius_meters)))

    m_per_deg_lat = 111320.0
    m_per_deg_lng = 111320.0 * math.cos(math.radians(center_lat))
    dlat = radius_m / m_per_deg_lat
    dlng = radius_m / m_per_deg_lng
    south, north = center_lat - dlat, center_lat + dlat
    west, east = center_lng - dlng, center_lng + dlng

    proj = LocalProjection.from_bbox(south, west, north, east)
    circle_geom = Point(0.0, 0.0).buffer(radius_m, resolution=48)

    # SVG normalized space: 1000 x 1000, circle center (500, 500), radius 470
    svg_cx, svg_cy = 500.0, 500.0
    svg_r = 470.0
    svg_scale = svg_r / radius_m

    async def _fetch_transit_osm() -> List[Dict[str, Any]]:
        b_str = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
        q = (
            f'[out:json][timeout:5];('
            f'node["railway"~"^(station|subway_entrance)$"]({b_str});'
            f'node["highway"="bus_stop"]({b_str});'
            f');out qt;'
        )
        tcfg = httpx.Timeout(5.5, connect=2.5)
        async with httpx.AsyncClient(timeout=tcfg, headers={"Referer": "http://localhost:5173/"}) as tc:
            for ep in ("https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"):
                try:
                    rr = await tc.post(ep, data={"data": q}, headers={"Accept": "application/json"})
                    if rr.status_code == 200 and rr.text.startswith("{"):
                        els = rr.json().get("elements", []) or []
                        if els:
                            return els
                except Exception:
                    continue
            # Fallback: VWorld Place Search for subway stations & bus stops inside bbox
            v_bbox = f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}"
            found: List[Dict[str, Any]] = []
            seen_pos: set = set()
            for kw, kind in (("역", "subway"), ("정류장", "bus"), ("버스", "bus")):
                try:
                    rr = await tc.get(
                        "https://api.vworld.kr/req/search",
                        params={
                            "service": "search",
                            "request": "search",
                            "version": "2.0",
                            "crs": "EPSG:4326",
                            "size": "40",
                            "query": kw,
                            "type": "place",
                            "bbox": v_bbox,
                            "format": "json",
                            "key": key,
                        },
                    )
                    if rr.status_code == 200:
                        items = rr.json().get("response", {}).get("result", {}).get("items", []) or []
                        for it in items:
                            title = str(it.get("title") or "")
                            cat = str(it.get("category") or "")
                            pt = it.get("point") or {}
                            try:
                                lon_v = float(pt.get("x"))
                                lat_v = float(pt.get("y"))
                            except Exception:
                                continue
                            if kind == "subway":
                                if not (title.endswith("역") or "지하철" in cat or "전철" in cat or "철도" in cat):
                                    continue
                                if any(bad in title for bad in ("무역", "번역", "용역", "방역", "지역", "구역", "영역")):
                                    continue
                            else:
                                if not ("정류장" in title or "정류소" in title or "버스" in cat or "정류장" in cat):
                                    continue
                            pkey = (kind, round(lat_v, 4), round(lon_v, 4))
                            if pkey in seen_pos:
                                continue
                            seen_pos.add(pkey)
                            tags = {"railway": "station", "name": title} if kind == "subway" else {"highway": "bus_stop", "name": title}
                            found.append({"type": "node", "lat": lat_v, "lon": lon_v, "tags": tags})
                except Exception:
                    continue
            return found

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(14.0, connect=5.0),
        headers={"Referer": "http://localhost:5173/"},
    ) as client:
        bldg_coro = _fetch_wfs_quad(
            client, "lt_c_bldginfo", south, west, north, east, key,
            grid_n=3 if radius_m >= 650.0 else 2,
        )
        zone_coro = _fetch_wfs_quad(client, "lt_c_uq111", south, west, north, east, key, grid_n=2)
        dist_plan_coro = _fetch_wfs_quad(client, "lt_c_upisuq161", south, west, north, east, key, grid_n=1)
        fac1_coro = _fetch_wfs_quad(client, "lt_c_upisuq153", south, west, north, east, key, grid_n=1)
        fac2_coro = _fetch_wfs_quad(client, "lt_c_upisuq154", south, west, north, east, key, grid_n=1)
        river_coro = _fetch_wfs_quad(client, "lt_c_wkmstrm", south, west, north, east, key, grid_n=1)
        road_coro = _fetch_wfs_quad(client, "lt_l_sprd", south, west, north, east, key, grid_n=2)
        parcel_coro = fetch_vworld_parcels(south, west, north, east, proj, api_key=key)
        dem_coro = fetch_elevation_grid(
            south, west, north, east, radius_m * 2.0, radius_m * 2.0, resolution=40, high_res_dem=True
        )
        sat_coro = fetch_satellite_image(
            south, west, north, east, radius_m * 2.0, radius_m * 2.0, vworld_key=key
        )
        transit_coro = _fetch_transit_osm()

        (
            bldg_feats,
            zone_feats,
            dist_plan_feats,
            fac1_feats,
            fac2_feats,
            river_feats,
            road_feats,
            parcel_items,
            terrain_grid,
            sat_img,
            transit_els,
        ) = await asyncio.gather(
            bldg_coro,
            zone_coro,
            dist_plan_coro,
            fac1_coro,
            fac2_coro,
            river_coro,
            road_coro,
            parcel_coro,
            dem_coro,
            sat_coro,
            transit_coro,
        )

    # 1. Aerial satellite data URL + 26. Tree Canopy (ExG)
    aerial_data_url = ""
    tree_dots: List[Tuple[float, float, float]] = []
    if sat_img is not None and getattr(sat_img, "rgb", None) is not None:
        try:
            tree_dots = extract_tree_canopy_from_satellite(sat_img.rgb, svg_cx, svg_cy, svg_r)
            pil = Image.fromarray(sat_img.rgb)
            pil = pil.resize((800, 800), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            pil.save(buf, format="JPEG", quality=86)
            aerial_data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            aerial_data_url = ""

    # 2. Parse Buildings (clipped strictly to circle_geom) + collect centers/areas for analytics
    buildings_out: List[Dict[str, Any]] = []
    bldg_centers: List[Tuple[float, float, float, float]] = []
    bldg_total_areas: List[float] = []
    transit_pts: List[Dict[str, Any]] = []
    simp_tol = max(0.25, radius_m / 1800.0)
    for feat in bldg_feats:
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        raw_polys = [coords] if (gtype == "Polygon" and coords) else (coords if gtype == "MultiPolygon" else [])
        if not raw_polys:
            continue

        try:
            h_raw = float(props.get("height") or 0.0)
        except Exception:
            h_raw = 0.0
        try:
            flr = int(round(float(props.get("grnd_flr") or 0)))
        except Exception:
            flr = 0
        height_m = h_raw if h_raw >= 2.5 else (flr * 3.3 if flr > 0 else 9.0)

        try:
            tot_area = float(props.get("totalarea") or 0.0)
        except Exception:
            tot_area = 0.0

        useapr = str(props.get("useapr_day") or "").strip()
        year = 0
        if len(useapr) >= 4 and useapr[:4].isdigit():
            yv = int(useapr[:4])
            if 1900 <= yv <= 2030:
                year = yv

        bld_nm = str(props.get("bld_nm") or "").strip()
        usage = _classify_vworld_usability(props.get("usability"), bld_nm)

        for rp in raw_polys:
            if not rp:
                continue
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
                if p.is_empty or not p.intersects(circle_geom):
                    continue
                cp = p.intersection(circle_geom)
                for sp in _extract_polys(cp):
                    if sp.area < 4.0:
                        continue
                    c_pt = sp.centroid
                    approx_r = math.sqrt(sp.area / math.pi)
                    bldg_centers.append((float(c_pt.x), float(c_pt.y), height_m, approx_r))
                    bldg_total_areas.append(tot_area if tot_area > 10.0 else sp.area * max(1, flr or 2))
                    if bld_nm and (bld_nm.endswith("역") or "지하철" in bld_nm):
                        transit_pts.append({
                            "x": round(svg_cx + float(c_pt.x) * svg_scale, 1),
                            "y": round(svg_cy - float(c_pt.y) * svg_scale, 1),
                            "k": "subway",
                            "nm": bld_nm,
                        })
                    ss = sp.simplify(simp_tol, preserve_topology=True)
                    for sub in _extract_polys(ss):
                        d = _poly_to_svg_path(sub, svg_cx, svg_cy, svg_scale)
                        if d:
                            buildings_out.append(
                                {
                                    "d": d,
                                    "h": round(height_m, 1),
                                    "flr": flr,
                                    "yr": year,
                                    "u": usage,
                                }
                            )
            except Exception:
                continue

    # 3. Parse Roads (hierarchical 4 tiers + local LineStrings for graph analytics)
    road_paths: List[Dict[str, Any]] = []
    local_road_lines: List[Tuple[LineString, float]] = []
    for feat in road_feats:
        props = feat.get("properties") or {}
        rn = str(props.get("rn") or "").strip()
        try:
            bt = float(props.get("road_bt") or 6.0)
        except Exception:
            bt = 6.0
        is_alley = rn.endswith("길")
        if (not is_alley) and ("고속" in rn or rn.endswith("대로") or bt >= 25.0):
            tier = 0  # 주간선
        elif (not is_alley) and (rn.endswith("로") or bt >= 15.0):
            tier = 1  # 보조간선
        elif bt >= 8.0:
            tier = 2  # 생활도로
        else:
            tier = 3  # 이면도로
        sw_px = max(1.0, min(14.0, bt * svg_scale * 0.72))
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        lines_raw = [coords] if gtype == "LineString" else (coords if gtype == "MultiLineString" else [])
        for lr in lines_raw:
            pts = [proj.project(float(pt[1]), float(pt[0])) for pt in lr if len(pt) >= 2]
            if len(pts) < 2:
                continue
            try:
                ls = LineString(pts)
                if not ls.intersects(circle_geom):
                    continue
                cl = ls.intersection(circle_geom)
                sub_lines = [cl] if isinstance(cl, LineString) else (list(cl.geoms) if hasattr(cl, "geoms") else [])
                for sl in sub_lines:
                    if not isinstance(sl, LineString) or sl.length < 2.0:
                        continue
                    local_road_lines.append((sl, bt))
                    spts = list(sl.simplify(simp_tol, preserve_topology=False).coords)
                    if len(spts) < 2:
                        continue
                    seg = [f"M{svg_cx + spts[0][0] * svg_scale:.1f},{svg_cy - spts[0][1] * svg_scale:.1f}"]
                    for x, y in spts[1:]:
                        seg.append(f"L{svg_cx + x * svg_scale:.1f},{svg_cy - y * svg_scale:.1f}")
                    road_paths.append({"d": "".join(seg), "w": round(sw_px, 2), "t": tier})
            except Exception:
                continue

    # Helper to convert WFS polygon features to circular-clipped SVG paths
    def _wfs_polys_to_d(feats_list: List[dict], min_a: float = 15.0) -> List[str]:
        out_ds: List[str] = []
        z_s = max(0.5, radius_m / 900.0)
        for ft in feats_list:
            gm = ft.get("geometry") or {}
            gt = gm.get("type")
            cs = gm.get("coordinates") or []
            rps = [cs] if (gt == "Polygon" and cs) else (cs if gt == "MultiPolygon" else [])
            for rp in rps:
                if not rp:
                    continue
                try:
                    ext = [proj.project(float(pt[1]), float(pt[0])) for pt in rp[0] if len(pt) >= 2]
                    if len(ext) < 3:
                        continue
                    holes = [[proj.project(float(pt[1]), float(pt[0])) for pt in h if len(pt) >= 2] for h in rp[1:]]
                    holes = [h for h in holes if len(h) >= 3]
                    p = Polygon(ext, holes)
                    if not p.is_valid:
                        p = p.buffer(0)
                    if p.is_empty or not p.intersects(circle_geom):
                        continue
                    cp = p.intersection(circle_geom)
                    for sp in _extract_polys(cp):
                        if sp.area < min_a:
                            continue
                        for sub in _extract_polys(sp.simplify(z_s, preserve_topology=True)):
                            d = _poly_to_svg_path(sub, svg_cx, svg_cy, svg_scale)
                            if d:
                                out_ds.append(d)
                except Exception:
                    continue
        return out_ds

    # 4. Parse Zoning (08), District Plan (09), Urban Facilities (10), Rivers (15)
    zoning_out: List[Dict[str, Any]] = []
    green_zone_ds: List[str] = []
    z_simp = max(0.5, radius_m / 900.0)
    for feat in zone_feats:
        props = feat.get("properties") or {}
        ucode = str(props.get("ucode") or "")
        uname = str(props.get("uname") or "")
        zcat, zlabel = _classify_zoning(ucode, uname)
        if zcat == "other" and not uname:
            continue
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        raw_polys = [coords] if (gtype == "Polygon" and coords) else (coords if gtype == "MultiPolygon" else [])
        for rp in raw_polys:
            if not rp:
                continue
            try:
                ext = [proj.project(float(pt[1]), float(pt[0])) for pt in rp[0] if len(pt) >= 2]
                if len(ext) < 3:
                    continue
                holes = [[proj.project(float(pt[1]), float(pt[0])) for pt in h if len(pt) >= 2] for h in rp[1:]]
                holes = [h for h in holes if len(h) >= 3]
                p = Polygon(ext, holes)
                if not p.is_valid:
                    p = p.buffer(0)
                if p.is_empty or not p.intersects(circle_geom):
                    continue
                cp = p.intersection(circle_geom)
                for sp in _extract_polys(cp):
                    if sp.area < 15.0:
                        continue
                    for sub in _extract_polys(sp.simplify(z_simp, preserve_topology=True)):
                        d = _poly_to_svg_path(sub, svg_cx, svg_cy, svg_scale)
                        if d:
                            zoning_out.append({"d": d, "c": zcat, "label": zlabel})
                            if zcat in ("green", "nat"):
                                green_zone_ds.append(d)
            except Exception:
                continue

    district_plan_ds = _wfs_polys_to_d(dist_plan_feats, min_a=20.0)
    fac_park_ds = _wfs_polys_to_d(fac1_feats, min_a=15.0)
    fac_pub_ds = _wfs_polys_to_d(fac2_feats, min_a=15.0)
    river_ds = _wfs_polys_to_d(river_feats, min_a=10.0)

    # 5. Parse Cadastral Parcels -> 21 Cadastral lines & 22 Parcel Size bins & green parcels
    cadastral_ds: List[str] = []
    parcel_size_groups: Dict[int, List[str]] = {}
    parcel_infra_ds: List[str] = []
    for p_item in parcel_items or []:
        if len(p_item.outer) < 3:
            continue
        try:
            pp = Polygon(p_item.outer, getattr(p_item, "holes", []))
            if not pp.is_valid:
                pp = pp.buffer(0)
            if pp.is_empty or not pp.intersects(circle_geom):
                continue
            cp = pp.intersection(circle_geom)
            jimok = getattr(p_item, "jimok", "")
            for sp in _extract_polys(cp):
                if sp.area < 4.0:
                    continue
                for sub in _extract_polys(sp.simplify(simp_tol, preserve_topology=True)):
                    d = _poly_to_svg_path(sub, svg_cx, svg_cy, svg_scale)
                    if not d:
                        continue
                    cadastral_ds.append(d)
                    if jimok in ("임", "공"):
                        green_zone_ds.append(d)
                    if jimok in ("도", "천", "구", "유", "철"):
                        parcel_infra_ds.append(d)
                    else:
                        a = sp.area
                        pb = 0 if a < 150 else (1 if a < 330 else (2 if a < 660 else (3 if a < 1500 else 4)))
                        parcel_size_groups.setdefault(pb, []).append(d)
        except Exception:
            continue

    # 6. Transit points (16)
    for el in transit_els:
        if el.get("type") != "node":
            continue
        lx, ly = proj.project(float(el["lat"]), float(el["lon"]))
        if lx * lx + ly * ly > radius_m * radius_m:
            continue
        tags = el.get("tags") or {}
        is_sub = tags.get("railway") in ("station", "subway_entrance")
        transit_pts.append({
            "x": round(svg_cx + lx * svg_scale, 1),
            "y": round(svg_cy - ly * svg_scale, 1),
            "k": "subway" if is_sub else "bus",
            "nm": str(tags.get("name") or ""),
        })

    # 7. Run Spatial Analytics (DEM 18~20, Env Perf 23~25 & 28, Road Graph 11/13/14/17, Wind 27)
    dem_panels = compute_dem_panels(terrain_grid.elevations, radius_m, svg_cx, svg_cy, svg_r)
    env_panels = compute_env_performance_panels(
        bldg_centers, bldg_total_areas, center_lat, radius_m, svg_cx, svg_cy, svg_r
    )
    road_panels = compute_road_network_panels(
        local_road_lines, bldg_centers, radius_m, svg_cx, svg_cy, svg_r
    )
    wind_rose = build_korean_wind_rose(center_lat, center_lng)

    return {
        "center_lat": round(center_lat, 6),
        "center_lng": round(center_lng, 6),
        "radius_meters": round(radius_m, 1),
        "building_count": len(buildings_out),
        "zoning_count": len(zoning_out),
        "aerial_data_url": aerial_data_url,
        "buildings": buildings_out,
        "zoning": zoning_out,
        "roads": road_paths,
        "district_plan": " ".join(district_plan_ds),
        "facilities_park": " ".join(fac_park_ds),
        "facilities_public": " ".join(fac_pub_ds),
        "parks": " ".join(green_zone_ds + fac_park_ds),
        "rivers": " ".join(river_ds),
        "transit": transit_pts,
        "cadastral": " ".join(cadastral_ds),
        "parcel_infra": " ".join(parcel_infra_ds),
        "parcel_sizes": [{"b": k, "d": " ".join(v)} for k, v in sorted(parcel_size_groups.items())],
        "trees": tree_dots,
        "wind_rose": wind_rose,
        **dem_panels,
        **env_panels,
        **road_panels,
        "source": "vworld",
    }


def _open_shapefile_reader(
    shp_bytes: bytes,
    dbf_bytes: Optional[bytes],
    shx_bytes: Optional[bytes],
) -> shapefile.Reader:
    """Open a pyshp Reader from in-memory bytes with automatic Korean CP949/UTF-8 encoding."""
    for enc in ("cp949", "euc-kr", "utf-8", "latin1"):
        try:
            rd = shapefile.Reader(
                shp=io.BytesIO(shp_bytes),
                dbf=io.BytesIO(dbf_bytes) if dbf_bytes else None,
                shx=io.BytesIO(shx_bytes) if shx_bytes else None,
                encoding=enc,
                encodingErrors="replace",
            )
            # Trigger a quick read of first record to validate encoding
            if rd.numRecords > 0:
                _ = rd.record(0)
            return rd
        except Exception:
            continue
    return shapefile.Reader(
        shp=io.BytesIO(shp_bytes),
        dbf=io.BytesIO(dbf_bytes) if dbf_bytes else None,
        shx=io.BytesIO(shx_bytes) if shx_bytes else None,
        encoding="latin1",
        encodingErrors="replace",
    )


def _shape_parts_to_polys(shape) -> List[Polygon]:
    pts = shape.points
    if not pts or len(pts) < 3:
        return []
    parts = list(shape.parts) + [len(pts)]
    rings: List[List[Tuple[float, float]]] = []
    for i in range(len(parts) - 1):
        seg = pts[parts[i] : parts[i + 1]]
        if len(seg) >= 3:
            rings.append([(float(p[0]), float(p[1])) for p in seg])
    if not rings:
        return []
    polys: List[Polygon] = []
    for rg in rings:
        try:
            p = Polygon(rg)
            if not p.is_valid:
                p = p.buffer(0)
            for sp in _extract_polys(p):
                if not sp.is_empty and sp.area > 0:
                    polys.append(sp)
        except Exception:
            continue
    return polys


def _shape_parts_to_lines(shape) -> List[LineString]:
    pts = shape.points
    if not pts or len(pts) < 2:
        return []
    parts = list(shape.parts) + [len(pts)]
    lines: List[LineString] = []
    for i in range(len(parts) - 1):
        seg = pts[parts[i] : parts[i + 1]]
        if len(seg) >= 2:
            lines.append(LineString([(float(p[0]), float(p[1])) for p in seg]))
    return lines


def _pick_field(rec: Dict[str, Any], candidates: Tuple[str, ...]) -> Any:
    for k, v in rec.items():
        kl = k.lower()
        if any(c in kl for c in candidates):
            if v is not None and str(v).strip() != "":
                return v
    return None


def _decode_korean_text(raw: bytes) -> str:
    for enc in ("cp949", "euc-kr", "utf-8-sig", "utf-8", "latin1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("latin1", errors="replace")


def _parse_nda_attributes(nda_bytes: bytes) -> Dict[str, Dict[int, Dict[str, Any]]]:
    """Parse NGII `.nda` attribute table -> {layer_name_lower: {record_id: {field: val}}}."""
    text = _decode_korean_text(nda_bytes)
    out: Dict[str, Dict[int, Dict[str, Any]]] = {}
    cur_layer = ""
    fields: List[str] = []
    in_schema = False
    in_data = False
    cur_rec_id: Optional[int] = None

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        i += 1
        if not ln:
            continue
        up = ln.upper()
        if up == "<LAYER_START>":
            cur_layer = ""
            fields = []
            in_schema = False
            in_data = False
            cur_rec_id = None
        elif up == "<LAYER_END>":
            in_schema = False
            in_data = False
            cur_rec_id = None
        elif up == "$LAYER_NAME":
            if i < len(lines):
                cur_layer = lines[i].strip().strip('"').strip("'").lower()
                i += 1
                out.setdefault(cur_layer, {})
        elif up == "<ASCHEMA>":
            in_schema = True
            in_data = False
        elif up == "<DATA>":
            in_schema = False
            in_data = True
        elif up == "<END>":
            in_schema = False
            in_data = False
            cur_rec_id = None
        elif in_schema and up.startswith("ATTRIB"):
            m = re.search(r'ATTRIB\s*\(\s*"([^"]+)"', ln, re.IGNORECASE)
            if m:
                fields.append(m.group(1))
        elif in_data:
            if up.startswith("$RECORD"):
                parts = ln.split()
                try:
                    cur_rec_id = int(parts[1]) if len(parts) >= 2 else None
                except Exception:
                    cur_rec_id = None
            elif cur_rec_id is not None and not ln.startswith("$") and not ln.startswith("<"):
                try:
                    row = next(csv.reader([ln], skipinitialspace=True))
                except Exception:
                    row = [x.strip().strip('"') for x in ln.split(",")]
                rec_dict: Dict[str, Any] = {}
                for idx, val in enumerate(row):
                    if idx < len(fields):
                        rec_dict[fields[idx]] = val.strip() if isinstance(val, str) else val
                out.setdefault(cur_layer, {})[cur_rec_id] = rec_dict
                cur_rec_id = None
    return out


def _parse_ngi_nda_pair(
    ngi_bytes: bytes,
    nda_bytes: Optional[bytes],
    stem: str,
) -> Tuple[
    List[Tuple[Polygon, float, int, int, str]],
    List[Tuple[Polygon, str, str]],
    List[Tuple[LineString, float]],
    List[Tuple[Polygon, float, int, int, str]],
    List[str],
]:
    """Parse NGII v2.0 `.ngi` (+ optional `.nda`) into (buildings, zoning, roads, fallback_polys, layer_tags)."""
    attrs_by_layer = _parse_nda_attributes(nda_bytes) if nda_bytes else {}
    text = _decode_korean_text(ngi_bytes)
    lines = text.splitlines()

    b_out: List[Tuple[Polygon, float, int, int, str]] = []
    z_out: List[Tuple[Polygon, str, str]] = []
    r_out: List[Tuple[LineString, float]] = []
    fb_out: List[Tuple[Polygon, float, int, int, str]] = []
    layer_counts: Dict[str, int] = {}

    cur_layer = stem.split("/")[-1].lower()
    in_data = False
    cur_rec_id: Optional[int] = None
    i = 0
    n_lines = len(lines)

    def _read_xy_pts(count: int) -> List[Tuple[float, float]]:
        nonlocal i
        pts: List[Tuple[float, float]] = []
        while len(pts) < count and i < n_lines:
            s = lines[i].strip()
            i += 1
            if not s:
                continue
            sp = s.split()
            if len(sp) >= 2:
                try:
                    pts.append((float(sp[0]), float(sp[1])))
                except Exception:
                    break
            else:
                break
        return pts

    def _classify_layer(lname: str, geom_is_poly: bool, rec: Dict[str, Any]) -> str:
        fkeys = " ".join(k.lower() for k in rec.keys())
        # In NGII 2.0: A001 = 도로경계면 (road polygon), NOT buildings! B001 = 건물 (buildings)
        if any(k in lname for k in ("a001", "a002", "sprd", "road", "도로")):
            return "road" if not geom_is_poly else "road_poly"
        if geom_is_poly and (
            any(k in lname for k in ("uq111", "zone", "zoning", "용도지역", "uqa"))
            or any(k in fkeys for k in ("ucode", "uname", "용도지역"))
        ):
            return "zoning"
        if geom_is_poly and (
            any(k in lname for k in ("b001", "bldg", "buld", "n3a_b001", "건물", "건축"))
            or any(k in fkeys for k in ("layr", "flr", "height", "hght", "useapr", "usability", "serv", "층수", "높이", "용도"))
        ):
            return "building"
        return "road" if not geom_is_poly else "other_poly"

    while i < n_lines:
        ln = lines[i].strip()
        i += 1
        if not ln:
            continue
        up = ln.upper()
        if up == "<LAYER_START>":
            cur_layer = stem.split("/")[-1].lower()
            in_data = False
            cur_rec_id = None
        elif up == "<LAYER_END>":
            in_data = False
            cur_rec_id = None
        elif up == "$LAYER_NAME":
            if i < n_lines:
                cur_layer = lines[i].strip().strip('"').strip("'").lower()
                i += 1
        elif up == "<DATA>":
            in_data = True
        elif up == "<END>":
            in_data = False
            cur_rec_id = None
        elif in_data:
            if up.startswith("$RECORD"):
                parts = ln.split()
                try:
                    cur_rec_id = int(parts[1]) if len(parts) >= 2 else None
                except Exception:
                    cur_rec_id = None
            elif up in ("POLYGON", "MULTIPOLYGON"):
                num_parts = 1
                if i < n_lines and lines[i].strip().upper().startswith("NUMPARTS"):
                    sp = lines[i].strip().split()
                    try:
                        num_parts = max(1, int(sp[1]))
                    except Exception:
                        num_parts = 1
                    i += 1
                rings: List[List[Tuple[float, float]]] = []
                for _ in range(num_parts):
                    while i < n_lines and not lines[i].strip():
                        i += 1
                    if i >= n_lines:
                        break
                    try:
                        npts = int(lines[i].strip().split()[0])
                        i += 1
                    except Exception:
                        break
                    ring = _read_xy_pts(npts)
                    if len(ring) >= 3:
                        rings.append(ring)
                if not rings:
                    continue
                try:
                    poly = Polygon(rings[0], rings[1:])
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                except Exception:
                    continue
                rec = attrs_by_layer.get(cur_layer, {}).get(cur_rec_id or -1, {})
                role = _classify_layer(cur_layer, True, rec)
                if role == "road_poly":
                    continue
                tag_key = f"{cur_layer} ({role})"
                layer_counts[tag_key] = layer_counts.get(tag_key, 0) + 1
                for sp in _extract_polys(poly):
                    if sp.is_empty or sp.area <= 0:
                        continue
                    if role == "zoning":
                        uc = str(_pick_field(rec, ("ucode", "uqa", "code")) or "")
                        un = str(_pick_field(rec, ("uname", "용도지역", "name", "nm")) or "")
                        zcat, zlbl = _classify_zoning(uc, un)
                        z_out.append((sp, zcat, zlbl))
                    else:
                        h_raw = _pick_field(rec, ("height", "hght", "hg", "높이"))
                        flr_raw = _pick_field(rec, ("layr", "grnd_flr", "gro_flo", "flr", "층수", "층"))
                        yr_raw = _pick_field(rec, ("useapr", "use_apr", "arch_yr", "준공", "사용승인", "year"))
                        use_raw = _pick_field(rec, ("usability", "serv", "bdtyp", "prpos", "용도", "kind"))
                        nm_raw = str(_pick_field(rec, ("bld_nm", "name", "건물명")) or "")
                        try:
                            hv = float(h_raw or 0.0)
                        except Exception:
                            hv = 0.0
                        try:
                            fv = int(round(float(flr_raw or 0)))
                        except Exception:
                            fv = 0
                        height_m = hv if hv >= 2.5 else (fv * 3.3 if fv > 0 else 9.0)
                        yr_s = str(yr_raw or "").strip()
                        yr = int(yr_s[:4]) if len(yr_s) >= 4 and yr_s[:4].isdigit() and 1900 <= int(yr_s[:4]) <= 2030 else 0
                        # Map Korean text usage names (e.g., '공동주택', '상업', '학교') if code not numeric
                        usage = _classify_vworld_usability(use_raw, f"{use_raw or ''} {nm_raw}")
                        item = (sp, height_m, fv, yr, usage)
                        if role == "building":
                            b_out.append(item)
                        else:
                            fb_out.append(item)
            elif up in ("LINESTRING", "MULTILINESTRING"):
                num_parts = 1
                if i < n_lines and lines[i].strip().upper().startswith("NUMPARTS"):
                    sp = lines[i].strip().split()
                    try:
                        num_parts = max(1, int(sp[1]))
                    except Exception:
                        num_parts = 1
                    i += 1
                rec = attrs_by_layer.get(cur_layer, {}).get(cur_rec_id or -1, {})
                bt_raw = _pick_field(rec, ("road_bt", "rvwd", "width", "폭"))
                try:
                    bt = float(bt_raw or 6.0)
                except Exception:
                    bt = 6.0
                for _ in range(num_parts):
                    while i < n_lines and not lines[i].strip():
                        i += 1
                    if i >= n_lines:
                        break
                    try:
                        npts = int(lines[i].strip().split()[0])
                        i += 1
                    except Exception:
                        break
                    pts = _read_xy_pts(npts)
                    if len(pts) >= 2:
                        r_out.append((LineString(pts), bt))
                        tag_key = f"{cur_layer} (road)"
                        layer_counts[tag_key] = layer_counts.get(tag_key, 0) + 1

    detected = [f"{k[:-1]}, {v})" for k, v in layer_counts.items()]
    return b_out, z_out, r_out, fb_out, detected


async def parse_ngii_shp_files_to_diagrams(
    uploaded_files: List[Tuple[str, bytes]],
    radius_meters: float = 0.0,
) -> Dict[str, Any]:
    """
    Parse one or more uploaded NGII (국토정보플랫폼) SHP or NGI/NDA `.zip` archives (or raw
    `.shp`/`.dbf`/`.shx`/`.ngi`/`.nda` files) into the 8-card circular QGIS diagram payload.
    Automatically detects Buildings, Zoning, and Road layers, Korean CP949/UTF-8 encodings,
    and both Korean projected meter CRS (EPSG:5179/5186/5174) and WGS84 (EPSG:4326).
    """
    triplets: Dict[str, Dict[str, bytes]] = {}
    ngi_pairs: Dict[str, Dict[str, bytes]] = {}

    def _register_file(fname: str, raw: bytes) -> None:
        low = fname.replace("\\", "/").lower()
        if low.startswith("__macosx/") or "/." in low:
            return
        if low.endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        _register_file(info.filename, zf.read(info.filename))
            except Exception:
                return
            return
        for ext in (".shp", ".dbf", ".shx"):
            if low.endswith(ext):
                stem = low[: -len(ext)]
                triplets.setdefault(stem, {})[ext[1:]] = raw
                return
        for ext in (".ngi", ".nda"):
            if low.endswith(ext):
                stem = low[: -len(ext)]
                ngi_pairs.setdefault(stem, {})[ext[1:]] = raw
                return

    for fname, raw in uploaded_files:
        _register_file(fname, raw)

    valid_stems = [s for s, d in triplets.items() if "shp" in d]
    valid_ngis = [s for s, d in ngi_pairs.items() if "ngi" in d]
    if not valid_stems and not valid_ngis:
        raise ValueError(
            "업로드된 파일에서 유효한 .shp 또는 .ngi 파일을 찾을 수 없습니다. "
            "(국토정보플랫폼 SHP 또는 NGI .zip 파일을 올려주세요.)"
        )

    raw_buildings: List[Tuple[Polygon, float, int, int, str]] = []
    raw_zoning: List[Tuple[Polygon, str, str]] = []
    raw_roads: List[Tuple[LineString, float]] = []
    fallback_polys: List[Tuple[Polygon, float, int, int, str]] = []
    detected_layers: List[str] = []

    # 1. Parse NGI/NDA pairs first if present
    for nstem in valid_ngis:
        nb = ngi_pairs[nstem]
        b_ngi, z_ngi, r_ngi, fb_ngi, det_ngi = _parse_ngi_nda_pair(
            nb["ngi"], nb.get("nda"), nstem
        )
        raw_buildings.extend(b_ngi)
        raw_zoning.extend(z_ngi)
        raw_roads.extend(r_ngi)
        fallback_polys.extend(fb_ngi)
        detected_layers.extend(det_ngi)

    # 2. Parse SHP/DBF/SHX triplets if present

    for stem in valid_stems:
        bundle = triplets[stem]
        rd = _open_shapefile_reader(bundle["shp"], bundle.get("dbf"), bundle.get("shx"))
        if rd.numRecords == 0:
            continue
        fields = [f[0] for f in rd.fields[1:]]
        field_set = " ".join(f.lower() for f in fields)
        bname = stem.split("/")[-1]
        stype = rd.shapeTypeName.upper()

        is_poly = "POLYGON" in stype
        is_line = "POLYLINE" in stype

        is_road_poly = is_poly and any(k in bname for k in ("a001", "도로경계"))
        is_zoning = is_poly and not is_road_poly and (
            any(k in bname for k in ("uq111", "zone", "zoning", "용도지역", "uqa"))
            or any(k in field_set for k in ("ucode", "uname", "mnum", "용도지역"))
        )
        is_building = is_poly and not is_zoning and not is_road_poly and (
            any(k in bname for k in ("b001", "bldg", "buld", "n3a_b001", "건물", "건축"))
            or any(k in field_set for k in ("grnd_flr", "gro_flo", "height", "useapr", "usability", "bdtyp", "bld_nm", "층수", "높이"))
        )
        if is_road_poly:
            continue
        is_road = is_line and (
            any(k in bname for k in ("a002", "sprd", "road", "moct", "n3a002", "도로"))
            or True  # treat polyline layers as road overlays
        )

        role = "zoning" if is_zoning else ("building" if is_building else ("road" if is_road else "other_poly"))
        detected_layers.append(f"{bname} ({role}, {rd.numRecords})")

        for idx in range(min(rd.numRecords, 15000)):
            try:
                shp = rd.shape(idx)
                rec_vals = rd.record(idx)
                rec = {fields[i]: rec_vals[i] for i in range(min(len(fields), len(rec_vals)))}
            except Exception:
                continue

            if is_zoning:
                ucode = str(_pick_field(rec, ("ucode", "uqa", "code")) or "")
                uname = str(_pick_field(rec, ("uname", "용도지역", "name", "nm")) or "")
                zcat, zlbl = _classify_zoning(ucode, uname)
                for p in _shape_parts_to_polys(shp):
                    raw_zoning.append((p, zcat, zlbl))
            elif is_building or (is_poly and not is_zoning):
                h_raw = _pick_field(rec, ("height", "hg", "높이"))
                flr_raw = _pick_field(rec, ("grnd_flr", "gro_flo", "flr", "층수", "층"))
                yr_raw = _pick_field(rec, ("useapr", "use_apr", "arch_yr", "준공", "사용승인", "year"))
                use_raw = _pick_field(rec, ("usability", "bdtyp", "prpos", "main_purps", "용도"))
                nm_raw = str(_pick_field(rec, ("bld_nm", "buld_nm", "name", "건물명")) or "")

                try:
                    hv = float(h_raw or 0.0)
                except Exception:
                    hv = 0.0
                try:
                    fv = int(round(float(flr_raw or 0)))
                except Exception:
                    fv = 0
                height_m = hv if hv >= 2.5 else (fv * 3.3 if fv > 0 else 9.0)

                yr_s = str(yr_raw or "").strip()
                yr = int(yr_s[:4]) if len(yr_s) >= 4 and yr_s[:4].isdigit() and 1900 <= int(yr_s[:4]) <= 2030 else 0
                usage = _classify_vworld_usability(use_raw, nm_raw)

                for p in _shape_parts_to_polys(shp):
                    item = (p, height_m, fv, yr, usage)
                    if is_building:
                        raw_buildings.append(item)
                    else:
                        fallback_polys.append(item)
            elif is_road:
                bt_raw = _pick_field(rec, ("road_bt", "rvwd", "width", "폭"))
                try:
                    bt = float(bt_raw or 6.0)
                except Exception:
                    bt = 6.0
                for ls in _shape_parts_to_lines(shp):
                    raw_roads.append((ls, bt))

    if not raw_buildings and fallback_polys:
        raw_buildings = fallback_polys

    if not raw_buildings and not raw_zoning and not raw_roads:
        raise ValueError("SHP 파일에서 건물·용도지역·도로 지오메트리를 찾지 못했습니다.")

    # Compute overall bounds
    all_geoms = [p for p, *_ in raw_buildings] + [p for p, *_ in raw_zoning] + [ls for ls, _ in raw_roads]
    minx = min(g.bounds[0] for g in all_geoms)
    miny = min(g.bounds[1] for g in all_geoms)
    maxx = max(g.bounds[2] for g in all_geoms)
    maxy = max(g.bounds[3] for g in all_geoms)

    is_wgs84 = (abs(minx) <= 180.0 and abs(maxx) <= 180.0 and abs(miny) <= 90.0 and abs(maxy) <= 90.0)
    proj = LocalProjection.from_bbox(miny, minx, maxy, maxx) if is_wgs84 else None
    cx_raw = (minx + maxx) * 0.5
    cy_raw = (miny + maxy) * 0.5

    def _to_local_poly(p: Polygon) -> Optional[Polygon]:
        try:
            if proj is not None:
                ext = [proj.project(y, x) for x, y in p.exterior.coords]
                holes = [[proj.project(y, x) for x, y in h.coords] for h in p.interiors]
            else:
                ext = [(x - cx_raw, y - cy_raw) for x, y in p.exterior.coords]
                holes = [[(x - cx_raw, y - cy_raw) for x, y in h.coords] for h in p.interiors]
            lp = Polygon(ext, holes)
            if not lp.is_valid:
                lp = lp.buffer(0)
            return lp if not lp.is_empty else None
        except Exception:
            return None

    def _to_local_line(ls: LineString) -> Optional[LineString]:
        try:
            if proj is not None:
                pts = [proj.project(y, x) for x, y in ls.coords]
            else:
                pts = [(x - cx_raw, y - cy_raw) for x, y in ls.coords]
            return LineString(pts) if len(pts) >= 2 else None
        except Exception:
            return None

    span_w = proj.width_meters if proj is not None else max(10.0, maxx - minx)
    span_d = proj.depth_meters if proj is not None else max(10.0, maxy - miny)
    auto_r = max(100.0, min(span_w, span_d) * 0.48)
    radius_m = float(radius_meters) if radius_meters > 0 else auto_r
    circle_geom = Point(0.0, 0.0).buffer(radius_m, resolution=48)

    svg_cx, svg_cy, svg_r = 500.0, 500.0, 470.0
    svg_scale = svg_r / max(1.0, radius_m)
    simp_tol = max(0.25, radius_m / 1800.0)

    buildings_out: List[Dict[str, Any]] = []
    for p, h, flr, yr, u in raw_buildings:
        lp = _to_local_poly(p)
        if lp is None or not lp.intersects(circle_geom):
            continue
        cp = lp.intersection(circle_geom)
        for sp in _extract_polys(cp):
            if sp.area < 3.0:
                continue
            for sub in _extract_polys(sp.simplify(simp_tol, preserve_topology=True)):
                d = _poly_to_svg_path(sub, svg_cx, svg_cy, svg_scale)
                if d:
                    buildings_out.append({"d": d, "h": round(h, 1), "flr": flr, "yr": yr, "u": u})

    zoning_out: List[Dict[str, Any]] = []
    for p, zcat, zlbl in raw_zoning:
        lp = _to_local_poly(p)
        if lp is None or not lp.intersects(circle_geom):
            continue
        cp = lp.intersection(circle_geom)
        for sp in _extract_polys(cp):
            if sp.area < 10.0:
                continue
            for sub in _extract_polys(sp.simplify(max(0.5, simp_tol * 2), preserve_topology=True)):
                d = _poly_to_svg_path(sub, svg_cx, svg_cy, svg_scale)
                if d:
                    zoning_out.append({"d": d, "c": zcat, "label": zlbl})

    road_paths: List[Dict[str, Any]] = []
    for ls, bt in raw_roads:
        ll = _to_local_line(ls)
        if ll is None or not ll.intersects(circle_geom):
            continue
        cl = ll.intersection(circle_geom)
        sub_lines = [cl] if isinstance(cl, LineString) else (list(cl.geoms) if hasattr(cl, "geoms") else [])
        sw_px = max(1.0, min(14.0, bt * svg_scale * 0.72))
        for sl in sub_lines:
            if not isinstance(sl, LineString) or sl.length < 2.0:
                continue
            spts = list(sl.simplify(simp_tol, preserve_topology=False).coords)
            if len(spts) < 2:
                continue
            seg = [f"M{svg_cx + spts[0][0] * svg_scale:.1f},{svg_cy - spts[0][1] * svg_scale:.1f}"]
            for x, y in spts[1:]:
                seg.append(f"L{svg_cx + x * svg_scale:.1f},{svg_cy - y * svg_scale:.1f}")
            road_paths.append({"d": "".join(seg), "w": round(sw_px, 2)})

    aerial_data_url = ""
    if is_wgs84 and proj is not None:
        try:
            dlat = radius_m / 111320.0
            dlng = radius_m / (111320.0 * math.cos(math.radians(cy_raw)))
            sat_img = await fetch_satellite_image(
                cy_raw - dlat, cx_raw - dlng, cy_raw + dlat, cx_raw + dlng,
                radius_m * 2.0, radius_m * 2.0, vworld_key=DEFAULT_VWORLD_API_KEY,
            )
            if sat_img is not None and getattr(sat_img, "rgb", None) is not None:
                pil = Image.fromarray(sat_img.rgb).resize((800, 800), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                pil.save(buf, format="JPEG", quality=86)
                aerial_data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            aerial_data_url = ""

    return {
        "center_lat": round(cy_raw, 6) if is_wgs84 else 0.0,
        "center_lng": round(cx_raw, 6) if is_wgs84 else 0.0,
        "radius_meters": round(radius_m, 1),
        "building_count": len(buildings_out),
        "zoning_count": len(zoning_out),
        "aerial_data_url": aerial_data_url,
        "buildings": buildings_out,
        "zoning": zoning_out,
        "roads": road_paths,
        "source": "ngii_shp",
        "detected_layers": detected_layers,
    }
