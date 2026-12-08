from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import httpx

from .geo import LocalProjection

VWORLD_WFS_URL = "https://api.vworld.kr/req/wfs"
DEFAULT_VWORLD_API_KEY = "BC66F4FF-12D6-4CD9-9F97-046A0BAEB7F9"
DEFAULT_NGII_API_KEY = "7AF09D2CA8018469855027ED10B4B9D8B9163D2531"


@dataclass
class HDLineMark:
    """NGII HD-Map B2_SURFACELINEMARK (surveyed lane lines, centerlines, stop lines, curb lines)."""
    id: str
    points: List[Tuple[float, float]]
    color_code: str  # 'yellow' | 'white' | 'blue'
    is_dashed: bool
    is_double: bool
    kind: str  # '501'=center, '503'=lane, '506'=solid, '515'=curb/nopark, '530'=stop


@dataclass
class HDSurfaceMark:
    """NGII HD-Map B3_SURFACEMARK (surveyed crosswalks, turn arrows, safety zones)."""
    id: str
    outer: List[Tuple[float, float]]
    holes: List[List[Tuple[float, float]]]
    kind: str  # '5321'=crosswalk, '5371'..'5391'=arrows, '531'=safety
    is_crosswalk: bool


@dataclass
class HDSidewalkPoly:
    """NGII HD-Map A4_SUBSIDIARYSECTION (surveyed sidewalk polygons with real corner fillets)."""
    id: str
    outer: List[Tuple[float, float]]
    holes: List[List[Tuple[float, float]]]
    name: str = ""


@dataclass
class HDMapData:
    line_marks: List[HDLineMark] = field(default_factory=list)
    surface_marks: List[HDSurfaceMark] = field(default_factory=list)
    sidewalks: List[HDSidewalkPoly] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return bool(self.line_marks or self.surface_marks or self.sidewalks)


async def _fetch_wfs_layer(
    client: httpx.AsyncClient,
    key: str,
    typename: str,
    south: float,
    west: float,
    north: float,
    east: float,
    max_features: int = 1000,
) -> List[dict]:
    params = {
        "key": key,
        "service": "WFS",
        "version": "1.1.0",
        "request": "GetFeature",
        "typename": typename,
        "output": "application/json",
        "srsname": "EPSG:4326",
        "bbox": f"{south:.6f},{west:.6f},{north:.6f},{east:.6f},EPSG:4326",
        "maxFeatures": str(max_features),
        "domain": "http://localhost:5173",
    }
    try:
        resp = await client.get(VWORLD_WFS_URL, params=params)
        if resp.status_code != 200:
            return []
        data = resp.json()
        return data.get("features", []) or []
    except Exception:
        return []


def _parse_poly_rings(
    coords, gtype: str, proj: LocalProjection
) -> List[Tuple[List[Tuple[float, float]], List[List[Tuple[float, float]]]]]:
    poly_list = []
    if gtype == "Polygon" and coords:
        poly_list.append(coords)
    elif gtype == "MultiPolygon":
        for p in coords:
            if p:
                poly_list.append(p)

    results = []
    for rings in poly_list:
        outer = [proj.project(float(pt[1]), float(pt[0])) for pt in rings[0] if len(pt) >= 2]
        if len(outer) > 2 and outer[0] == outer[-1]:
            outer.pop()
        if len(outer) < 3:
            continue
        holes: List[List[Tuple[float, float]]] = []
        for h_raw in rings[1:]:
            hp = [proj.project(float(pt[1]), float(pt[0])) for pt in h_raw if len(pt) >= 2]
            if len(hp) > 2 and hp[0] == hp[-1]:
                hp.pop()
            if len(hp) >= 3:
                holes.append(hp)
        results.append((outer, holes))
    return results


async def fetch_ngii_hdmap_data(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    api_key: Optional[str] = None,
) -> HDMapData:
    """
    Fetch NGII High-Definition Road Map (정밀도로지도) vector layers via VWorld WFS:
    - lt_l_b2surfacelinemark (B2): surveyed centerlines, lane dividers, curb lines, stop lines
    - lt_c_b3surfacemark     (B3): surveyed crosswalks, turn arrows, safety zones
    - lt_c_a4subsidiarysection (A4): surveyed sidewalk polygons with actual corner fillets
    """
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    if not key or key.startswith("http"):
        return HDMapData()

    async with httpx.AsyncClient(
        timeout=14.0,
        headers={"Referer": "http://localhost:5173/"},
    ) as client:
        b2_feats, b3_feats, a4_feats = await asyncio.gather(
            _fetch_wfs_layer(client, key, "lt_l_b2surfacelinemark", south, west, north, east, 1000),
            _fetch_wfs_layer(client, key, "lt_c_b3surfacemark", south, west, north, east, 1000),
            _fetch_wfs_layer(client, key, "lt_c_a4subsidiarysection", south, west, north, east, 500),
        )

    line_marks: List[HDLineMark] = []
    for idx, feat in enumerate(b2_feats):
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []

        ltype = str(props.get("type") or "211").strip()
        kind = str(props.get("kind") or "").strip()
        c_digit = ltype[0] if len(ltype) >= 1 else "2"
        d_digit = ltype[1] if len(ltype) >= 2 else "1"
        s_digit = ltype[2] if len(ltype) >= 3 else "1"

        color_code = "yellow" if c_digit == "1" else ("blue" if c_digit == "3" else "white")
        is_double = d_digit == "2"
        is_dashed = s_digit == "2"

        lines_raw = []
        if gtype == "LineString" and coords:
            lines_raw.append(coords)
        elif gtype == "MultiLineString":
            lines_raw.extend(coords)

        for l_idx, l_raw in enumerate(lines_raw):
            pts = [proj.project(float(pt[1]), float(pt[0])) for pt in l_raw if len(pt) >= 2]
            if len(pts) >= 2:
                line_marks.append(
                    HDLineMark(
                        id=f"hd-b2-{idx}-{l_idx}",
                        points=pts,
                        color_code=color_code,
                        is_dashed=is_dashed,
                        is_double=is_double,
                        kind=kind,
                    )
                )

    surface_marks: List[HDSurfaceMark] = []
    for idx, feat in enumerate(b3_feats):
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        kind = str(props.get("kind") or "").strip()
        is_crosswalk = kind == "5321" or str(props.get("type") or "") == "5"
        for p_idx, (outer, holes) in enumerate(
            _parse_poly_rings(geom.get("coordinates"), geom.get("type", ""), proj)
        ):
            surface_marks.append(
                HDSurfaceMark(
                    id=f"hd-b3-{idx}-{p_idx}",
                    outer=outer,
                    holes=holes,
                    kind=kind,
                    is_crosswalk=is_crosswalk,
                )
            )

    sidewalks: List[HDSidewalkPoly] = []
    for idx, feat in enumerate(a4_feats):
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        name = str(props.get("name") or "")
        for p_idx, (outer, holes) in enumerate(
            _parse_poly_rings(geom.get("coordinates"), geom.get("type", ""), proj)
        ):
            sidewalks.append(
                HDSidewalkPoly(
                    id=f"hd-a4-{idx}-{p_idx}",
                    outer=outer,
                    holes=holes,
                    name=name,
                )
            )

    return HDMapData(
        line_marks=line_marks,
        surface_marks=surface_marks,
        sidewalks=sidewalks,
    )
