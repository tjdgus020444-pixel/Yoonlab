from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import httpx
from shapely.geometry import Polygon

from .geo import LocalProjection
from .vworld_service import DEFAULT_VWORLD_API_KEY

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

USAGE_CATEGORY_MAP: Dict[str, Tuple[str, str]] = {
    "apartments": ("residential", "주거 (공동/단독)"),
    "residential": ("residential", "주거 (공동/단독)"),
    "house": ("residential", "주거 (공동/단독)"),
    "detached": ("residential", "주거 (공동/단독)"),
    "semidetached_house": ("residential", "주거 (공동/단독)"),
    "terrace": ("residential", "주거 (공동/단독)"),
    "dormitory": ("residential", "주거 (공동/단독)"),
    "commercial": ("commercial", "상업 · 근린생활"),
    "retail": ("commercial", "상업 · 근린생활"),
    "supermarket": ("commercial", "상업 · 근린생활"),
    "hotel": ("commercial", "상업 · 근린생활"),
    "office": ("office", "업무 · 오피스"),
    "school": ("public", "교육 · 공공 · 문화"),
    "university": ("public", "교육 · 공공 · 문화"),
    "college": ("public", "교육 · 공공 · 문화"),
    "kindergarten": ("public", "교육 · 공공 · 문화"),
    "hospital": ("public", "교육 · 공공 · 문화"),
    "public": ("public", "교육 · 공공 · 문화"),
    "civic": ("public", "교육 · 공공 · 문화"),
    "government": ("public", "교육 · 공공 · 문화"),
    "museum": ("public", "교육 · 공공 · 문화"),
    "church": ("public", "교육 · 공공 · 문화"),
    "train_station": ("public", "교육 · 공공 · 문화"),
    "industrial": ("industrial", "산업 · 물류"),
    "warehouse": ("industrial", "산업 · 물류"),
    "factory": ("industrial", "산업 · 물류"),
}

TYPE_DEFAULT_HEIGHT: Dict[str, float] = {
    "apartments": 24.0,
    "residential": 12.0,
    "house": 6.5,
    "detached": 6.5,
    "commercial": 16.0,
    "office": 22.0,
    "retail": 8.0,
    "school": 12.0,
    "university": 16.0,
    "hospital": 20.0,
    "hotel": 24.0,
    "industrial": 9.0,
    "warehouse": 8.0,
    "garage": 3.5,
    "shed": 3.0,
    "roof": 4.0,
}

ROAD_WIDTHS: Dict[str, float] = {
    "motorway": 16.0,
    "trunk": 14.0,
    "primary": 11.0,
    "secondary": 9.0,
    "tertiary": 7.5,
    "residential": 5.5,
    "unclassified": 5.0,
    "living_street": 4.5,
    "service": 3.8,
    "pedestrian": 3.5,
    "footway": 2.0,
    "cycleway": 2.2,
}


@dataclass
class BuildingItem:
    id: str
    outer: List[Tuple[float, float]]
    holes: List[List[Tuple[float, float]]] = field(default_factory=list)
    height: float = 10.0
    min_height: float = 0.0
    levels: Optional[float] = None
    raw_type: str = "yes"
    usage_category: str = "other"
    usage_label: str = "기타 / 미분류"
    name: Optional[str] = None
    footprint_area: float = 0.0
    is_part: bool = False


@dataclass
class RoadItem:
    id: str
    points: List[Tuple[float, float]]
    highway_type: str
    width: float
    lanes: Optional[int] = None
    oneway: bool = False
    is_footway: bool = False
    is_crossing_way: bool = False
    is_bridge: bool = False
    sidewalk_tag: Optional[str] = None
    name: Optional[str] = None


@dataclass
class CrossingItem:
    id: str
    point: Tuple[float, float]


@dataclass
class AreaItem:
    id: str
    outer: List[Tuple[float, float]]
    holes: List[List[Tuple[float, float]]] = field(default_factory=list)
    kind: str = "park"
    name: Optional[str] = None


@dataclass
class OsmSiteData:
    buildings: List[BuildingItem]
    roads: List[RoadItem]
    crossings: List[CrossingItem]
    water: List[AreaItem]
    greenery: List[AreaItem]
    sea: List[AreaItem] = field(default_factory=list)
    railways: List[RoadItem] = field(default_factory=list)
    bridges: List[AreaItem] = field(default_factory=list)


def _parse_height(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(m|meter|meters|ft|feet|')?\s*$", raw.lower())
    if not m:
        return None
    val = float(m.group(1))
    if val <= 0:
        return None
    unit = m.group(2)
    if unit in ("ft", "feet", "'"):
        return val * 0.3048
    return val


def _infer_height(
    tags: Dict[str, str], default_height: float
) -> Tuple[float, float, Optional[float]]:
    min_h = _parse_height(tags.get("min_height")) or 0.0
    min_lv_raw = tags.get("building:min_level")
    if min_h == 0.0 and min_lv_raw:
        try:
            mlv = float(min_lv_raw)
            if mlv > 0:
                min_h = mlv * 3.3
        except ValueError:
            pass

    h = _parse_height(tags.get("height"))
    levels_raw = tags.get("building:levels")
    levels: Optional[float] = None
    if levels_raw:
        try:
            lv = float(levels_raw)
            if lv > 0:
                levels = lv
        except ValueError:
            pass

    if h is not None:
        return (max(min_h + 2.0, h), min_h, levels)
    if levels is not None:
        btype = tags.get("building", "").lower()
        floor_h = 4.5 if btype in ("industrial", "warehouse") else 3.3
        return (max(min_h + 2.5, levels * floor_h), min_h, levels)

    btype = (tags.get("building") or tags.get("building:part") or "").lower()
    return (max(min_h + 2.5, TYPE_DEFAULT_HEIGHT.get(btype, default_height)), min_h, None)


def _classify_usage(tags: Dict[str, str]) -> Tuple[str, str]:
    btype = (tags.get("building") or tags.get("building:part") or "yes").lower()
    if btype in USAGE_CATEGORY_MAP:
        return USAGE_CATEGORY_MAP[btype]
    amenity = tags.get("amenity", "").lower()
    if amenity in ("school", "university", "hospital", "library", "townhall", "community_centre"):
        return ("public", "교육 · 공공 · 문화")
    if tags.get("shop") or amenity in ("restaurant", "cafe", "bank"):
        return ("commercial", "상업 · 근린생활")
    if tags.get("office"):
        return ("office", "업무 · 오피스")
    return ("other", "기타 / 미분류")


def _stitch_rings(way_node_lists: List[List[int]]) -> List[List[int]]:
    rings: List[List[int]] = []
    open_ways: List[List[int]] = []
    for nodes in way_node_lists:
        if len(nodes) < 2:
            continue
        if nodes[0] == nodes[-1] and len(nodes) >= 4:
            rings.append(nodes[:-1])
        else:
            open_ways.append(list(nodes))

    while open_ways:
        cur = open_ways.pop(0)
        extended = True
        while extended and cur[0] != cur[-1]:
            extended = False
            tail = cur[-1]
            for i, cand in enumerate(open_ways):
                if cand[0] == tail:
                    cur.extend(cand[1:])
                    open_ways.pop(i)
                    extended = True
                    break
                if cand[-1] == tail:
                    cur.extend(reversed(cand[:-1]))
                    open_ways.pop(i)
                    extended = True
                    break
        if len(cur) >= 3:
            if cur[0] == cur[-1]:
                cur.pop()
            if len(cur) >= 3:
                rings.append(cur)
    return rings


async def _fetch_vworld_site_buildings(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    default_building_height: float,
    api_key: Optional[str] = None,
) -> List[BuildingItem]:
    """Fetch official surveyed Korean buildings (lt_c_bldginfo) with real heights & floor counts."""
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    if not key:
        return []
    mlat = (south + north) * 0.5
    mlng = (west + east) * 0.5
    quads = [
        (south, west, mlat, mlng),
        (south, mlng, mlat, east),
        (mlat, west, north, mlng),
        (mlat, mlng, north, east),
    ]
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(12.0, connect=5.0),
        headers={"Referer": "http://localhost:5173/"},
    ) as client:
        async def _get_q(tb: Tuple[float, float, float, float]) -> List[dict]:
            ts, tw, tn, te = tb
            try:
                r = await client.get(
                    "https://api.vworld.kr/req/wfs",
                    params={
                        "key": key,
                        "service": "WFS",
                        "version": "1.1.0",
                        "request": "GetFeature",
                        "typename": "lt_c_bldginfo",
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

        results = await asyncio.gather(*[_get_q(q) for q in quads])

    buildings: List[BuildingItem] = []
    seen = set()
    for feats in results:
        for feat in feats:
            fid = str(feat.get("id") or "")
            if fid and fid in seen:
                continue
            if fid:
                seen.add(fid)
            props = feat.get("properties") or {}
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            raw_polys = []
            if gtype == "Polygon" and coords:
                raw_polys.append(coords)
            elif gtype == "MultiPolygon":
                raw_polys.extend([p for p in coords if p])

            h_val = 0.0
            try:
                h_val = float(props.get("height") or 0.0)
            except Exception:
                h_val = 0.0
            flr_val: Optional[float] = None
            try:
                fv = float(props.get("grnd_flr") or 0.0)
                if fv > 0:
                    flr_val = fv
            except Exception:
                flr_val = None

            if h_val >= 2.5:
                height = h_val
            elif flr_val is not None:
                height = max(3.0, flr_val * 3.3)
            else:
                height = default_building_height

            name = (props.get("bld_nm") or props.get("dong_nm") or None)
            if isinstance(name, str):
                name = name.strip() or None

            for p_idx, rp in enumerate(raw_polys):
                ext = [proj.project(float(pt[1]), float(pt[0])) for pt in rp[0] if len(pt) >= 2]
                if len(ext) > 2 and ext[0] == ext[-1]:
                    ext.pop()
                if len(ext) < 3:
                    continue
                holes = []
                for h in rp[1:]:
                    hr = [proj.project(float(pt[1]), float(pt[0])) for pt in h if len(pt) >= 2]
                    if len(hr) > 2 and hr[0] == hr[-1]:
                        hr.pop()
                    if len(hr) >= 3:
                        holes.append(hr)
                try:
                    area = float(Polygon(ext, holes).area)
                except Exception:
                    area = 0.0
                if area < 4.0:
                    continue
                buildings.append(
                    BuildingItem(
                        id=f"vw-{fid}-{p_idx}",
                        outer=ext,
                        holes=holes,
                        height=height,
                        min_height=0.0,
                        levels=flr_val,
                        raw_type="yes",
                        usage_category="other",
                        usage_label="일반 건축물",
                        name=name,
                        footprint_area=area,
                    )
                )
    return buildings


async def _fetch_vworld_site_roads(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    api_key: Optional[str] = None,
) -> List[RoadItem]:
    """Fetch official surveyed Korean roads (lt_l_sprd) with real road widths (`road_bt`)."""
    key = (api_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    if not key:
        return []
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=5.0),
            headers={"Referer": "http://localhost:5173/"},
        ) as client:
            r = await client.get(
                "https://api.vworld.kr/req/wfs",
                params={
                    "key": key,
                    "service": "WFS",
                    "version": "1.1.0",
                    "request": "GetFeature",
                    "typename": "lt_l_sprd",
                    "output": "application/json",
                    "srsname": "EPSG:4326",
                    "bbox": f"{south:.6f},{west:.6f},{north:.6f},{east:.6f},EPSG:4326",
                    "maxFeatures": "1000",
                    "domain": "http://localhost:5173",
                },
            )
            if r.status_code != 200 or not r.text.startswith("{"):
                return []
            feats = r.json().get("features", []) or []
    except Exception:
        return []

    roads: List[RoadItem] = []
    for idx, feat in enumerate(feats):
        props = feat.get("properties") or {}
        rn = str(props.get("rn") or "").strip()
        try:
            bt = float(props.get("road_bt") or 0.0)
        except Exception:
            bt = 0.0
        is_alley = rn.endswith("길")
        if (not is_alley) and ("고속" in rn or rn.endswith("대로") or bt >= 24.0):
            hw = "primary"
            w = max(10.0, min(28.0, bt * 0.72 if bt > 0 else 14.0))
        elif (not is_alley) and (rn.endswith("로") or bt >= 12.0):
            hw = "secondary"
            w = max(7.0, min(18.0, bt * 0.72 if bt > 0 else 9.0))
        else:
            hw = "residential"
            w = max(4.2, min(10.0, bt * 0.75 if bt > 0 else 5.5))

        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        lines_raw = [coords] if gtype == "LineString" else (coords if gtype == "MultiLineString" else [])
        for l_idx, l_raw in enumerate(lines_raw):
            pts = [proj.project(float(pt[1]), float(pt[0])) for pt in l_raw if len(pt) >= 2]
            if len(pts) >= 2:
                roads.append(
                    RoadItem(
                        id=f"vw-road-{idx}-{l_idx}",
                        points=pts,
                        highway_type=hw,
                        width=w,
                        lanes=max(2, int(round(w / 3.3))) if w >= 6.5 else 1,
                        oneway=False,
                        is_footway=False,
                        name=rn or None,
                    )
                )
    return roads


async def fetch_osm_data(
    south: float,
    west: float,
    north: float,
    east: float,
    proj: LocalProjection,
    default_building_height: float = 10.0,
    vworld_key: Optional[str] = None,
) -> OsmSiteData:
    b = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
    query = f"""
[out:json][timeout:14];
(
  way["building"]({b});
  relation["building"]({b});
  way["building:part"]({b});
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street|service|pedestrian|footway|cycleway)$"]({b});
  node["highway"="crossing"]({b});
  way["natural"="water"]({b});
  way["waterway"="riverbank"]({b});
  way["natural"="bay"]({b});
  way["railway"~"^(rail|subway|light_rail|tram|narrow_gauge|monorail)$"]({b});
  way["man_made"="bridge"]({b});
  way["leisure"="park"]({b});
  way["landuse"~"^(forest|grass|recreation_ground|meadow|village_green)$"]({b});
  way["natural"~"^(wood|grassland)$"]({b});
);
out body;
>;
out skel qt;
""".strip()

    data = None
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0)) as client:
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                resp = await client.post(
                    endpoint,
                    data={"data": query},
                    headers={"Accept": "application/json"},
                )
                if resp.status_code != 200:
                    continue
                cand = resp.json()
                if isinstance(cand, dict) and cand.get("elements"):
                    data = cand
                    break
            except Exception:
                continue

    if data is None:
        data = {"elements": []}

    node_map: Dict[int, Tuple[float, float]] = {}
    way_map: Dict[int, Dict] = {}
    relations: List[Dict] = []
    crossings: List[CrossingItem] = []

    for el in data.get("elements", []):
        t = el.get("type")
        if t == "node":
            pt = proj.project(el["lat"], el["lon"])
            node_map[el["id"]] = pt
            ntags = el.get("tags")
            if ntags and ntags.get("highway") == "crossing":
                crossings.append(CrossingItem(id=f"cross-{el['id']}", point=pt))
        elif t == "way":
            way_map[el["id"]] = el
        elif t == "relation":
            relations.append(el)

    def resolve_ring(node_ids: List[int]) -> List[Tuple[float, float]]:
        pts = [node_map[nid] for nid in node_ids if nid in node_map]
        if len(pts) > 2 and pts[0] == pts[-1]:
            pts.pop()
        return pts

    buildings: List[BuildingItem] = []
    roads: List[RoadItem] = []
    water: List[AreaItem] = []
    sea: List[AreaItem] = []
    greenery: List[AreaItem] = []
    railways: List[RoadItem] = []
    bridges: List[AreaItem] = []
    consumed_ways = set()

    # 1. Multipolygon relations (buildings & water)
    for rel in relations:
        tags = rel.get("tags", {})
        is_bldg = bool(tags.get("building"))
        is_water = tags.get("natural") == "water" or tags.get("waterway") == "riverbank"
        if not is_bldg and not is_water:
            continue

        outer_lists: List[List[int]] = []
        inner_lists: List[List[int]] = []
        for m in rel.get("members", []):
            if m.get("type") != "way":
                continue
            w = way_map.get(m["ref"])
            if not w:
                continue
            consumed_ways.add(w["id"])
            if m.get("role") == "inner":
                inner_lists.append(w.get("nodes", []))
            else:
                outer_lists.append(w.get("nodes", []))

        outers = [resolve_ring(r) for r in _stitch_rings(outer_lists)]
        outers = [r for r in outers if len(r) >= 3]
        inners = [resolve_ring(r) for r in _stitch_rings(inner_lists)]
        inners = [r for r in inners if len(r) >= 3]

        for idx, outer in enumerate(outers):
            holes = inners if idx == 0 else []
            if is_bldg:
                height, min_h, levels = _infer_height(tags, default_building_height)
                cat, label = _classify_usage(tags)
                try:
                    area = float(Polygon(outer, holes).area)
                except Exception:
                    area = 0.0
                buildings.append(
                    BuildingItem(
                        id=f"rel-{rel['id']}-{idx}",
                        outer=outer,
                        holes=holes,
                        height=height,
                        min_height=min_h,
                        levels=levels,
                        raw_type=tags.get("building", "yes"),
                        usage_category=cat,
                        usage_label=label,
                        name=tags.get("name"),
                        footprint_area=area,
                    )
                )
            elif is_water:
                water.append(
                    AreaItem(
                        id=f"rel-water-{rel['id']}-{idx}",
                        outer=outer,
                        holes=holes,
                        kind="water",
                        name=tags.get("name"),
                    )
                )

    # 2. Standalone ways
    for wid, way in way_map.items():
        tags = way.get("tags")
        if not tags:
            continue

        is_bldg = bool(tags.get("building"))
        is_part = bool(tags.get("building:part")) and not is_bldg
        if (is_bldg or is_part) and wid not in consumed_ways:
            ring = resolve_ring(way.get("nodes", []))
            if len(ring) >= 3:
                height, min_h, levels = _infer_height(tags, default_building_height)
                cat, label = _classify_usage(tags)
                try:
                    area = float(Polygon(ring).area)
                except Exception:
                    area = 0.0
                buildings.append(
                    BuildingItem(
                        id=f"{'part' if is_part else 'way'}-{wid}",
                        outer=ring,
                        holes=[],
                        height=height,
                        min_height=min_h,
                        levels=levels,
                        raw_type=tags.get("building") or tags.get("building:part") or "yes",
                        usage_category=cat,
                        usage_label=label,
                        name=tags.get("name"),
                        footprint_area=area,
                        is_part=is_part,
                    )
                )
            continue

        if tags.get("highway"):
            pts = [node_map[nid] for nid in way.get("nodes", []) if nid in node_map]
            if len(pts) >= 2:
                hw = tags["highway"]
                is_foot = hw in ("footway", "pedestrian", "cycleway")
                is_crossing_way = (
                    tags.get("footway") == "crossing"
                    or tags.get("crossing") is not None
                )
                sw_tag = (tags.get("sidewalk") or "").lower() or None
                oneway_raw = (tags.get("oneway") or "").lower()
                is_oneway = oneway_raw in ("yes", "1", "true", "-1") or hw in (
                    "motorway",
                    "motorway_link",
                    "trunk_link",
                    "primary_link",
                    "secondary_link",
                )
                lanes_val: Optional[int] = None
                if tags.get("lanes"):
                    try:
                        lv = int(float(tags["lanes"]))
                        if 1 <= lv <= 12:
                            lanes_val = lv
                    except ValueError:
                        pass
                if lanes_val is None and not is_foot:
                    # Infer forward + backward if specified
                    lf = tags.get("lanes:forward")
                    lb = tags.get("lanes:backward")
                    if lf or lb:
                        try:
                            total = int(float(lf or 0)) + int(float(lb or 0))
                            if 1 <= total <= 12:
                                lanes_val = total
                        except ValueError:
                            pass
                base_w = ROAD_WIDTHS.get(hw, 4.5)
                if lanes_val and not is_foot:
                    base_w = max(3.5, lanes_val * 3.25)
                elif is_oneway and not is_foot:
                    base_w = max(4.0, base_w * 0.65)
                is_bridge_way = (tags.get("bridge") or "").lower() not in ("", "no", "false")
                roads.append(
                    RoadItem(
                        id=f"road-{wid}",
                        points=pts,
                        highway_type=hw,
                        width=base_w,
                        lanes=lanes_val,
                        oneway=is_oneway,
                        is_footway=is_foot,
                        is_crossing_way=is_crossing_way,
                        is_bridge=is_bridge_way,
                        sidewalk_tag=sw_tag,
                        name=tags.get("name"),
                    )
                )
            continue

        if tags.get("railway") in ("rail", "subway", "light_rail", "tram", "narrow_gauge", "monorail"):
            pts = [node_map[nid] for nid in way.get("nodes", []) if nid in node_map]
            if len(pts) >= 2 and (tags.get("tunnel") or "").lower() not in ("yes", "1", "true"):
                rw_type = str(tags.get("railway"))
                rw_w = 4.6 if rw_type == "rail" else 3.6
                railways.append(
                    RoadItem(
                        id=f"rail-{wid}",
                        points=pts,
                        highway_type=rw_type,
                        width=rw_w,
                        is_bridge=(tags.get("bridge") or "").lower() not in ("", "no", "false"),
                        name=tags.get("name"),
                    )
                )
            continue

        if tags.get("man_made") == "bridge" and wid not in consumed_ways:
            ring = resolve_ring(way.get("nodes", []))
            if len(ring) >= 3:
                bridges.append(
                    AreaItem(
                        id=f"bridge-{wid}",
                        outer=ring,
                        kind="bridge",
                        name=tags.get("name"),
                    )
                )
            continue

        if tags.get("natural") == "bay" and wid not in consumed_ways:
            ring = resolve_ring(way.get("nodes", []))
            if len(ring) >= 3:
                sea.append(
                    AreaItem(
                        id=f"sea-{wid}",
                        outer=ring,
                        kind="sea",
                        name=tags.get("name"),
                    )
                )
            continue

        if (
            tags.get("natural") == "water" or tags.get("waterway") == "riverbank"
        ) and wid not in consumed_ways:
            ring = resolve_ring(way.get("nodes", []))
            if len(ring) >= 3:
                w_sub = (tags.get("water") or "").lower()
                target_bucket = sea if w_sub in ("sea", "ocean", "bay", "strait") else water
                target_bucket.append(
                    AreaItem(
                        id=f"water-{wid}",
                        outer=ring,
                        kind="sea" if target_bucket is sea else "river",
                        name=tags.get("name"),
                    )
                )
            continue

        is_green = (
            tags.get("leisure") == "park"
            or tags.get("landuse") in ("forest", "grass", "recreation_ground", "meadow", "village_green")
            or tags.get("natural") in ("wood", "grassland")
        )
        if is_green and wid not in consumed_ways:
            ring = resolve_ring(way.get("nodes", []))
            if len(ring) >= 3:
                greenery.append(
                    AreaItem(
                        id=f"green-{wid}",
                        outer=ring,
                        kind=tags.get("leisure") or tags.get("landuse") or tags.get("natural") or "park",
                        name=tags.get("name"),
                    )
                )

    # Official VWorld fallback if Overpass is down or returned no buildings / no roads
    if not buildings or not roads:
        vw_b_coro = (
            _fetch_vworld_site_buildings(
                south, west, north, east, proj, default_building_height, api_key=vworld_key
            )
            if not buildings
            else asyncio.sleep(0, result=[])
        )
        vw_r_coro = (
            _fetch_vworld_site_roads(south, west, north, east, proj, api_key=vworld_key)
            if not roads
            else asyncio.sleep(0, result=[])
        )
        vw_b, vw_r = await asyncio.gather(vw_b_coro, vw_r_coro)
        if not buildings:
            buildings = vw_b
        if not roads:
            roads = vw_r

    return OsmSiteData(
        buildings=buildings,
        roads=roads,
        crossings=crossings,
        water=water,
        greenery=greenery,
        sea=sea,
        railways=railways,
        bridges=bridges,
    )
