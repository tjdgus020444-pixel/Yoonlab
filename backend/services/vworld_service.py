from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Tuple
import httpx

from .geo import LocalProjection

VWORLD_DATA_URL = "https://api.vworld.kr/req/data"
DEFAULT_VWORLD_API_KEY = "BC66F4FF-12D6-4CD9-9F97-046A0BAEB7F9"


@dataclass
class ParcelItem:
    id: str
    outer: List[Tuple[float, float]]
    holes: List[List[Tuple[float, float]]]
    pnu: Optional[str] = None
    jibun: Optional[str] = None
    jimok: str = ""  # Last Hangul land-category char: '도', '대', '천', '공', '임', etc.


def _extract_jimok(jibun: Optional[str], bubun: Optional[str] = None) -> str:
    raw = (jibun or bubun or "").strip()
    if not raw:
        return ""
    last = raw[-1]
    if "\uac00" <= last <= "\ud7a3":
        return last
    return ""


async def fetch_vworld_parcels(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    api_key: Optional[str] = None,
) -> List[ParcelItem]:
    """
    Fetch South Korea cadastral parcel boundaries (연속지적도 LP_PA_CBND_BUBUN)
    with full survey-accurate corner bevels/fillets (가각전제) and land category (지목).
    """
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    if not key or key.startswith("http"):
        return []

    parcels: List[ParcelItem] = []

    try:
        async with httpx.AsyncClient(
            timeout=14.0,
            headers={"Referer": "http://localhost:5173/"},
        ) as client:
            for page in range(1, 4):
                params = {
                    "service": "data",
                    "request": "GetFeature",
                    "data": "LP_PA_CBND_BUBUN",
                    "key": key,
                    "format": "json",
                    "size": "1000",
                    "page": str(page),
                    "geometry": "true",
                    "attribute": "true",
                    "crs": "EPSG:4326",
                    "geomFilter": f"BOX({west:.6f},{south:.6f},{east:.6f},{north:.6f})",
                    "domain": "http://localhost:5173",
                }
                resp = await client.get(VWORLD_DATA_URL, params=params)
                if resp.status_code != 200:
                    break
                payload = resp.json()
                response_node = payload.get("response", {})
                if response_node.get("status") != "OK":
                    break

                result_node = response_node.get("result", {})
                fc = result_node.get("featureCollection", {})
                features = fc.get("features", [])
                if not features:
                    break

                for idx, feat in enumerate(features):
                    geom = feat.get("geometry") or {}
                    props = feat.get("properties") or {}
                    gtype = geom.get("type")
                    coords = geom.get("coordinates") or []

                    jibun = props.get("jibun")
                    jimok = _extract_jimok(jibun, props.get("bubun"))

                    poly_list = []
                    if gtype == "Polygon" and coords:
                        poly_list.append(coords)
                    elif gtype == "MultiPolygon":
                        for poly in coords:
                            if poly:
                                poly_list.append(poly)

                    for p_idx, poly_rings in enumerate(poly_list):
                        outer_raw = poly_rings[0]
                        outer_pts = [
                            proj.project(float(pt[1]), float(pt[0]))
                            for pt in outer_raw
                            if len(pt) >= 2
                        ]
                        if len(outer_pts) > 2 and outer_pts[0] == outer_pts[-1]:
                            outer_pts.pop()
                        if len(outer_pts) < 3:
                            continue

                        holes_pts: List[List[Tuple[float, float]]] = []
                        for h_raw in poly_rings[1:]:
                            hp = [
                                proj.project(float(pt[1]), float(pt[0]))
                                for pt in h_raw
                                if len(pt) >= 2
                            ]
                            if len(hp) > 2 and hp[0] == hp[-1]:
                                hp.pop()
                            if len(hp) >= 3:
                                holes_pts.append(hp)

                        parcels.append(
                            ParcelItem(
                                id=f"parcel-p{page}-{idx}-{p_idx}",
                                outer=outer_pts,
                                holes=holes_pts,
                                pnu=props.get("pnu"),
                                jibun=jibun,
                                jimok=jimok,
                            )
                        )

                page_info = response_node.get("page", {})
                total_pages = int(page_info.get("total", 1) or 1)
                if page >= total_pages or len(features) < 1000:
                    break
    except Exception:
        pass

    return parcels
