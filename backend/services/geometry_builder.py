from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import ezdxf
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box
from shapely.ops import linemerge, substring, triangulate, unary_union
from shapely.strtree import STRtree

from .elevation_service import TerrainGrid
from .hdmap_service import HDMapData
from .osm_service import AreaItem, BuildingItem, CrossingItem, OsmSiteData, RoadItem
from .satellite_markings import (
    SatelliteImageData,
    extract_missing_markings_from_satellite,
    refine_sidewalks_with_satellite,
)
from .vworld_service import ParcelItem

Vec3 = Tuple[float, float, float]
Tri = Tuple[int, int, int]
Segment3D = Tuple[Vec3, Vec3]

Z_ROAD = 0.000
Z_SIDEWALK = 0.000
Z_GREENERY = 0.006
Z_WATER = 0.008
Z_CURB_TOP = 0.010
Z_MARKING = 0.014
Z_CROSSWALK = 0.016
Z_PARCEL = 0.018


@dataclass
class MeshLayer:
    name: str
    vertices: List[Vec3] = field(default_factory=list)
    faces: List[Tri] = field(default_factory=list)

    def add_triangle(self, a: Vec3, b: Vec3, c: Vec3) -> None:
        base = len(self.vertices)
        self.vertices.extend([a, b, c])
        self.faces.append((base, base + 1, base + 2))

    def add_quad(self, a: Vec3, b: Vec3, c: Vec3, d: Vec3) -> None:
        base = len(self.vertices)
        self.vertices.extend([a, b, c, d])
        self.faces.append((base, base + 1, base + 2))
        self.faces.append((base, base + 2, base + 3))


@dataclass
class ExtrudedBuildingSpec:
    id: str
    name: str
    usage_category: str
    usage_label: str
    outer: List[Tuple[float, float]]
    z_bottom: float
    z_top: float
    height: float
    levels: Optional[float]
    area_sqm: float


@dataclass
class PlanarPolySpec:
    """Clean 2D polygon (+ holes) and elevation for triangulation-free Rhino Breps."""
    outer: List[Tuple[float, float]]
    holes: List[List[Tuple[float, float]]]
    z_base: float
    thickness: float = 0.0


@dataclass
class SiteMeshModel:
    terrain: MeshLayer
    base: MeshLayer
    buildings: MeshLayer
    roads: MeshLayer
    sidewalks: MeshLayer
    curbs: MeshLayer
    crosswalks: MeshLayer
    centerlines: MeshLayer
    road_markings: MeshLayer
    water: MeshLayer
    sea: MeshLayer
    greenery: MeshLayer
    railways_bridges: MeshLayer
    building_specs: List[ExtrudedBuildingSpec] = field(default_factory=list)
    contour_segments: List[Segment3D] = field(default_factory=list)
    parcel_polylines: List[List[Vec3]] = field(default_factory=list)
    crosswalk_count: int = 0
    hdmap_mark_count: int = 0
    satellite_recovered_count: int = 0
    satellite_source: str = ""
    terrain_grid_pts: List[List[Vec3]] = field(default_factory=list)
    base_bottom_z: float = -12.0
    is_flat_terrain: bool = False
    clean_terrain_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_parcel_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_road_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_sidewalk_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_water_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_sea_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_greenery_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_crosswalk_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_centerline_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_marking_polys: List[PlanarPolySpec] = field(default_factory=list)
    clean_rail_bridge_polys: List[PlanarPolySpec] = field(default_factory=list)

    def all_layers(self) -> List[MeshLayer]:
        """Strictly the 11 architectural site model layers requested by the user."""
        return [
            self.roads,
            self.sidewalks,
            self.water,
            self.sea,
            self.greenery,
            self.terrain,
            self.curbs,
            self.buildings,
            self.road_markings,
            self.centerlines,
            self.railways_bridges,
        ]


def _extract_lines(geom) -> List[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 0.3 else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and g.length > 0.3]
    if hasattr(geom, "geoms"):
        out: List[LineString] = []
        for g in geom.geoms:
            out.extend(_extract_lines(g))
        return out
    return []


def _offset_line(line: LineString, dist: float) -> List[LineString]:
    """Return parallel-offset LineStrings (dist > 0 left, dist < 0 right, 0 = original)."""
    if abs(dist) < 1e-4:
        return [line]
    side = "left" if dist > 0 else "right"
    try:
        off = line.parallel_offset(abs(dist), side, join_style=2, mitre_limit=3.0)
        return _extract_lines(off)
    except Exception:
        return []


def _emit_marking_poly(
    poly: Polygon,
    projector: _RoadSurfaceProjector,
    target_layer: MeshLayer,
    clean_out: Optional[List[PlanarPolySpec]],
    carriageway_clip: Optional[object],
    z_bias: float = 0.016,
) -> bool:
    added = False
    for sp in _extract_polygons(poly, min_area=1e-4):
        if projector.project_and_split_polygon(sp, target_layer, z_bias=z_bias):
            added = True
            if clean_out is not None:
                cpoly = sp
                if carriageway_clip is not None:
                    try:
                        cpoly = sp.intersection(carriageway_clip)
                    except Exception:
                        cpoly = sp
                for cp in _extract_polygons(cpoly, min_area=1e-4):
                    spec = _poly_to_planar_spec(cp, Z_ROAD + z_bias, 0.0)
                    if spec:
                        clean_out.append(spec)
    return added


def _add_curved_stripe(
    base_line: LineString,
    offset_dist: float,
    half_width: float,
    exclusion_zone: Optional[object],
    projector: _RoadSurfaceProjector,
    target_layer: MeshLayer,
    clean_out: Optional[List[PlanarPolySpec]],
    carriageway_clip: Optional[object],
    dashed: bool = False,
    dash_len: float = 3.0,
    gap_len: float = 5.0,
    z_bias: float = 0.016,
) -> None:
    """
    Generate continuous solid or arc-length dashed lane markings that smoothly follow
    curved LineStrings, clipped cleanly outside intersections and crosswalks.
    """
    for off_line in _offset_line(base_line, offset_dist):
        clipped = off_line
        if exclusion_zone is not None:
            try:
                clipped = off_line.difference(exclusion_zone)
            except Exception:
                clipped = off_line

        for seg in _extract_lines(clipped):
            if seg.length < 0.7:
                continue
            if not dashed:
                try:
                    ribbon = seg.buffer(half_width, cap_style=2, join_style=2)
                    _emit_marking_poly(
                        ribbon,
                        projector,
                        target_layer,
                        clean_out,
                        carriageway_clip,
                        z_bias=z_bias,
                    )
                except Exception:
                    continue
            else:
                step = dash_len + gap_len
                s = 0.2
                total_len = seg.length
                while s + 0.5 < total_len:
                    end_s = min(total_len - 0.15, s + dash_len)
                    if end_s - s >= 0.5:
                        try:
                            sub_line = substring(seg, s, end_s)
                            if isinstance(sub_line, LineString) and sub_line.length >= 0.45:
                                coords_d = list(sub_line.coords)
                                if len(coords_d) == 2:
                                    dx = coords_d[1][0] - coords_d[0][0]
                                    dy = coords_d[1][1] - coords_d[0][1]
                                    dl = math.hypot(dx, dy)
                                    if dl >= 0.45:
                                        ribbon = _make_oriented_rect_poly(
                                            (coords_d[0][0] + coords_d[1][0]) * 0.5,
                                            (coords_d[0][1] + coords_d[1][1]) * 0.5,
                                            dx / dl,
                                            dy / dl,
                                            dl * 0.5,
                                            half_width,
                                        )
                                    else:
                                        continue
                                else:
                                    ribbon = sub_line.buffer(half_width, cap_style=2, join_style=2)
                                # Skip dashes that would be diagonally sliced at road edges
                                if carriageway_clip is not None:
                                    if (ribbon.intersection(carriageway_clip).area / max(1e-6, ribbon.area)) < 0.85:
                                        s += step
                                        continue
                                _emit_marking_poly(
                                    ribbon,
                                    projector,
                                    target_layer,
                                    clean_out,
                                    None,
                                    z_bias=z_bias,
                                )
                        except Exception:
                            pass
                    s += step


def _add_stop_lines_for_crosswalk(
    cx: float,
    cy: float,
    tx: float,
    ty: float,
    road_width: float,
    oneway: bool,
    projector: _RoadSurfaceProjector,
    target_layer: MeshLayer,
    clean_out: Optional[List[PlanarPolySpec]],
    carriageway_clip: Optional[object],
) -> None:
    """Place Korean-standard 0.45m white stop lines ~2.2m before/after a crosswalk."""
    nx, ny = -ty, tx
    stop_dist = 3.8  # 1.65m half crosswalk + 2.15m setback
    half_len = 0.225  # 0.45m thick stop bar

    if oneway:
        # Full width stop line on approaching side
        sx = cx - tx * stop_dist
        sy = cy - ty * stop_dist
        rect = _make_oriented_rect_poly(
            sx, sy, tx, ty, half_len, max(1.0, road_width * 0.5 - 0.45)
        )
        _emit_marking_poly(rect, projector, target_layer, clean_out, carriageway_clip, z_bias=0.017)
    else:
        # Right-hand approach half on each side of the crosswalk (Korean right-hand traffic)
        half_bar = max(0.9, road_width * 0.25 - 0.35)
        lat_off = road_width * 0.25
        # Approach from -t direction -> right side is -n
        s1x = cx - tx * stop_dist - nx * lat_off
        s1y = cy - ty * stop_dist - ny * lat_off
        r1 = _make_oriented_rect_poly(s1x, s1y, tx, ty, half_len, half_bar)
        _emit_marking_poly(r1, projector, target_layer, clean_out, carriageway_clip, z_bias=0.017)
        # Approach from +t direction -> right side is +n
        s2x = cx + tx * stop_dist + nx * lat_off
        s2y = cy + ty * stop_dist + ny * lat_off
        r2 = _make_oriented_rect_poly(s2x, s2y, tx, ty, half_len, half_bar)
        _emit_marking_poly(r2, projector, target_layer, clean_out, carriageway_clip, z_bias=0.017)


def _extract_polygons(geom, min_area: float = 0.2) -> List[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > min_area else []
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if isinstance(g, Polygon) and g.area > min_area]
    if hasattr(geom, "geoms"):
        out: List[Polygon] = []
        for g in geom.geoms:
            out.extend(_extract_polygons(g, min_area=min_area))
        return out
    return []


def _triangulate_polygon(
    poly: Polygon,
    min_area: float = 1e-4,
) -> List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]]:
    try:
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.area < min_area:
            return []
        # Fast, exact fan triangulation for small convex polygons (e.g., rectangle ∩ road triangle)
        if not poly.interiors:
            ext = list(poly.exterior.coords)[:-1]
            if len(ext) == 3:
                return [((float(ext[0][0]), float(ext[0][1])), (float(ext[1][0]), float(ext[1][1])), (float(ext[2][0]), float(ext[2][1])))]
            if len(ext) <= 8 and abs(poly.area - poly.convex_hull.area) < 1e-5 * max(1.0, poly.area):
                p0 = (float(ext[0][0]), float(ext[0][1]))
                return [
                    (
                        p0,
                        (float(ext[i][0]), float(ext[i][1])),
                        (float(ext[i + 1][0]), float(ext[i + 1][1])),
                    )
                    for i in range(1, len(ext) - 1)
                ]
        raw_tris = triangulate(poly)
        result: List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]] = []
        for t in raw_tris:
            if t.is_empty:
                continue
            if poly.contains(t.representative_point()):
                coords = list(t.exterior.coords)[:3]
                if len(coords) == 3:
                    result.append(
                        (
                            (float(coords[0][0]), float(coords[0][1])),
                            (float(coords[1][0]), float(coords[1][1])),
                            (float(coords[2][0]), float(coords[2][1])),
                        )
                    )
        return result
    except Exception:
        return []


def _ensure_ccw(ring: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    area2 = 0.0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        area2 += (x1 * y2) - (x2 * y1)
    return list(reversed(ring)) if area2 < 0 else ring


def _extract_contours(
    grid_pts: List[List[Vec3]],
    interval: float,
) -> List[Segment3D]:
    if interval <= 0:
        return []
    rows = len(grid_pts)
    cols = len(grid_pts[0]) if rows > 0 else 0
    if rows < 2 or cols < 2:
        return []

    segments: List[Segment3D] = []

    def intersect_edge(p1: Vec3, p2: Vec3, lvl: float) -> Optional[Vec3]:
        d1 = p1[2] - lvl
        d2 = p2[2] - lvl
        if (d1 < 0 and d2 < 0) or (d1 > 0 and d2 > 0) or d1 == d2:
            return None
        t = d1 / (d1 - d2)
        return (
            p1[0] + (p2[0] - p1[0]) * t,
            p1[1] + (p2[1] - p1[1]) * t,
            lvl + 0.14,
        )

    def process_tri(a: Vec3, b: Vec3, c: Vec3) -> None:
        zmin = min(a[2], b[2], c[2])
        zmax = max(a[2], b[2], c[2])
        lvl = math.ceil(zmin / interval) * interval
        while lvl <= zmax + 1e-6:
            if lvl > 0.05:
                pts: List[Vec3] = []
                for e in (
                    intersect_edge(a, b, lvl),
                    intersect_edge(b, c, lvl),
                    intersect_edge(c, a, lvl),
                ):
                    if e is not None:
                        pts.append(e)
                if len(pts) >= 2:
                    segments.append((pts[0], pts[1]))
            lvl += interval

    for r in range(rows - 1):
        for c in range(cols - 1):
            a = grid_pts[r][c]
            b = grid_pts[r][c + 1]
            d = grid_pts[r + 1][c]
            e = grid_pts[r + 1][c + 1]
            process_tri(a, b, e)
            process_tri(a, e, d)

    return segments


def _subdivide_polygon_for_terrain(
    poly: Polygon, cell_size: float = 6.0
) -> List[Polygon]:
    """
    Split a polygon along a regular 2D grid so its triangulated mesh
    smoothly conforms to curved / sloped terrain surfaces.
    """
    minx, miny, maxx, maxy = poly.bounds
    if (maxx - minx) <= cell_size * 1.25 and (maxy - miny) <= cell_size * 1.25:
        return [poly]

    cells: List[Polygon] = []
    x = math.floor(minx / cell_size) * cell_size
    while x < maxx:
        y = math.floor(miny / cell_size) * cell_size
        while y < maxy:
            tile = box(x, y, x + cell_size, y + cell_size)
            if poly.intersects(tile):
                inter = poly.intersection(tile)
                cells.extend(_extract_polygons(inter))
            y += cell_size
        x += cell_size
    return cells if cells else [poly]


class _RoadSurfaceProjector:
    """
    Spatial index over triangulated 3D road mesh faces.
    Splits any 2D marking/crosswalk polygon against overlapping road triangles
    and projects vertices onto each triangle's exact plane (barycentric Z + bias),
    guaranteeing zero floating or clipping even on steep curved terrain.
    """

    def __init__(self, road_layer: MeshLayer) -> None:
        self.tri_polys: List[Polygon] = []
        self.tri_verts: List[Tuple[Vec3, Vec3, Vec3]] = []
        verts = road_layer.vertices
        for i0, i1, i2 in road_layer.faces:
            a, b, c = verts[i0], verts[i1], verts[i2]
            poly = Polygon([(a[0], a[1]), (b[0], b[1]), (c[0], c[1])])
            if poly.is_valid and poly.area > 1e-4:
                self.tri_polys.append(poly)
                self.tri_verts.append((a, b, c))
        self.tree = STRtree(self.tri_polys) if self.tri_polys else None

    @staticmethod
    def _plane_z(a: Vec3, b: Vec3, c: Vec3, x: float, y: float) -> float:
        ax, ay, az = a
        bx, by, bz = b
        cx, cy, cz = c
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(denom) < 1e-10:
            return (az + bz + cz) / 3.0
        w0 = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / denom
        w1 = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / denom
        w2 = 1.0 - w0 - w1
        return w0 * az + w1 * bz + w2 * cz

    def project_and_split_polygon(
        self,
        poly2d: Polygon,
        target_layer: MeshLayer,
        z_bias: float = 0.015,
    ) -> bool:
        if self.tree is None or poly2d.is_empty:
            return False
        hit_indices = self.tree.query(poly2d, predicate="intersects")
        added = False
        for idx in hit_indices:
            i = int(idx)
            tri_poly = self.tri_polys[i]
            try:
                clipped = poly2d.intersection(tri_poly)
            except Exception:
                continue
            a, b, c = self.tri_verts[i]
            for sub in _extract_polygons(clipped, min_area=1e-4):
                for t0, t1, t2 in _triangulate_polygon(sub, min_area=1e-4):
                    p0 = (t0[0], t0[1], self._plane_z(a, b, c, t0[0], t0[1]) + z_bias)
                    p1 = (t1[0], t1[1], self._plane_z(a, b, c, t1[0], t1[1]) + z_bias)
                    p2 = (t2[0], t2[1], self._plane_z(a, b, c, t2[0], t2[1]) + z_bias)
                    target_layer.add_triangle(p0, p1, p2)
                    added = True
        return added


def _make_oriented_rect_poly(
    cx: float,
    cy: float,
    tx: float,
    ty: float,
    half_len: float,
    half_wid: float,
) -> Polygon:
    nx, ny = -ty, tx
    return Polygon(
        [
            (cx - tx * half_len - nx * half_wid, cy - ty * half_len - ny * half_wid),
            (cx + tx * half_len - nx * half_wid, cy + ty * half_len - ny * half_wid),
            (cx + tx * half_len + nx * half_wid, cy + ty * half_len + ny * half_wid),
            (cx - tx * half_len + nx * half_wid, cy - ty * half_len + ny * half_wid),
        ]
    )


def _poly_to_planar_spec(
    poly: Polygon, z_base: float, thickness: float = 0.0
) -> Optional[PlanarPolySpec]:
    outer = [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]
    if len(outer) < 3:
        return None
    holes: List[List[Tuple[float, float]]] = []
    for interior in poly.interiors:
        h = [(float(x), float(y)) for x, y in list(interior.coords)[:-1]]
        if len(h) >= 3:
            holes.append(h)
    return PlanarPolySpec(outer=outer, holes=holes, z_base=z_base, thickness=thickness)


def _rectify_to_exact_rect(poly: Polygon) -> Optional[Polygon]:
    """Convert a skewed/trapezoidal quadrilateral into its exact 90-degree minimum rotated rectangle."""
    try:
        mrr = poly.minimum_rotated_rectangle
        if not isinstance(mrr, Polygon) or mrr.is_empty or mrr.area < 0.05:
            return None
        return mrr
    except Exception:
        return None


def _rectify_crosswalk_stripes(
    poly: Polygon, carriageway_clip: Optional[object]
) -> List[Polygon]:
    """
    Turn a raw HD-Map B3 crosswalk polygon (either a single skewed stripe or a full
    crosswalk zone) into exact 90-degree architectural zebra stripe rectangles,
    discarding any stripe that would be diagonally sliced by the curb.
    """
    mrr = _rectify_to_exact_rect(poly)
    if mrr is None:
        return []
    coords = list(mrr.exterior.coords)
    if len(coords) < 5:
        return []
    p0, p1, p2 = coords[0], coords[1], coords[2]
    dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
    dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
    l1 = math.hypot(dx1, dy1)
    l2 = math.hypot(dx2, dy2)
    if l1 < 0.15 or l2 < 0.15:
        return []

    def _fits_in_road(rect: Polygon) -> bool:
        if carriageway_clip is None:
            return True
        try:
            inter = rect.intersection(carriageway_clip)
            return (inter.area / max(1e-6, rect.area)) >= 0.85
        except Exception:
            return True

    short_l, long_l = (l1, l2) if l1 <= l2 else (l2, l1)

    # Case A: Already a single zebra stripe (width 0.25~1.1m, length 1.4~6.5m)
    if 0.22 <= short_l <= 1.15 and 1.2 <= long_l <= 6.5:
        return [mrr] if _fits_in_road(mrr) else []

    # Case B: Full crosswalk bounding zone -> subdivide into exact 90-deg KS zebra stripes
    if short_l >= 1.8 and long_l >= 2.5:
        if l1 <= l2:
            # Edge 1 is crosswalk depth (along road), Edge 2 is across road
            tx, ty, depth_l = dx1 / l1, dy1 / l1, l1
            nx, ny, span_w = dx2 / l2, dy2 / l2, l2
        else:
            tx, ty, depth_l = dx2 / l2, dy2 / l2, l2
            nx, ny, span_w = dx1 / l1, dy1 / l1, l1
        cx, cy = float(mrr.centroid.x), float(mrr.centroid.y)
        stripe_half_len = min(2.2, max(1.3, depth_l * 0.48))
        stripe_pitch = 0.90
        stripe_half_w = 0.22
        usable_w = max(1.8, span_w - 0.5)
        count = max(2, int(usable_w / stripe_pitch))
        start_off = -((count - 1) * stripe_pitch) * 0.5
        out_stripes: List[Polygon] = []
        for i in range(count):
            off = start_off + i * stripe_pitch
            rect = _make_oriented_rect_poly(
                cx + nx * off, cy + ny * off, tx, ty, stripe_half_len, stripe_half_w
            )
            if _fits_in_road(rect):
                out_stripes.append(rect)
        return out_stripes

    return [mrr] if _fits_in_road(mrr) else []


def _add_zebra_crosswalk(
    layer: MeshLayer,
    projector: _RoadSurfaceProjector,
    cx: float,
    cy: float,
    tx: float,
    ty: float,
    road_width: float,
    clean_out: Optional[List[PlanarPolySpec]] = None,
    carriageway_clip: Optional[object] = None,
) -> bool:
    """
    Generate crisp 90-degree rectangular white zebra crossing stripes.
    Skips outer stripes that would be diagonally sliced by curved curbs instead of
    clipping them into trapezoids/triangles.
    """
    nx, ny = -ty, tx
    usable_w = max(2.2, road_width - 0.9)
    stripe_pitch = 0.90  # 0.45m white stripe + 0.45m gap
    stripe_half_w = 0.22
    stripe_half_len = 1.65  # 3.3m crossing length along road
    count = max(2, int(usable_w / stripe_pitch))
    start_off = -((count - 1) * stripe_pitch) * 0.5

    any_added = False
    for i in range(count):
        off = start_off + i * stripe_pitch
        sx = cx + nx * off
        sy = cy + ny * off
        rect_poly = _make_oriented_rect_poly(
            sx, sy, tx, ty, stripe_half_len, stripe_half_w
        )
        # Ensure the full 90-degree rectangle sits cleanly inside the carriageway (no trapezoid clipping!)
        if carriageway_clip is not None:
            try:
                inter = rect_poly.intersection(carriageway_clip)
                if (inter.area / max(1e-6, rect_poly.area)) < 0.88:
                    continue
            except Exception:
                pass
        if projector.project_and_split_polygon(rect_poly, layer, z_bias=0.018):
            any_added = True
            if clean_out is not None:
                spec = _poly_to_planar_spec(rect_poly, Z_ROAD + 0.018, 0.0)
                if spec:
                    clean_out.append(spec)
    return any_added


def _sidewalk_extra_width(road: RoadItem) -> float:
    if road.sidewalk_tag in ("no", "none"):
        return 0.0
    if road.highway_type in ("primary", "secondary", "trunk"):
        return 2.6
    if road.highway_type == "tertiary":
        return 2.0
    if road.highway_type in ("residential", "unclassified") and road.sidewalk_tag in (
        "both",
        "yes",
        "left",
        "right",
    ):
        return 1.6
    return 0.0


def build_site_mesh_model(
    terrain: TerrainGrid,
    osm: OsmSiteData,
    parcels: Optional[List[ParcelItem]] = None,
    terrain_exaggeration: float = 1.0,
    base_thickness: float = 12.0,
    contour_interval: float = 2.0,
    clip_to_bounds: bool = True,
    include_road_details: bool = True,
    terrain_mode: str = "natural",
    satellite_image: Optional[SatelliteImageData] = None,
    hdmap: Optional[HDMapData] = None,
    vworld_rivers: Optional[List[Polygon]] = None,
    vworld_sea: Optional[List[Polygon]] = None,
) -> SiteMeshModel:
    half_w = terrain.width_meters / 2.0
    half_d = terrain.depth_meters / 2.0
    clip_box = box(-half_w, -half_d, half_w, half_d)

    # 1. Parcels / Ground surface mesh (general parcels, mutually exclusive from roads/sidewalks/water/greenery)
    terrain_layer = MeshLayer(name="Parcels")
    rows, cols = terrain.rows, terrain.cols
    grid_pts: List[List[Vec3]] = []
    for r in range(rows):
        y = -half_d + (r / max(1, rows - 1)) * terrain.depth_meters
        row_pts: List[Vec3] = []
        for c in range(cols):
            x = -half_w + (c / max(1, cols - 1)) * terrain.width_meters
            z = (
                (float(terrain.elevations[r, c]) - terrain.min_elevation)
                * terrain_exaggeration
                if terrain.source != "flat"
                else 0.0
            )
            row_pts.append((x, y, z))
            terrain_layer.vertices.append((x, y, z))
        grid_pts.append(row_pts)

    for r in range(rows - 1):
        for c in range(cols - 1):
            a = r * cols + c
            b = a + 1
            d = (r + 1) * cols + c
            e = d + 1
            terrain_layer.faces.append((a, b, e))
            terrain_layer.faces.append((a, e, d))

    # 2. Solid architectural model base (plinth)
    base_layer = MeshLayer(name="ModelBase")
    if base_thickness > 0:
        bz = -float(base_thickness)
        for c in range(cols - 1):
            p0, p1 = grid_pts[0][c], grid_pts[0][c + 1]
            base_layer.add_quad(p0, (p0[0], p0[1], bz), (p1[0], p1[1], bz), p1)
        for c in range(cols - 1):
            p0, p1 = grid_pts[rows - 1][c], grid_pts[rows - 1][c + 1]
            base_layer.add_quad(p1, (p1[0], p1[1], bz), (p0[0], p0[1], bz), p0)
        for r in range(rows - 1):
            p0, p1 = grid_pts[r][0], grid_pts[r + 1][0]
            base_layer.add_quad(p1, (p1[0], p1[1], bz), (p0[0], p0[1], bz), p0)
        for r in range(rows - 1):
            p0, p1 = grid_pts[r][cols - 1], grid_pts[r + 1][cols - 1]
            base_layer.add_quad(p0, (p0[0], p0[1], bz), (p1[0], p1[1], bz), p1)
        base_layer.add_quad(
            (-half_w, -half_d, bz),
            (-half_w, half_d, bz),
            (half_w, half_d, bz),
            (half_w, -half_d, bz),
        )

    # 3. Topographic contours
    contour_segments = (
        _extract_contours(grid_pts, contour_interval)
        if terrain.source != "flat" and terrain_exaggeration > 0
        else []
    )

    # 4. Extruded buildings
    buildings_layer = MeshLayer(name="Buildings")
    building_specs: List[ExtrudedBuildingSpec] = []
    building_polys: List[Polygon] = []

    for b in osm.buildings:
        if len(b.outer) < 3:
            continue
        try:
            poly = Polygon(b.outer, b.holes)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if clip_to_bounds:
                poly = poly.intersection(clip_box)
        except Exception:
            continue

        for sub_idx, sub_poly in enumerate(_extract_polygons(poly)):
            building_polys.append(sub_poly)
            ring = [(float(x), float(y)) for x, y in list(sub_poly.exterior.coords)[:-1]]
            if len(ring) < 3:
                continue
            ring = _ensure_ccw(ring)
            # Sample terrain across vertices + centroid for accurate footprint seating
            cx_b = sum(p[0] for p in ring) / len(ring)
            cy_b = sum(p[1] for p in ring) / len(ring)
            ground_zs = [
                terrain.sample_z(x, y, terrain_exaggeration) for x, y in ring
            ]
            ground_zs.append(terrain.sample_z(cx_b, cy_b, terrain_exaggeration))
            min_gz = min(ground_zs)
            max_gz = max(ground_zs)
            local_relief = max_gz - min_gz

            if terrain_mode == "flat" or terrain_exaggeration == 0.0:
                # Exact seating on Z = 0.0 flat parcel plane (zero penetration, zero floating)
                z_bottom = b.min_height if b.min_height > 0 else 0.0
                z_top = b.height
            elif terrain_mode == "smart_flat":
                if b.min_height > 0:
                    z_bottom = max_gz + b.min_height
                elif local_relief < 0.25:
                    # Flat urban zone: seat flush on the exact parcel/terrain elevation
                    z_bottom = min_gz
                else:
                    # Steep slope zone (mountain/embankment): seat at lowest ground contact
                    # with minimal embedment so it never floats on convex slopes
                    z_bottom = min_gz - min(0.5, local_relief * 0.15)
                z_top = max_gz + b.height
            else:
                # Natural terrain mode
                if b.min_height > 0:
                    z_bottom = max_gz + b.min_height
                elif local_relief < 0.25:
                    z_bottom = min_gz
                else:
                    z_bottom = min_gz - 1.5
                z_top = max_gz + b.height

            if z_top - z_bottom < 1.0:
                z_top = z_bottom + 2.0

            building_specs.append(
                ExtrudedBuildingSpec(
                    id=f"{b.id}_{sub_idx}" if sub_idx > 0 else b.id,
                    name=b.name or f"Building ({b.raw_type})",
                    usage_category=b.usage_category,
                    usage_label=b.usage_label,
                    outer=ring,
                    z_bottom=z_bottom,
                    z_top=z_top,
                    height=b.height,
                    levels=b.levels,
                    area_sqm=float(sub_poly.area),
                )
            )

            n = len(ring)
            for i in range(n):
                x0, y0 = ring[i]
                x1, y1 = ring[(i + 1) % n]
                buildings_layer.add_quad(
                    (x0, y0, z_bottom),
                    (x1, y1, z_bottom),
                    (x1, y1, z_top),
                    (x0, y0, z_top),
                )

            for t0, t1, t2 in _triangulate_polygon(sub_poly):
                buildings_layer.add_triangle(
                    (t0[0], t0[1], z_top),
                    (t1[0], t1[1], z_top),
                    (t2[0], t2[1], z_top),
                )
                buildings_layer.add_triangle(
                    (t0[0], t0[1], z_bottom),
                    (t2[0], t2[1], z_bottom),
                    (t1[0], t1[1], z_bottom),
                )

    # 5. Roads, Sidewalks, 3D Curbs, Crosswalks & Road Markings
    roads_layer = MeshLayer(name="Roads")
    sidewalks_layer = MeshLayer(name="Sidewalks")
    curbs_layer = MeshLayer(name="Curbs")
    # Unify all white markings (crosswalks + lane lines + arrows) into RoadMarkings_White
    markings_layer = MeshLayer(name="RoadMarkings_White")
    crosswalks_layer = markings_layer
    centerlines_layer = MeshLayer(name="RoadMarkings_Yellow")
    crosswalk_count = 0
    hdmap_mark_count = 0
    satellite_recovered_count = 0
    satellite_source = ""

    vehicular_roads = [r for r in osm.roads if not r.is_footway and len(r.points) >= 2]
    footway_roads = [
        r for r in osm.roads if r.is_footway and not r.is_crossing_way and len(r.points) >= 2
    ]

    carriageway_buffers: List[Polygon] = []
    outer_sidewalk_buffers: List[Polygon] = []
    vehicular_lines: List[Tuple[RoadItem, LineString, Polygon]] = []

    # Merge connected OSM ways that share road attributes into continuous lines
    # so straight road joins are never mistaken for intersections!
    road_groups: Dict[Tuple[str, float, Optional[int], bool], Tuple[RoadItem, List[LineString]]] = {}
    for road in vehicular_roads:
        try:
            line = LineString(road.points)
            if clip_to_bounds:
                line = line.intersection(clip_box.buffer(20.0))
            if line.is_empty:
                continue
            buf = line.buffer(road.width * 0.5, cap_style=2, join_style=2, resolution=3)
            if not buf.is_empty:
                carriageway_buffers.append(buf)
            if include_road_details:
                sw_extra = _sidewalk_extra_width(road)
                if sw_extra > 0:
                    obuf = line.buffer(
                        road.width * 0.5 + sw_extra, cap_style=2, join_style=2, resolution=3
                    )
                    if not obuf.is_empty:
                        outer_sidewalk_buffers.append(obuf)
            gkey = (road.highway_type, round(road.width, 1), road.lanes, road.oneway)
            if gkey not in road_groups:
                road_groups[gkey] = (road, [])
            road_groups[gkey][1].extend(_extract_lines(line))
        except Exception:
            continue

    for sample_road, lines_list in road_groups.values():
        try:
            merged = linemerge(lines_list) if len(lines_list) > 1 else lines_list[0]
            for seg_line in _extract_lines(merged):
                buf = seg_line.buffer(sample_road.width * 0.5, cap_style=2, join_style=2, resolution=3)
                if not buf.is_empty:
                    vehicular_lines.append((sample_road, seg_line, buf))
        except Exception:
            for seg_line in lines_list:
                buf = seg_line.buffer(sample_road.width * 0.5, cap_style=2, join_style=2, resolution=3)
                if not buf.is_empty:
                    vehicular_lines.append((sample_road, seg_line, buf))

    for fw in footway_roads:
        try:
            line = LineString(fw.points)
            if clip_to_bounds:
                line = line.intersection(clip_box.buffer(15.0))
            if line.is_empty:
                continue
            buf = line.buffer(fw.width * 0.5, cap_style=2, join_style=2, resolution=2)
            if not buf.is_empty:
                if include_road_details:
                    outer_sidewalk_buffers.append(buf)
                else:
                    carriageway_buffers.append(buf)
        except Exception:
            continue

    is_flat_terrain = (
        terrain_mode == "flat"
        or terrain_exaggeration == 0.0
        or terrain.source == "flat"
        or (terrain.max_elevation - terrain.min_elevation) * terrain_exaggeration < 0.05
    )

    clean_terrain_polys: List[PlanarPolySpec] = []
    clean_parcel_polys: List[PlanarPolySpec] = []
    clean_road_polys: List[PlanarPolySpec] = []
    clean_sidewalk_polys: List[PlanarPolySpec] = []
    clean_water_polys: List[PlanarPolySpec] = []
    clean_sea_polys: List[PlanarPolySpec] = []
    clean_greenery_polys: List[PlanarPolySpec] = []
    clean_marking_polys: List[PlanarPolySpec] = []
    clean_crosswalk_polys = clean_marking_polys
    clean_centerline_polys: List[PlanarPolySpec] = []
    clean_rail_bridge_polys: List[PlanarPolySpec] = []

    # Since Terrain, Roads, Sidewalks, Water, and Greenery are mutually exclusive partitions,
    # all ground surfaces sit cleanly at Z = terrain(x, y) with zero overlap!
    z_road_off = 0.0
    z_sidewalk_off = 0.0
    z_curb_off = 0.02

    # Pre-parse survey-accurate VWorld cadastral road parcels (지목 '도') so OSM carriageways
    # respect the REAL surveyed road/fillet boundaries (가각전제) instead of overwriting parcel corners!
    cadastral_road_polys: List[Polygon] = []
    cadastral_nonroad_polys: List[Polygon] = []
    if parcels:
        for p_item in parcels:
            if len(p_item.outer) < 3:
                continue
            try:
                pp = Polygon(p_item.outer, getattr(p_item, "holes", []))
                if not pp.is_valid:
                    pp = pp.buffer(0)
                if clip_to_bounds:
                    pp = pp.intersection(clip_box)
                if pp.is_empty or pp.area < 0.5:
                    continue
                if getattr(p_item, "jimok", "") == "도":
                    cadastral_road_polys.extend(_extract_polygons(pp))
                else:
                    cadastral_nonroad_polys.extend(_extract_polygons(pp))
            except Exception:
                continue
    cadastral_road_union = (
        unary_union(cadastral_road_polys) if cadastral_road_polys else None
    )

    # Also parse NGII HD-Map surveyed sidewalk polygons (A4_SUBSIDIARYSECTION) with real corner fillets
    hd_sidewalk_polys: List[Polygon] = []
    if hdmap and hdmap.sidewalks:
        for hsw in hdmap.sidewalks:
            if len(hsw.outer) < 3:
                continue
            try:
                hp = Polygon(hsw.outer, hsw.holes)
                if not hp.is_valid:
                    hp = hp.buffer(0)
                if clip_to_bounds:
                    hp = hp.intersection(clip_box)
                hd_sidewalk_polys.extend(_extract_polygons(hp))
            except Exception:
                continue
    hd_sidewalk_union = unary_union(hd_sidewalk_polys) if hd_sidewalk_polys else None

    carriageway_union = None
    sw_union = None
    if carriageway_buffers:
        try:
            carriageway_union = unary_union(carriageway_buffers)
            if clip_to_bounds:
                carriageway_union = carriageway_union.intersection(clip_box)
            # Constrain OSM carriageway strictly inside surveyed cadastral road parcels ('도')
            if cadastral_road_union is not None and not cadastral_road_union.is_empty:
                clipped_to_cadastral = carriageway_union.intersection(cadastral_road_union)
                if not clipped_to_cadastral.is_empty and clipped_to_cadastral.area > 0.25 * carriageway_union.area:
                    carriageway_union = clipped_to_cadastral
            # Subtract NGII HD-Map surveyed sidewalks (A4) so real sidewalk corner fillets carve the road cleanly!
            if hd_sidewalk_union is not None and not hd_sidewalk_union.is_empty:
                carriageway_union = carriageway_union.difference(hd_sidewalk_union)
            carriageway_union = carriageway_union.simplify(0.05, preserve_topology=True)
            for rpoly in _extract_polygons(carriageway_union):
                if is_flat_terrain:
                    spec = _poly_to_planar_spec(rpoly, z_road_off, 0.0)
                    if spec:
                        clean_road_polys.append(spec)
                for cell_poly in _subdivide_polygon_for_terrain(rpoly, cell_size=6.0):
                    for t0, t1, t2 in _triangulate_polygon(cell_poly):
                        roads_layer.add_triangle(
                            (t0[0], t0[1], terrain.sample_z(t0[0], t0[1], terrain_exaggeration) + z_road_off),
                            (t1[0], t1[1], terrain.sample_z(t1[0], t1[1], terrain_exaggeration) + z_road_off),
                            (t2[0], t2[1], terrain.sample_z(t2[0], t2[1], terrain_exaggeration) + z_road_off),
                        )
        except Exception:
            carriageway_union = None

    if include_road_details:
        road_projector = _RoadSurfaceProjector(roads_layer)

        # 5b. Partition ground into mutually exclusive layers:
        #   1) Roads (carriageway_union)
        #   2) Water (water_union, minus roads)
        #   3) Greenery (greenery_union, minus roads & water)
        #   4) Building Parcels (cadastral parcels containing buildings, or building-lot footprints)
        #   5) Sidewalks = all remaining parcels/ground that have NO buildings, roads, water, or greenery!
        bldg_union = unary_union(building_polys) if building_polys else None

        # Collect all water (OSM rivers + VWorld rivers + OSM/VWorld sea + 천/구/유 parcels)
        # and greenery (OSM parks/forests + 임/공 parcels) so Parcels & Sidewalks NEVER overlap them!
        water_polys_all: List[Polygon] = []
        for w_item in list(osm.water) + list(osm.sea):
            if len(w_item.outer) >= 3:
                try:
                    wp = Polygon(w_item.outer, w_item.holes)
                    if not wp.is_valid:
                        wp = wp.buffer(0)
                    if clip_to_bounds:
                        wp = wp.intersection(clip_box)
                    if carriageway_union is not None and not carriageway_union.is_empty:
                        wp = wp.difference(carriageway_union)
                    water_polys_all.extend(_extract_polygons(wp))
                except Exception:
                    pass
        for vp in (vworld_rivers or []) + (vworld_sea or []):
            if vp is not None and not vp.is_empty:
                try:
                    wp = vp.intersection(clip_box) if clip_to_bounds else vp
                    if carriageway_union is not None and not carriageway_union.is_empty:
                        wp = wp.difference(carriageway_union)
                    water_polys_all.extend(_extract_polygons(wp))
                except Exception:
                    pass
        if parcels:
            for p_item in parcels:
                if getattr(p_item, "jimok", "") in ("천", "구", "유") and len(p_item.outer) >= 3:
                    try:
                        wp = Polygon(p_item.outer, getattr(p_item, "holes", []))
                        if not wp.is_valid:
                            wp = wp.buffer(0)
                        if clip_to_bounds:
                            wp = wp.intersection(clip_box)
                        if carriageway_union is not None and not carriageway_union.is_empty:
                            wp = wp.difference(carriageway_union)
                        water_polys_all.extend(_extract_polygons(wp))
                    except Exception:
                        pass
        water_union = unary_union(water_polys_all) if water_polys_all else None

        greenery_polys_all: List[Polygon] = []
        for g_item in osm.greenery:
            if len(g_item.outer) >= 3:
                try:
                    gp = Polygon(g_item.outer, g_item.holes)
                    if not gp.is_valid:
                        gp = gp.buffer(0)
                    if clip_to_bounds:
                        gp = gp.intersection(clip_box)
                    if carriageway_union is not None and not carriageway_union.is_empty:
                        gp = gp.difference(carriageway_union)
                    if water_union is not None and not water_union.is_empty:
                        gp = gp.difference(water_union)
                    greenery_polys_all.extend(_extract_polygons(gp))
                except Exception:
                    pass
        if parcels:
            for p_item in parcels:
                if getattr(p_item, "jimok", "") in ("임", "공") and len(p_item.outer) >= 3:
                    try:
                        gp = Polygon(p_item.outer, getattr(p_item, "holes", []))
                        if not gp.is_valid:
                            gp = gp.buffer(0)
                        if clip_to_bounds:
                            gp = gp.intersection(clip_box)
                        if carriageway_union is not None and not carriageway_union.is_empty:
                            gp = gp.difference(carriageway_union)
                        if water_union is not None and not water_union.is_empty:
                            gp = gp.difference(water_union)
                        greenery_polys_all.extend(_extract_polygons(gp))
                    except Exception:
                        pass
        greenery_union = unary_union(greenery_polys_all) if greenery_polys_all else None

        # Non-sidewalk occupied features (roads + rivers/sea + greenery)
        occupied_parts = [
            g
            for g in (carriageway_union, water_union, greenery_union)
            if g is not None and not g.is_empty
        ]
        occupied_union = unary_union(occupied_parts) if occupied_parts else None

        # Classify real Sidewalks vs General Parcels (일반 필지) cleanly with ZERO overlap!
        # - Sidewalks = road parcel ('도') remainder outside carriageway + outer_sidewalk_buffers + HD-Map A4
        # - General Parcels = ALL other land parcels (대, 전, 답, 잡, etc.) + remaining ground!
        general_parcel_polys: List[Polygon] = []
        sidewalk_parts: List[Polygon] = []

        if outer_sidewalk_buffers:
            sidewalk_parts.extend(outer_sidewalk_buffers)
        if hdmap and hdmap.sidewalks:
            for sw_h in hdmap.sidewalks:
                if len(sw_h.outer) >= 3:
                    try:
                        hp = Polygon(sw_h.outer, sw_h.holes)
                        if not hp.is_valid:
                            hp = hp.buffer(0)
                        if not hp.is_empty:
                            sidewalk_parts.append(hp)
                    except Exception:
                        pass

        if parcels:
            for p_item in parcels:
                if len(p_item.outer) < 3:
                    continue
                jimok = getattr(p_item, "jimok", "")
                if jimok in ("임", "공", "천", "구", "유"):
                    continue
                try:
                    orig_poly = Polygon(p_item.outer, getattr(p_item, "holes", []))
                    if not orig_poly.is_valid:
                        orig_poly = orig_poly.buffer(0)
                    if clip_to_bounds:
                        orig_poly = orig_poly.intersection(clip_box)
                    if orig_poly.is_empty or orig_poly.area < 0.5:
                        continue

                    is_road_parcel = jimok == "도"
                    ppoly = orig_poly
                    if occupied_union is not None and not occupied_union.is_empty:
                        ppoly = ppoly.difference(occupied_union)
                    if is_road_parcel and bldg_union is not None and not bldg_union.is_empty:
                        ppoly = ppoly.difference(bldg_union)
                except Exception:
                    continue

                for sub_p in _extract_polygons(ppoly):
                    if sub_p.area < 0.5:
                        continue
                    if is_road_parcel:
                        sidewalk_parts.append(sub_p)
                    else:
                        general_parcel_polys.append(sub_p)

        # Build clean Sidewalks union (strictly outside roads, water, greenery, and buildings!)
        sw_union = None
        if sidewalk_parts:
            try:
                su = unary_union(sidewalk_parts)
                if not su.is_valid:
                    su = su.buffer(0)
                if clip_to_bounds:
                    su = su.intersection(clip_box)
                if occupied_union is not None and not occupied_union.is_empty:
                    su = su.difference(occupied_union)
                if bldg_union is not None and not bldg_union.is_empty:
                    su = su.difference(bldg_union)
                if not su.is_empty:
                    sw_union = su.simplify(0.03, preserve_topology=True)
            except Exception:
                sw_union = None

        if sw_union is not None and not sw_union.is_empty:
            for spoly in _extract_polygons(sw_union):
                if spoly.area < 1.0:
                    continue
                if is_flat_terrain:
                    spec = _poly_to_planar_spec(spoly, z_sidewalk_off, 0.0)
                    if spec:
                        clean_sidewalk_polys.append(spec)
                for cell_poly in _subdivide_polygon_for_terrain(spoly, cell_size=6.0):
                    for t0, t1, t2 in _triangulate_polygon(cell_poly):
                        sidewalks_layer.add_triangle(
                            (t0[0], t0[1], terrain.sample_z(t0[0], t0[1], terrain_exaggeration) + z_sidewalk_off),
                            (t1[0], t1[1], terrain.sample_z(t1[0], t1[1], terrain_exaggeration) + z_sidewalk_off),
                            (t2[0], t2[1], terrain.sample_z(t2[0], t2[1], terrain_exaggeration) + z_sidewalk_off),
                        )

        # Compute General Parcels (일반 필지) = strictly mutually exclusive from Roads, Sidewalks, Rivers, Sea, Greenery!
        all_non_parcel = [
            g
            for g in (occupied_union, sw_union)
            if g is not None and not g.is_empty
        ]
        non_parcel_union = unary_union(all_non_parcel) if all_non_parcel else None

        final_parcel_polys: List[Polygon] = []
        if general_parcel_polys:
            for gp in general_parcel_polys:
                try:
                    cut = gp.difference(sw_union) if (sw_union is not None and not sw_union.is_empty) else gp
                    for sub in _extract_polygons(cut):
                        if sub.area >= 1.0:
                            final_parcel_polys.append(sub)
                except Exception:
                    continue
            # Fill any remaining unparcelled land gaps cleanly (never overlapping occupied/sidewalks)
            try:
                covered = unary_union(final_parcel_polys) if final_parcel_polys else None
                rem_land = clip_box
                if non_parcel_union is not None and not non_parcel_union.is_empty:
                    rem_land = rem_land.difference(non_parcel_union)
                if covered is not None and not covered.is_empty:
                    rem_land = rem_land.difference(covered)
                for sub in _extract_polygons(rem_land):
                    if sub.area >= 2.0:
                        final_parcel_polys.append(sub)
            except Exception:
                pass
        else:
            try:
                rem_land = clip_box
                if non_parcel_union is not None and not non_parcel_union.is_empty:
                    rem_land = rem_land.difference(non_parcel_union)
                for sub in _extract_polygons(rem_land):
                    if sub.area >= 1.0:
                        final_parcel_polys.append(sub)
            except Exception:
                pass

        if is_flat_terrain:
            for bpoly in final_parcel_polys:
                spec = _poly_to_planar_spec(bpoly, 0.0, 0.0)
                if spec:
                    clean_parcel_polys.append(spec)

        # ALWAYS rebuild terrain_layer (Parcels) strictly from final_parcel_polys so ZERO Z-fighting!
        terrain_layer = MeshLayer(name="Parcels")
        for lpoly in final_parcel_polys:
            if lpoly.area < 1.0:
                continue
            if is_flat_terrain:
                for t0, t1, t2 in _triangulate_polygon(lpoly):
                    terrain_layer.add_triangle(
                        (t0[0], t0[1], 0.0),
                        (t1[0], t1[1], 0.0),
                        (t2[0], t2[1], 0.0),
                    )
            else:
                for cell_poly in _subdivide_polygon_for_terrain(lpoly, cell_size=6.0):
                    for t0, t1, t2 in _triangulate_polygon(cell_poly):
                        terrain_layer.add_triangle(
                            (t0[0], t0[1], terrain.sample_z(t0[0], t0[1], terrain_exaggeration)),
                            (t1[0], t1[1], terrain.sample_z(t1[0], t1[1], terrain_exaggeration)),
                            (t2[0], t2[1], terrain.sample_z(t2[0], t2[1], terrain_exaggeration)),
                        )

        # 5c. 3D Curbs (15cm vertical curb wall + 18cm top cap along carriageway edges)
        if carriageway_union is not None and not carriageway_union.is_empty:
            edge_eps = 0.6
            for rpoly in _extract_polygons(carriageway_union):
                rings = [rpoly.exterior] + list(rpoly.interiors)
                for ring in rings:
                    coords = list(ring.coords)
                    for i in range(len(coords) - 1):
                        x0, y0 = float(coords[i][0]), float(coords[i][1])
                        x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
                        # Skip segments sitting on the outer clipping border
                        if clip_to_bounds:
                            on_x = (abs(abs(x0) - half_w) < edge_eps and abs(abs(x1) - half_w) < edge_eps)
                            on_y = (abs(abs(y0) - half_d) < edge_eps and abs(abs(y1) - half_d) < edge_eps)
                            if on_x or on_y:
                                continue
                        seg_len = math.hypot(x1 - x0, y1 - y0)
                        if seg_len < 0.3:
                            continue
                        z0_bot = terrain.sample_z(x0, y0, terrain_exaggeration) + Z_ROAD
                        z1_bot = terrain.sample_z(x1, y1, terrain_exaggeration) + Z_ROAD
                        z0_top = terrain.sample_z(x0, y0, terrain_exaggeration) + Z_CURB_TOP
                        z1_top = terrain.sample_z(x1, y1, terrain_exaggeration) + Z_CURB_TOP
                        # Vertical curb riser (15cm step)
                        curbs_layer.add_quad(
                            (x0, y0, z0_bot),
                            (x1, y1, z1_bot),
                            (x1, y1, z1_top),
                            (x0, y0, z0_top),
                        )
                        # Curb top stone strip (0.18m wide)
                        nx = -(y1 - y0) / seg_len * 0.18
                        ny = (x1 - x0) / seg_len * 0.18
                        curbs_layer.add_quad(
                            (x0, y0, z0_top),
                            (x1, y1, z1_top),
                            (x1 + nx, y1 + ny, z1_top),
                            (x0 + nx, y0 + ny, z0_top),
                        )

        # 5d. Detect TRUE road intersections (ignore collinear end-to-end joins & tiny service roads)
        def _line_tangent_near(line: LineString, px: float, py: float) -> Tuple[float, float]:
            d = line.project(Point(px, py))
            p0 = line.interpolate(max(0.0, d - 1.5))
            p1 = line.interpolate(min(line.length, d + 1.5))
            dx, dy = p1.x - p0.x, p1.y - p0.y
            ln = math.hypot(dx, dy)
            return (dx / ln, dy / ln) if ln > 1e-6 else (1.0, 0.0)

        intersection_pts: List[Tuple[float, float]] = []
        intersection_polys: List[Polygon] = []
        n_lines = len(vehicular_lines)
        for i in range(n_lines):
            r_i, l_i, b_i = vehicular_lines[i]
            for j in range(i + 1, n_lines):
                r_j, l_j, b_j = vehicular_lines[j]
                if not l_i.intersects(l_j):
                    continue
                inter = l_i.intersection(l_j)
                pts_found: List[Point] = []
                if isinstance(inter, Point):
                    pts_found = [inter]
                elif hasattr(inter, "geoms"):
                    pts_found = [g for g in inter.geoms if isinstance(g, Point)]

                for pt_obj in pts_found:
                    px, py = float(pt_obj.x), float(pt_obj.y)
                    # Skip collinear end-to-end road continuations (not an intersection!)
                    ti = _line_tangent_near(l_i, px, py)
                    tj = _line_tangent_near(l_j, px, py)
                    cos_ang = abs(ti[0] * tj[0] + ti[1] * tj[1])
                    if cos_ang > 0.85:
                        continue

                    if not clip_to_bounds or (abs(px) < half_w - 4 and abs(py) < half_d - 4):
                        intersection_pts.append((px, py))

                    # Only carve intersection box when both roads are substantial (>= 5.5m)
                    if r_i.width >= 5.5 and r_j.width >= 5.5:
                        try:
                            ov = b_i.intersection(b_j)
                            if not ov.is_empty:
                                intersection_polys.extend(_extract_polygons(ov))
                        except Exception:
                            pass

        unique_intersections: List[Tuple[float, float]] = []
        for pt in intersection_pts:
            if all(math.hypot(pt[0] - u[0], pt[1] - u[1]) > 8.0 for u in unique_intersections):
                unique_intersections.append(pt)

        # 5e. Crosswalks + Stop Lines (Prioritize NGII HD-Map B3 surveyed polygons first!)
        placed_crosswalks: List[Tuple[float, float]] = []
        crosswalk_exclusion_polys: List[Polygon] = []
        hd_line_geoms: List[LineString] = []
        clean_y_hd = clean_centerline_polys if is_flat_terrain else None
        clean_w_hd = clean_marking_polys if is_flat_terrain else None
        clean_cw_hd = clean_crosswalk_polys if is_flat_terrain else None

        # Priority 1: NGII HD-Map B3 surveyed crosswalks & directional arrows (deduplicated!)
        emitted_cw_polys: List[Polygon] = []
        if hdmap and hdmap.surface_marks:
            for sm in hdmap.surface_marks:
                if len(sm.outer) < 3:
                    continue
                try:
                    sp = Polygon(sm.outer, sm.holes)
                    if not sp.is_valid:
                        sp = sp.buffer(0)
                    if clip_to_bounds:
                        sp = sp.intersection(clip_box)
                except Exception:
                    continue
                for sub_sp in _extract_polygons(sp, min_area=0.15):
                    if sm.is_crosswalk:
                        rect_stripes = _rectify_crosswalk_stripes(sub_sp, carriageway_union)
                        added_cw = False
                        for r_stripe in rect_stripes:
                            # Skip if this stripe overlaps an already-emitted crosswalk stripe
                            if any(
                                r_stripe.intersects(ep)
                                and (r_stripe.intersection(ep).area / max(1e-6, r_stripe.area)) > 0.12
                                for ep in emitted_cw_polys
                            ):
                                continue
                            if _emit_marking_poly(
                                r_stripe,
                                road_projector,
                                crosswalks_layer,
                                clean_cw_hd,
                                None,
                                z_bias=0.018,
                            ):
                                emitted_cw_polys.append(r_stripe)
                                added_cw = True
                                hdmap_mark_count += 1
                        if added_cw:
                            c = sub_sp.centroid
                            placed_crosswalks.append((float(c.x), float(c.y)))
                            crosswalk_exclusion_polys.append(sub_sp.buffer(0.8))
                            crosswalk_count += 1
                    else:
                        # Only keep clean directional turn arrows; skip noisy road text/hatching blobs
                        if sm.kind in ("5371", "5372", "5373", "5374", "5379", "5381", "5382", "5383") and sub_sp.area <= 8.0:
                            if _emit_marking_poly(
                                sub_sp,
                                road_projector,
                                markings_layer,
                                clean_w_hd,
                                carriageway_union,
                                z_bias=0.016,
                            ):
                                hdmap_mark_count += 1

        hd_cw_guard_zone = (
            unary_union([p.buffer(8.0) for p in crosswalk_exclusion_polys])
            if crosswalk_exclusion_polys
            else None
        )

        # Priority 1b: NGII HD-Map B2 surveyed centerlines, lanes, stop lines, curb lines
        if hdmap and hdmap.line_marks:
            for lm in hdmap.line_marks:
                if len(lm.points) < 2:
                    continue
                try:
                    line = LineString(lm.points)
                    if clip_to_bounds:
                        line = line.intersection(clip_box)
                except Exception:
                    continue
                for seg in _extract_lines(line):
                    hd_line_geoms.append(seg)
                    is_stop = lm.kind == "530"
                    half_w_line = 0.225 if is_stop else 0.075
                    target_lyr = (
                        centerlines_layer if lm.color_code == "yellow" else markings_layer
                    )
                    clean_tgt = clean_y_hd if lm.color_code == "yellow" else clean_w_hd
                    offsets = (-0.13, 0.13) if lm.is_double else (0.0,)
                    for off in offsets:
                        _add_curved_stripe(
                            seg,
                            off,
                            half_w_line,
                            None,
                            road_projector,
                            target_lyr,
                            clean_tgt,
                            carriageway_union,
                            dashed=lm.is_dashed and not is_stop,
                            dash_len=3.0,
                            gap_len=5.0,
                            z_bias=0.017 if lm.color_code == "yellow" else 0.016,
                        )
                    hdmap_mark_count += 1

        hd_coverage_zone = (
            unary_union([g.buffer(6.0) for g in hd_line_geoms])
            if hd_line_geoms
            else None
        )

        def find_nearest_road_info(
            px: float, py: float
        ) -> Optional[Tuple[float, float, float, bool]]:
            best_dist = 8.0
            best_info: Optional[Tuple[float, float, float, bool]] = None
            for road, seg_line, _ in vehicular_lines:
                pts = list(seg_line.coords)
                for k in range(len(pts) - 1):
                    ax, ay = pts[k]
                    bx, by = pts[k + 1]
                    dx, dy = bx - ax, by - ay
                    slen = math.hypot(dx, dy)
                    if slen < 0.5:
                        continue
                    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (slen * slen)))
                    proj_x = ax + t * dx
                    proj_y = ay + t * dy
                    d = math.hypot(px - proj_x, py - proj_y)
                    if d < best_dist:
                        best_dist = d
                        best_info = (dx / slen, dy / slen, road.width, road.oneway)
            return best_info

        def place_crosswalk_and_stop_line(
            cx: float, cy: float, tx: float, ty: float, rw: float, oneway: bool
        ) -> bool:
            # Never place a duplicate OSM/auto crosswalk on top of an HD-Map surveyed crosswalk
            if hd_cw_guard_zone is not None and hd_cw_guard_zone.contains(Point(cx, cy)):
                return False
            cand_box = _make_oriented_rect_poly(cx, cy, tx, ty, 2.2, rw * 0.55)
            if any(cand_box.intersects(ep) for ep in crosswalk_exclusion_polys):
                return False
            if not _add_zebra_crosswalk(
                crosswalks_layer,
                road_projector,
                cx,
                cy,
                tx,
                ty,
                rw,
                clean_out=clean_crosswalk_polys if is_flat_terrain else None,
                carriageway_clip=carriageway_union,
            ):
                return False
            # Add stop line(s) ahead of crosswalk
            _add_stop_lines_for_crosswalk(
                cx,
                cy,
                tx,
                ty,
                rw,
                oneway,
                road_projector,
                markings_layer,
                clean_marking_polys if is_flat_terrain else None,
                carriageway_union,
            )
            # Clear lane lines only inside the crosswalk stripes themselves (not 9m wide!)
            crosswalk_exclusion_polys.append(
                _make_oriented_rect_poly(cx, cy, tx, ty, 2.0, rw * 0.55)
            )
            return True

        # First: actual OSM highway=crossing nodes
        for cross in osm.crossings:
            cx, cy = cross.point
            if clip_to_bounds and (abs(cx) > half_w - 2 or abs(cy) > half_d - 2):
                continue
            if any(math.hypot(cx - p[0], cy - p[1]) < 6.0 for p in placed_crosswalks):
                continue
            info = find_nearest_road_info(cx, cy)
            if info:
                tx, ty, rw, ow = info
                if place_crosswalk_and_stop_line(cx, cy, tx, ty, rw, ow):
                    placed_crosswalks.append((cx, cy))
                    crosswalk_count += 1

        # Second: auto-place crosswalks at major vehicular intersection approaches
        for ix, iy in unique_intersections[:24]:
            for road, seg_line, _ in vehicular_lines:
                if road.width < 7.0:
                    continue
                pts = list(seg_line.coords)
                for k in range(len(pts) - 1):
                    ax, ay = pts[k]
                    bx, by = pts[k + 1]
                    dx, dy = bx - ax, by - ay
                    slen = math.hypot(dx, dy)
                    if slen < 10.0:
                        continue
                    t = ((ix - ax) * dx + (iy - ay) * dy) / (slen * slen)
                    if t < -0.1 or t > 1.1:
                        continue
                    proj_x, proj_y = ax + max(0.0, min(1.0, t)) * dx, ay + max(0.0, min(1.0, t)) * dy
                    if math.hypot(ix - proj_x, iy - proj_y) > 3.5:
                        continue
                    tx, ty = dx / slen, dy / slen
                    offset = road.width * 0.5 + 3.2
                    for sign in (-1.0, 1.0):
                        cx = ix + sign * tx * offset
                        cy = iy + sign * ty * offset
                        if clip_to_bounds and (abs(cx) > half_w - 3 or abs(cy) > half_d - 3):
                            continue
                        if any(math.hypot(cx - p[0], cy - p[1]) < 9.5 for p in placed_crosswalks):
                            continue
                        tc = ((cx - ax) * dx + (cy - ay) * dy) / (slen * slen)
                        if 0.05 <= tc <= 0.95:
                            if place_crosswalk_and_stop_line(
                                cx, cy, tx, ty, road.width, road.oneway
                            ):
                                placed_crosswalks.append((cx, cy))
                                crosswalk_count += 1

        # 5f. OSM Fallback Curved Road Markings (ONLY where NGII HD-Map B2 does not already cover!)
        exclusion_parts = intersection_polys + crosswalk_exclusion_polys
        if hd_coverage_zone is not None and not hd_coverage_zone.is_empty:
            exclusion_parts.append(hd_coverage_zone)
        marking_exclusion = unary_union(exclusion_parts) if exclusion_parts else None

        for road, seg_line, _ in vehicular_lines:
            if road.width < 5.0 or seg_line.length < 2.5:
                continue

            # Determine exact lane count
            num_lanes = road.lanes
            if not num_lanes or num_lanes < 1:
                num_lanes = max(1, int(round(road.width / 3.3)))
                if not road.oneway and num_lanes % 2 == 1 and num_lanes >= 2:
                    num_lanes = max(2, num_lanes - 1)

            lane_w = road.width / float(num_lanes)
            clean_y = clean_centerline_polys if is_flat_terrain else None
            clean_w = clean_marking_polys if is_flat_terrain else None

            # 1) Yellow Centerline (two-way roads with >= 2 lanes only; NEVER on one-way roads)
            if not road.oneway and num_lanes >= 2:
                if num_lanes >= 4 or road.width >= 10.5:
                    # Korean double yellow solid centerline (0.15m wide each, 0.14m gap)
                    for c_off in (-0.14, 0.14):
                        _add_curved_stripe(
                            seg_line,
                            c_off,
                            0.075,
                            marking_exclusion,
                            road_projector,
                            centerlines_layer,
                            clean_y,
                            carriageway_union,
                            dashed=False,
                            z_bias=0.016,
                        )
                else:
                    # Single yellow solid centerline (0.15m wide)
                    _add_curved_stripe(
                        seg_line,
                        0.0,
                        0.075,
                        marking_exclusion,
                        road_projector,
                        centerlines_layer,
                        clean_y,
                        carriageway_union,
                        dashed=False,
                        z_bias=0.016,
                    )

            # 2) White Dashed Lane Dividers (3.0m dash + 5.0m gap, 0.12m wide)
            if num_lanes >= 2:
                for k in range(1, num_lanes):
                    offset_k = -road.width * 0.5 + k * lane_w
                    # Skip centerline position on two-way roads (already yellow)
                    if not road.oneway and abs(offset_k) < 0.45:
                        continue
                    _add_curved_stripe(
                        seg_line,
                        offset_k,
                        0.06,
                        marking_exclusion,
                        road_projector,
                        markings_layer,
                        clean_w,
                        carriageway_union,
                        dashed=True,
                        dash_len=3.0,
                        gap_len=5.0,
                        z_bias=0.015,
                    )

            # 3) White Solid Edge Lines (roads >= 7.0m wide, 0.30m inset from curb)
            if road.width >= 7.0:
                edge_off = road.width * 0.5 - 0.30
                for e_off in (-edge_off, edge_off):
                    _add_curved_stripe(
                        seg_line,
                        e_off,
                        0.07,
                        marking_exclusion,
                        road_projector,
                        markings_layer,
                        clean_w,
                        carriageway_union,
                        dashed=False,
                        z_bias=0.014,
                    )

        # 5g. Satellite Imagery Comparison -> ONLY when vector markings (HD-Map / OSM) are absent
        # (avoids false-positive white car/bus/roof rectangles on top of clean vector markings!)
        if (
            satellite_image is not None
            and carriageway_union is not None
            and not carriageway_union.is_empty
            and hdmap_mark_count == 0
            and len(markings_layer.faces) == 0
        ):
            # Collect 2D footprints of already-generated OSM markings so we only add MISSING ones
            existing_2d: List[Polygon] = []
            for m_layer in (crosswalks_layer, centerlines_layer, markings_layer):
                mv = m_layer.vertices
                for i0, i1, i2 in m_layer.faces:
                    a, b, c = mv[i0], mv[i1], mv[i2]
                    try:
                        tp = Polygon([(a[0], a[1]), (b[0], b[1]), (c[0], c[1])])
                        if tp.is_valid and tp.area > 0.01:
                            existing_2d.append(tp)
                    except Exception:
                        pass
            existing_union = unary_union(existing_2d) if existing_2d else None

            recovered = extract_missing_markings_from_satellite(
                satellite_image,
                carriageway_union,
                existing_markings_geom=existing_union,
            )
            satellite_source = recovered.source
            clean_w_sat = clean_marking_polys if is_flat_terrain else None
            clean_y_sat = clean_centerline_polys if is_flat_terrain else None

            for wpoly in recovered.white_polys:
                mrr_w = _rectify_to_exact_rect(wpoly)
                if mrr_w is None or (wpoly.area / max(1e-6, mrr_w.area)) < 0.62:
                    continue
                if (mrr_w.intersection(carriageway_union).area / max(1e-6, mrr_w.area)) < 0.85:
                    continue
                if _emit_marking_poly(
                    mrr_w,
                    road_projector,
                    markings_layer,
                    clean_w_sat,
                    None,
                    z_bias=0.016,
                ):
                    satellite_recovered_count += 1

            for ypoly in recovered.yellow_polys:
                mrr_y = _rectify_to_exact_rect(ypoly)
                if mrr_y is None or (ypoly.area / max(1e-6, mrr_y.area)) < 0.62:
                    continue
                if (mrr_y.intersection(carriageway_union).area / max(1e-6, mrr_y.area)) < 0.85:
                    continue
                if _emit_marking_poly(
                    mrr_y,
                    road_projector,
                    centerlines_layer,
                    clean_y_sat,
                    None,
                    z_bias=0.017,
                ):
                    satellite_recovered_count += 1

    # 6. Rivers layer (OSM inland water + VWorld lt_c_wkmstrm + cadastral 천/구/유)
    water_layer = MeshLayer(name="Rivers")
    river_raw_polys: List[Polygon] = []
    for w in osm.water:
        if len(w.outer) < 3:
            continue
        try:
            poly = Polygon(w.outer, w.holes)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty:
                river_raw_polys.append(poly)
        except Exception:
            continue
    if vworld_rivers:
        for vp in vworld_rivers:
            if vp is not None and not vp.is_empty:
                river_raw_polys.append(vp)
    if parcels:
        for p in parcels:
            if p.jimok in ("천", "구", "유") and len(p.outer) >= 3:
                try:
                    pp = Polygon(p.outer, p.holes)
                    if not pp.is_valid:
                        pp = pp.buffer(0)
                    if not pp.is_empty:
                        river_raw_polys.append(pp)
                except Exception:
                    continue

    # 6b. Sea layer (OSM bay/sea + VWorld coastal sea outside Korean land polygons)
    sea_layer = MeshLayer(name="Sea")
    sea_raw_polys: List[Polygon] = []
    for s_item in osm.sea:
        if len(s_item.outer) < 3:
            continue
        try:
            sp = Polygon(s_item.outer, s_item.holes)
            if not sp.is_valid:
                sp = sp.buffer(0)
            if not sp.is_empty:
                sea_raw_polys.append(sp)
        except Exception:
            continue
    if vworld_sea:
        for sp in vworld_sea:
            if sp is not None and not sp.is_empty:
                sea_raw_polys.append(sp)

    sea_union = None
    if sea_raw_polys:
        try:
            su = unary_union(sea_raw_polys)
            if not su.is_valid:
                su = su.buffer(0)
            if clip_to_bounds:
                su = su.intersection(clip_box)
            if not su.is_empty:
                sea_union = su
                for spoly in _extract_polygons(su):
                    if is_flat_terrain:
                        spec = _poly_to_planar_spec(spoly, Z_WATER, 0.0)
                        if spec:
                            clean_sea_polys.append(spec)
                    for t0, t1, t2 in _triangulate_polygon(spoly):
                        sea_layer.add_triangle(
                            (t0[0], t0[1], terrain.sample_z(t0[0], t0[1], terrain_exaggeration) + Z_WATER),
                            (t1[0], t1[1], terrain.sample_z(t1[0], t1[1], terrain_exaggeration) + Z_WATER),
                            (t2[0], t2[1], terrain.sample_z(t2[0], t2[1], terrain_exaggeration) + Z_WATER),
                        )
        except Exception:
            sea_union = None

    river_union = None
    if river_raw_polys:
        try:
            ru = unary_union(river_raw_polys)
            if not ru.is_valid:
                ru = ru.buffer(0)
            if clip_to_bounds:
                ru = ru.intersection(clip_box)
            if sea_union is not None and not sea_union.is_empty:
                ru = ru.difference(sea_union)
            if carriageway_union is not None and not carriageway_union.is_empty:
                ru = ru.difference(carriageway_union)
            if not ru.is_empty:
                river_union = ru
                for wpoly in _extract_polygons(ru):
                    if is_flat_terrain:
                        spec = _poly_to_planar_spec(wpoly, Z_WATER, 0.0)
                        if spec:
                            clean_water_polys.append(spec)
                    for t0, t1, t2 in _triangulate_polygon(wpoly):
                        water_layer.add_triangle(
                            (t0[0], t0[1], terrain.sample_z(t0[0], t0[1], terrain_exaggeration) + Z_WATER),
                            (t1[0], t1[1], terrain.sample_z(t1[0], t1[1], terrain_exaggeration) + Z_WATER),
                            (t2[0], t2[1], terrain.sample_z(t2[0], t2[1], terrain_exaggeration) + Z_WATER),
                        )
        except Exception:
            river_union = None

    # 7. Greenery / Mountain layer (OSM parks/forests/woods + VWorld 임야/공원 parcels)
    greenery_layer = MeshLayer(name="Greenery")
    green_raw_polys: List[Polygon] = []
    for g in osm.greenery:
        if len(g.outer) < 3:
            continue
        try:
            poly = Polygon(g.outer, g.holes)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty:
                green_raw_polys.append(poly)
        except Exception:
            continue
    if parcels:
        for p in parcels:
            if p.jimok in ("임", "공") and len(p.outer) >= 3:
                try:
                    pp = Polygon(p.outer, p.holes)
                    if not pp.is_valid:
                        pp = pp.buffer(0)
                    if not pp.is_empty:
                        green_raw_polys.append(pp)
                except Exception:
                    continue

    green_union = None
    if green_raw_polys:
        try:
            gu = unary_union(green_raw_polys)
            if not gu.is_valid:
                gu = gu.buffer(0)
            if clip_to_bounds:
                gu = gu.intersection(clip_box)
            if carriageway_union is not None and not carriageway_union.is_empty:
                gu = gu.difference(carriageway_union)
            if sw_union is not None and not sw_union.is_empty:
                gu = gu.difference(sw_union)
            if river_union is not None and not river_union.is_empty:
                gu = gu.difference(river_union)
            if sea_union is not None and not sea_union.is_empty:
                gu = gu.difference(sea_union)
            if not gu.is_empty:
                green_union = gu
                for gpoly in _extract_polygons(gu):
                    if is_flat_terrain:
                        spec = _poly_to_planar_spec(gpoly, Z_GREENERY, 0.0)
                        if spec:
                            clean_greenery_polys.append(spec)
                    for t0, t1, t2 in _triangulate_polygon(gpoly):
                        greenery_layer.add_triangle(
                            (t0[0], t0[1], terrain.sample_z(t0[0], t0[1], terrain_exaggeration) + Z_GREENERY),
                            (t1[0], t1[1], terrain.sample_z(t1[0], t1[1], terrain_exaggeration) + Z_GREENERY),
                            (t2[0], t2[1], terrain.sample_z(t2[0], t2[1], terrain_exaggeration) + Z_GREENERY),
                        )
        except Exception:
            green_union = None

    # 7b. Railways & Bridges layer (OSM railways + man_made=bridge + bridge=yes road decks)
    rail_bridge_layer = MeshLayer(name="Railways_Bridges")
    rb_raw_polys: List[Tuple[Polygon, float, float]] = []
    for rw in osm.railways:
        if len(rw.points) < 2:
            continue
        try:
            rline = LineString(rw.points)
            if clip_to_bounds:
                rline = rline.intersection(clip_box)
            if rline.is_empty:
                continue
            rbuf = rline.buffer(rw.width * 0.5, cap_style=2, join_style=2, resolution=2)
            for rp in _extract_polygons(rbuf):
                rb_raw_polys.append((rp, 0.02 if not rw.is_bridge else 0.45, 0.35))
        except Exception:
            continue
    for br in osm.bridges:
        if len(br.outer) < 3:
            continue
        try:
            bp = Polygon(br.outer, br.holes)
            if not bp.is_valid:
                bp = bp.buffer(0)
            if clip_to_bounds:
                bp = bp.intersection(clip_box)
            for sub_bp in _extract_polygons(bp):
                rb_raw_polys.append((sub_bp, 0.35, 0.55))
        except Exception:
            continue
    for r_item in osm.roads:
        if not r_item.is_bridge or len(r_item.points) < 2:
            continue
        try:
            bline = LineString(r_item.points)
            if clip_to_bounds:
                bline = bline.intersection(clip_box)
            if bline.is_empty:
                continue
            bbuf = bline.buffer(r_item.width * 0.5 + 0.6, cap_style=2, join_style=2, resolution=2)
            for bp in _extract_polygons(bbuf):
                rb_raw_polys.append((bp, 0.30, 0.55))
        except Exception:
            continue

    for rb_poly, z_off, thick in rb_raw_polys:
        if rb_poly.is_empty or rb_poly.area < 1.0:
            continue
        if is_flat_terrain:
            spec = _poly_to_planar_spec(rb_poly, z_off, thick)
            if spec:
                clean_rail_bridge_polys.append(spec)
        # Extrude crisp 3D slab for preview/OBJ/DXF
        top_z_add = z_off + thick
        for t0, t1, t2 in _triangulate_polygon(rb_poly):
            z0 = terrain.sample_z(t0[0], t0[1], terrain_exaggeration) + top_z_add
            z1 = terrain.sample_z(t1[0], t1[1], terrain_exaggeration) + top_z_add
            z2 = terrain.sample_z(t2[0], t2[1], terrain_exaggeration) + top_z_add
            rail_bridge_layer.add_triangle((t0[0], t0[1], z0), (t1[0], t1[1], z1), (t2[0], t2[1], z2))
        ext_coords = list(rb_poly.exterior.coords)
        for i in range(len(ext_coords) - 1):
            ax, ay = float(ext_coords[i][0]), float(ext_coords[i][1])
            bx, by = float(ext_coords[i + 1][0]), float(ext_coords[i + 1][1])
            za = terrain.sample_z(ax, ay, terrain_exaggeration)
            zb = terrain.sample_z(bx, by, terrain_exaggeration)
            rail_bridge_layer.add_quad(
                (ax, ay, za + z_off),
                (bx, by, zb + z_off),
                (bx, by, zb + top_z_add),
                (ax, ay, za + top_z_add),
            )

    # 8. VWorld cadastral parcel boundary polylines (kept only for stats count; not exported as red lines)
    parcel_polylines: List[List[Vec3]] = []
    if parcels:
        for p in parcels:
            if len(p.outer) < 3:
                continue
            try:
                poly = Polygon(p.outer)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if clip_to_bounds:
                    poly = poly.intersection(clip_box)
            except Exception:
                continue
            for ppoly in _extract_polygons(poly):
                coords = list(ppoly.exterior.coords)
                if len(coords) >= 4:
                    parcel_polylines.append(
                        [
                            (
                                float(x),
                                float(y),
                                terrain.sample_z(float(x), float(y), terrain_exaggeration) + Z_PARCEL,
                            )
                            for x, y in coords
                        ]
                    )

    return SiteMeshModel(
        terrain=terrain_layer,
        base=base_layer,
        buildings=buildings_layer,
        roads=roads_layer,
        sidewalks=sidewalks_layer,
        curbs=curbs_layer,
        crosswalks=crosswalks_layer,
        centerlines=centerlines_layer,
        road_markings=markings_layer,
        water=water_layer,
        sea=sea_layer,
        greenery=greenery_layer,
        railways_bridges=rail_bridge_layer,
        building_specs=building_specs,
        contour_segments=contour_segments,
        parcel_polylines=parcel_polylines,
        crosswalk_count=crosswalk_count,
        hdmap_mark_count=hdmap_mark_count,
        satellite_recovered_count=satellite_recovered_count,
        satellite_source=satellite_source,
        terrain_grid_pts=grid_pts,
        base_bottom_z=-float(base_thickness),
        is_flat_terrain=is_flat_terrain,
        clean_terrain_polys=clean_terrain_polys,
        clean_parcel_polys=clean_parcel_polys,
        clean_road_polys=clean_road_polys,
        clean_sidewalk_polys=clean_sidewalk_polys,
        clean_water_polys=clean_water_polys,
        clean_sea_polys=clean_sea_polys,
        clean_greenery_polys=clean_greenery_polys,
        clean_crosswalk_polys=clean_crosswalk_polys,
        clean_centerline_polys=clean_centerline_polys,
        clean_marking_polys=clean_marking_polys,
        clean_rail_bridge_polys=clean_rail_bridge_polys,
    )


def export_obj_bytes(model: SiteMeshModel) -> bytes:
    lines: List[str] = [
        "# SiteCraft 3D Architectural Site Model",
        "# Units: meters | Coordinate System: Local Origin (0,0,0), Z-Up (Rhino/CAD)",
        "",
    ]
    v_offset = 1
    for layer in model.all_layers():
        if not layer.faces:
            continue
        lines.append(f"g {layer.name}")
        for vx, vy, vz in layer.vertices:
            lines.append(f"v {vx:.3f} {vy:.3f} {vz:.3f}")
        for i0, i1, i2 in layer.faces:
            lines.append(f"f {i0 + v_offset} {i1 + v_offset} {i2 + v_offset}")
        lines.append("")
        v_offset += len(layer.vertices)
    return "\n".join(lines).encode("utf-8")


def export_dxf_bytes(model: SiteMeshModel) -> bytes:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6  # Meters
    msp = doc.modelspace()

    layer_colors: Dict[str, int] = {
        "Roads": 251,
        "Sidewalks": 250,
        "Rivers": 151,
        "Sea": 161,
        "Greenery": 3,
        "Parcels": 254,
        "Curbs": 8,
        "Buildings": 7,
        "RoadMarkings_White": 7,
        "RoadMarkings_Yellow": 2,
        "Railways_Bridges": 252,
    }

    for layer in model.all_layers():
        if not layer.faces:
            continue
        lname = layer.name.upper()
        if lname not in doc.layers:
            doc.layers.add(lname, color=layer_colors.get(layer.name, 7))
        verts = layer.vertices
        for i0, i1, i2 in layer.faces:
            p0, p1, p2 = verts[i0], verts[i1], verts[i2]
            msp.add_3dface([p0, p1, p2, p2], dxfattribs={"layer": lname})

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def build_preview_payload(model: SiteMeshModel) -> Dict[str, object]:
    def pack_mesh(layer: MeshLayer) -> Dict[str, List[float]]:
        pos: List[float] = []
        verts = layer.vertices
        for i0, i1, i2 in layer.faces:
            for idx in (i0, i1, i2):
                x, y, z = verts[idx]
                pos.extend([round(x, 2), round(z, 2), round(-y, 2)])
        return {"positions": pos}

    return {
        "terrain": pack_mesh(model.terrain),
        "base": {"positions": []},
        "buildings": pack_mesh(model.buildings),
        "roads": pack_mesh(model.roads),
        "sidewalks": pack_mesh(model.sidewalks),
        "curbs": pack_mesh(model.curbs),
        "crosswalks": {"positions": []},
        "centerlines": pack_mesh(model.centerlines),
        "road_markings": pack_mesh(model.road_markings),
        "water": pack_mesh(model.water),
        "sea": pack_mesh(model.sea),
        "greenery": pack_mesh(model.greenery),
        "railways_bridges": pack_mesh(model.railways_bridges),
        "contours": {"positions": []},
        "parcels": {"positions": []},
    }
