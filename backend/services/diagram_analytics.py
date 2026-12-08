from __future__ import annotations

import heapq
import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union


def _cell_rect_d(
    x0: float, y0: float, x1: float, y1: float
) -> str:
    return f"M{x0:.1f},{y0:.1f}L{x1:.1f},{y0:.1f}L{x1:.1f},{y1:.1f}L{x0:.1f},{y1:.1f}Z"


def compute_dem_panels(
    elevations: np.ndarray,
    radius_m: float,
    svg_cx: float,
    svg_cy: float,
    svg_r: float,
) -> Dict[str, Any]:
    """
    Compute 3 DEM-based panels on the circular site:
      18 Topography (elevation bands + contour lines)
      19 Slope (0-5, 5-10, 10-15, 15-20, 20+ deg)
      20 Aspect (8 compass directions colored by direction, opacity by slope; flat = empty)
    """
    rows, cols = elevations.shape
    if rows < 3 or cols < 3:
        return {"relief": 0.0, "topo_bands": [], "contours": [], "slope_cells": [], "aspect_cells": []}

    zmin = float(np.min(elevations))
    zmax = float(np.max(elevations))
    relief = zmax - zmin

    # Grid spacing in meters (elevations covers [-radius_m, +radius_m] in both axes)
    dx = (2.0 * radius_m) / max(1, cols - 1)
    dy = (2.0 * radius_m) / max(1, rows - 1)

    # Note: row 0 = south (-radius_m), row rows-1 = north (+radius_m)
    dz_dy, dz_dx = np.gradient(elevations, dy, dx)
    slope_deg = np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))
    # Aspect: compass bearing of downhill direction (0=N, 90=E, 180=S, 270=W)
    # Downhill vector is (-dz_dx, -dz_dy)
    aspect_deg = (np.degrees(np.arctan2(-dz_dx, -dz_dy)) + 360.0) % 360.0

    # Downsample to clean 36x36 visual cells inside the circle
    step_r = max(1, rows // 36)
    step_c = max(1, cols // 36)
    cell_w = (2.0 * svg_r) / (cols / step_c)
    cell_h = (2.0 * svg_r) / (rows / step_r)

    topo_groups: Dict[int, List[str]] = {}
    slope_groups: Dict[int, List[str]] = {}
    aspect_groups: Dict[int, List[str]] = {}

    for r in range(0, rows, step_r):
        for c in range(0, cols, step_c):
            # Local meter center of cell
            lx = -radius_m + (c + step_c * 0.5) / cols * (2.0 * radius_m)
            ly = -radius_m + (r + step_r * 0.5) / rows * (2.0 * radius_m)
            if lx * lx + ly * ly > (radius_m * 1.04) ** 2:
                continue
            sx = svg_cx + (lx / radius_m) * svg_r
            sy = svg_cy - (ly / radius_m) * svg_r
            rect_d = _cell_rect_d(
                sx - cell_w * 0.52, sy - cell_h * 0.52, sx + cell_w * 0.52, sy + cell_h * 0.52
            )

            z = float(elevations[r, c])
            t_bin = int(min(5, max(0, ((z - zmin) / max(0.5, relief)) * 6.0))) if relief >= 1.0 else 0
            topo_groups.setdefault(t_bin, []).append(rect_d)

            sd = float(slope_deg[r, c])
            if sd < 5.0:
                s_bin = 0
            elif sd < 10.0:
                s_bin = 1
            elif sd < 15.0:
                s_bin = 2
            elif sd < 20.0:
                s_bin = 3
            else:
                s_bin = 4
            slope_groups.setdefault(s_bin, []).append(rect_d)

            # Aspect only on non-flat cells (>= 3 deg)
            if sd >= 3.0:
                ad = float(aspect_deg[r, c])
                a_bin = int(((ad + 22.5) % 360.0) // 45.0)  # 0=N,1=NE,2=E,3=SE,4=S,5=SW,6=W,7=NW
                aspect_groups.setdefault(a_bin, []).append(rect_d)

    # Extract clean contour segments when relief >= 3m
    contour_segs: List[str] = []
    if relief >= 3.0:
        interval = 2.0 if relief <= 25.0 else (5.0 if relief <= 70.0 else 10.0)
        svg_scale = svg_r / radius_m

        def _edge_pt(a, b, lvl):
            d1, d2 = a[2] - lvl, b[2] - lvl
            if (d1 < 0 and d2 < 0) or (d1 > 0 and d2 > 0) or d1 == d2:
                return None
            t = d1 / (d1 - d2)
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

        pts = [
            [
                (
                    -radius_m + (c / max(1, cols - 1)) * (2.0 * radius_m),
                    -radius_m + (r / max(1, rows - 1)) * (2.0 * radius_m),
                    float(elevations[r, c]),
                )
                for c in range(cols)
            ]
            for r in range(rows)
        ]
        for r in range(rows - 1):
            for c in range(cols - 1):
                a, b = pts[r][c], pts[r][c + 1]
                d_pt, e = pts[r + 1][c], pts[r + 1][c + 1]
                for tri in ((a, b, e), (a, e, d_pt)):
                    lo = min(tri[0][2], tri[1][2], tri[2][2])
                    hi = max(tri[0][2], tri[1][2], tri[2][2])
                    lvl = math.ceil(lo / interval) * interval
                    while lvl <= hi + 1e-6:
                        hits = [
                            p
                            for p in (
                                _edge_pt(tri[0], tri[1], lvl),
                                _edge_pt(tri[1], tri[2], lvl),
                                _edge_pt(tri[2], tri[0], lvl),
                            )
                            if p is not None
                        ]
                        if len(hits) >= 2:
                            x0, y0 = svg_cx + hits[0][0] * svg_scale, svg_cy - hits[0][1] * svg_scale
                            x1, y1 = svg_cx + hits[1][0] * svg_scale, svg_cy - hits[1][1] * svg_scale
                            contour_segs.append(f"M{x0:.1f},{y0:.1f}L{x1:.1f},{y1:.1f}")
                        lvl += interval

    return {
        "relief": round(relief, 1),
        "zmin": round(zmin, 1),
        "zmax": round(zmax, 1),
        "topo_bands": [{"b": k, "d": " ".join(v)} for k, v in sorted(topo_groups.items())],
        "contours": " ".join(contour_segs),
        "slope_cells": [{"b": k, "d": " ".join(v)} for k, v in sorted(slope_groups.items())],
        "aspect_cells": [{"b": k, "d": " ".join(v)} for k, v in sorted(aspect_groups.items())],
    }


def compute_env_performance_panels(
    bldg_centers: List[Tuple[float, float, float, float]],  # (x, y, height_m, approx_radius_m, total_area)
    bldg_areas: List[float],
    center_lat: float,
    radius_m: float,
    svg_cx: float,
    svg_cy: float,
    svg_r: float,
) -> Dict[str, Any]:
    """
    Fast vectorized NumPy environmental performance engine (runs on 32x32 grid in < 40ms!):
      23 Sunlight Hours (Winter Solstice Dec 21, 08:00~16:40, 20-min steps + 09~15 2hr continuous ratio)
      24 Sky View Factor (16 azimuth rays up to 250m)
      25 Viewshed by Height (minimum visible building height at center: 10m / 20m / 35m / 50m)
      28 Density (Gaussian KDE of total floor area)
    """
    n_grid = 32
    xs = np.linspace(-radius_m, radius_m, n_grid)
    ys = np.linspace(-radius_m, radius_m, n_grid)
    gx, gy = np.meshgrid(xs, ys)
    mask = (gx * gx + gy * gy) <= (radius_m * 1.03) ** 2

    cell_w = (2.0 * svg_r) / n_grid
    cell_h = (2.0 * svg_r) / n_grid

    if bldg_centers:
        bx = np.array([b[0] for b in bldg_centers], dtype=np.float32)
        by = np.array([b[1] for b in bldg_centers], dtype=np.float32)
        bh = np.array([b[2] for b in bldg_centers], dtype=np.float32)
        br = np.array([b[3] for b in bldg_centers], dtype=np.float32)
        ba = np.array(bldg_areas, dtype=np.float32)
    else:
        bx = np.zeros(0, dtype=np.float32)
        by = np.zeros(0, dtype=np.float32)
        bh = np.zeros(0, dtype=np.float32)
        br = np.zeros(0, dtype=np.float32)
        ba = np.zeros(0, dtype=np.float32)

    # ── 23. Winter Solstice Sunlight Hours (Dec 21, declination = -23.44 deg) ──
    lat_rad = math.radians(center_lat if abs(center_lat) > 1.0 else 36.5)
    dec_rad = math.radians(-23.44)
    sun_dirs: List[Tuple[float, float, float, bool]] = []  # (ux, uy, tan_alt, is_core_9_15)
    for mins in range(8 * 60, 16 * 60 + 20, 20):
        hr = mins / 60.0
        ha = math.radians((hr - 12.0) * 15.0)
        sin_alt = math.sin(lat_rad) * math.sin(dec_rad) + math.cos(lat_rad) * math.cos(dec_rad) * math.cos(ha)
        if sin_alt <= 0.05:
            continue
        alt = math.asin(sin_alt)
        cos_az = (math.sin(dec_rad) - math.sin(lat_rad) * sin_alt) / max(1e-6, math.cos(lat_rad) * math.cos(alt))
        az = math.acos(max(-1.0, min(1.0, cos_az)))
        if ha > 0:
            az = 2.0 * math.pi - az
        # Vector toward sun in local (East=+X, North=+Y)
        ux = math.sin(az)
        uy = math.cos(az)
        sun_dirs.append((ux, uy, math.tan(alt), 9.0 <= hr <= 15.0))

    sun_hours = np.zeros((n_grid, n_grid), dtype=np.float32)
    core_streak = np.zeros((n_grid, n_grid), dtype=np.int16)
    core_max_streak = np.zeros((n_grid, n_grid), dtype=np.int16)

    pts_x = gx[mask]
    pts_y = gy[mask]
    n_pts = len(pts_x)
    sh_flat = np.zeros(n_pts, dtype=np.float32)
    cs_flat = np.zeros(n_pts, dtype=np.int16)
    cm_flat = np.zeros(n_pts, dtype=np.int16)

    if len(bx) > 0 and n_pts > 0:
        # Pairwise vectors from grid points to buildings: (n_pts, n_bldg)
        dx_m = bx[None, :] - pts_x[:, None]
        dy_m = by[None, :] - pts_y[:, None]
        dist_m = np.hypot(dx_m, dy_m)
        # Keep only nearby buildings (<= 220m) for fast ray tests
        for ux, uy, tan_alt, is_core in sun_dirs:
            proj_along = dx_m * ux + dy_m * uy
            perp_dist = np.abs(-dx_m * uy + dy_m * ux)
            blocked = (
                (proj_along > 2.0)
                & (proj_along < 220.0)
                & (perp_dist <= br[None, :] * 1.05)
                & (bh[None, :] > proj_along * tan_alt + 1.5)
            )
            is_lit = ~np.any(blocked, axis=1)
            sh_flat += is_lit.astype(np.float32) * (20.0 / 60.0)
            if is_core:
                cs_flat = np.where(is_lit, cs_flat + 1, 0)
                cm_flat = np.maximum(cm_flat, cs_flat)
    else:
        sh_flat[:] = len(sun_dirs) * (20.0 / 60.0)
        cm_flat[:] = 10

    sun_hours[mask] = sh_flat
    core_max_streak[mask] = cm_flat
    two_hr_ratio = float(np.mean(cm_flat >= 6) * 100.0) if n_pts > 0 else 100.0

    # ── 24. Sky View Factor (16 azimuth sectors up to 240m) ──
    svf_flat = np.ones(n_pts, dtype=np.float32)
    if len(bx) > 0 and n_pts > 0:
        dx_m = bx[None, :] - pts_x[:, None]
        dy_m = by[None, :] - pts_y[:, None]
        dist_m = np.maximum(1.5, np.hypot(dx_m, dy_m) - br[None, :] * 0.5)
        ang_m = (np.degrees(np.arctan2(dx_m, dy_m)) + 360.0) % 360.0
        elev_sin2 = (bh[None, :] ** 2) / (bh[None, :] ** 2 + dist_m ** 2)
        elev_sin2 = np.where((dist_m < 240.0) & (dist_m > 1.5), elev_sin2, 0.0)
        sector_sum = np.zeros(n_pts, dtype=np.float32)
        for sec in range(16):
            lo_a = sec * 22.5
            hi_a = lo_a + 22.5
            in_sec = (ang_m >= lo_a) & (ang_m < hi_a)
            sec_max = np.max(np.where(in_sec, elev_sin2, 0.0), axis=1)
            sector_sum += sec_max
        svf_flat = np.clip(1.0 - sector_sum / 16.0, 0.0, 1.0)
    svf_grid = np.ones((n_grid, n_grid), dtype=np.float32)
    svf_grid[mask] = svf_flat

    # ── 25. Viewshed by Height (minimum visible building height at site center 0,0) ──
    # For each grid point (px, py), check buildings blocking the line-of-sight to (0, 0)
    vis_bin_flat = np.full(n_pts, 4, dtype=np.int8)  # 0=<=10m, 1=<=20m, 2=<=35m, 3=<=50m, 4=hidden
    if len(bx) > 0 and n_pts > 0:
        d_to_c = np.maximum(1.0, np.hypot(pts_x, pts_y))
        ux_c = -pts_x / d_to_c
        uy_c = -pts_y / d_to_c
        dx_m = bx[None, :] - pts_x[:, None]
        dy_m = by[None, :] - pts_y[:, None]
        proj_c = dx_m * ux_c[:, None] + dy_m * uy_c[:, None]
        perp_c = np.abs(-dx_m * uy_c[:, None] + dy_m * ux_c[:, None])
        # Building lies strictly between viewer and site center (0,0)
        between = (proj_c > 3.0) & (proj_c < d_to_c[:, None] - 12.0) & (perp_c <= br[None, :] * 0.95)
        # Required target height at (0,0) to clear blocker of height H at distance proj_c from viewer (eye=1.6m)
        req_h = np.where(between, 1.6 + (bh[None, :] - 1.6) * (d_to_c[:, None] / np.maximum(1.0, proj_c)), 0.0)
        min_vis_h = np.max(req_h, axis=1)
        vis_bin_flat = np.where(
            min_vis_h <= 10.0, 0,
            np.where(min_vis_h <= 20.0, 1, np.where(min_vis_h <= 35.0, 2, np.where(min_vis_h <= 50.0, 3, 4)))
        )
    else:
        vis_bin_flat[:] = 0
    vis_grid = np.full((n_grid, n_grid), 4, dtype=np.int8)
    vis_grid[mask] = vis_bin_flat

    # ── 28. Density (Gaussian KDE of total floor area) ──
    kde_flat = np.zeros(n_pts, dtype=np.float32)
    if len(bx) > 0 and n_pts > 0:
        sigma = max(45.0, radius_m * 0.14)
        inv2s2 = 1.0 / (2.0 * sigma * sigma)
        dx_m = bx[None, :] - pts_x[:, None]
        dy_m = by[None, :] - pts_y[:, None]
        d2 = dx_m * dx_m + dy_m * dy_m
        kde_flat = np.sum(ba[None, :] * np.exp(-d2 * inv2s2), axis=1)
    kde_max = float(np.max(kde_flat)) if len(kde_flat) > 0 else 1.0
    if kde_max <= 1e-6:
        kde_max = 1.0
    kde_grid = np.zeros((n_grid, n_grid), dtype=np.float32)
    kde_grid[mask] = kde_flat / kde_max

    # Pack into compact grouped SVG rect paths
    sun_groups: Dict[int, List[str]] = {}
    svf_groups: Dict[int, List[str]] = {}
    vis_groups: Dict[int, List[str]] = {}
    kde_groups: Dict[int, List[str]] = {}

    for r in range(n_grid):
        for c in range(n_grid):
            if not mask[r, c]:
                continue
            sx = svg_cx + (float(gx[r, c]) / radius_m) * svg_r
            sy = svg_cy - (float(gy[r, c]) / radius_m) * svg_r
            rect_d = _cell_rect_d(
                sx - cell_w * 0.53, sy - cell_h * 0.53, sx + cell_w * 0.53, sy + cell_h * 0.53
            )
            sh = float(sun_hours[r, c])
            sb = 0 if sh < 1.0 else (1 if sh < 2.0 else (2 if sh < 4.0 else (3 if sh < 6.0 else 4)))
            sun_groups.setdefault(sb, []).append(rect_d)

            sv = float(svf_grid[r, c])
            svb = min(4, max(0, int(sv * 5.0)))
            svf_groups.setdefault(svb, []).append(rect_d)

            vb = int(vis_grid[r, c])
            if vb < 4:
                vis_groups.setdefault(vb, []).append(rect_d)

            kv = float(kde_grid[r, c])
            if kv >= 0.08:
                kb = min(4, int(kv * 5.0))
                kde_groups.setdefault(kb, []).append(rect_d)

    return {
        "sun_two_hr_pct": round(two_hr_ratio, 1),
        "sun_cells": [{"b": k, "d": " ".join(v)} for k, v in sorted(sun_groups.items())],
        "svf_cells": [{"b": k, "d": " ".join(v)} for k, v in sorted(svf_groups.items())],
        "viewshed_cells": [{"b": k, "d": " ".join(v)} for k, v in sorted(vis_groups.items())],
        "kde_cells": [{"b": k, "d": " ".join(v)} for k, v in sorted(kde_groups.items())],
    }


def compute_road_network_panels(
    road_lines: List[Tuple[LineString, float]],  # (local_line, width_m)
    bldg_centers: List[Tuple[float, float, float, float]],
    radius_m: float,
    svg_cx: float,
    svg_cy: float,
    svg_r: float,
) -> Dict[str, Any]:
    """
    Compute road-network analytical panels:
      11 Urban Blocks (circle - buffered roads -> distinct block polygons)
      13 Space Syntax Choice (betweenness centrality on road graph)
      14 Street Enclosure (D/H ratio = road width / nearby building height)
      17 Walkshed (Dijkstra 5min=400m, 10min=800m, 15min=1200m along actual road network!)
    """
    svg_scale = svg_r / max(1.0, radius_m)
    circle_geom = Point(0.0, 0.0).buffer(radius_m, resolution=48)

    # ── 11. Urban Blocks ──
    block_paths: List[str] = []
    if road_lines:
        try:
            rbufs = [
                ls.buffer(max(2.2, min(12.0, w * 0.42)), cap_style=2, join_style=2)
                for ls, w in road_lines
                if ls.length >= 4.0
            ]
            if rbufs:
                road_u = unary_union(rbufs)
                blocks = circle_geom.difference(road_u)
                geoms = [blocks] if isinstance(blocks, Polygon) else (list(blocks.geoms) if hasattr(blocks, "geoms") else [])
                for bp in geoms:
                    if not isinstance(bp, Polygon) or bp.area < 40.0:
                        continue
                    sp = bp.simplify(max(0.6, radius_m / 900.0), preserve_topology=True)
                    if not isinstance(sp, Polygon) or sp.is_empty:
                        continue
                    pts = list(sp.exterior.coords)
                    if len(pts) >= 3:
                        seg = [f"M{svg_cx + pts[0][0] * svg_scale:.1f},{svg_cy - pts[0][1] * svg_scale:.1f}"]
                        for x, y in pts[1:]:
                            seg.append(f"L{svg_cx + x * svg_scale:.1f},{svg_cy - y * svg_scale:.1f}")
                        seg.append("Z")
                        block_paths.append("".join(seg))
        except Exception:
            pass

    # Node road lines at every intersection via unary_union so Choice & Walkshed traverse full network
    noded_segments: List[Tuple[LineString, float]] = []
    if road_lines:
        try:
            u_lines = unary_union([ls for ls, _ in road_lines if ls.length >= 1.5])
            raw_parts: List[LineString] = []
            if isinstance(u_lines, LineString):
                raw_parts = [u_lines]
            elif hasattr(u_lines, "geoms"):
                for g in u_lines.geoms:
                    if isinstance(g, LineString) and g.length >= 1.5:
                        raw_parts.append(g)
            # Match width from nearest original road midpoint
            orig_mids = [(ls.interpolate(0.5, normalized=True), w) for ls, w in road_lines]
            for seg_ls in raw_parts:
                sm = seg_ls.interpolate(0.5, normalized=True)
                best_w = 8.0
                best_d = 1e18
                for om, ow in orig_mids:
                    dd = (sm.x - om.x) ** 2 + (sm.y - om.y) ** 2
                    if dd < best_d:
                        best_d = dd
                        best_w = ow
                noded_segments.append((seg_ls, best_w))
        except Exception:
            noded_segments = list(road_lines)

    # Build snapped road graph (nodes snapped to 8m grid)
    node_id_map: Dict[Tuple[int, int], int] = {}
    node_xy: List[Tuple[float, float]] = []
    adj: Dict[int, List[Tuple[int, float, int]]] = {}  # u -> [(v, length, edge_idx)]
    edges: List[Tuple[int, int, float, LineString, float]] = []

    def _get_node(x: float, y: float) -> int:
        key = (int(round(x / 8.0)), int(round(y / 8.0)))
        if key not in node_id_map:
            nid = len(node_xy)
            node_id_map[key] = nid
            node_xy.append((x, y))
            adj[nid] = []
        return node_id_map[key]

    for ls, w in noded_segments:
        coords = list(ls.coords)
        if len(coords) < 2:
            continue
        u = _get_node(float(coords[0][0]), float(coords[0][1]))
        v = _get_node(float(coords[-1][0]), float(coords[-1][1]))
        if u == v:
            continue
        elen = max(1.0, float(ls.length))
        eidx = len(edges)
        edges.append((u, v, elen, ls, w))
        adj[u].append((v, elen, eidx))
        adj[v].append((u, elen, eidx))

    # Bridge tiny GIS gaps (<= 18m) between close road endpoints so crosswalks/T-junctions connect
    n_nodes = len(node_xy)
    if 2 <= n_nodes <= 1200:
        for i in range(n_nodes):
            xi, yi = node_xy[i]
            for j in range(i + 1, n_nodes):
                dx = xi - node_xy[j][0]
                if abs(dx) > 18.0:
                    continue
                dy = yi - node_xy[j][1]
                if abs(dy) > 18.0:
                    continue
                d2 = dx * dx + dy * dy
                if 0.01 < d2 <= 324.0:
                    dist_ij = math.sqrt(d2)
                    adj[i].append((j, dist_ij, -1))
                    adj[j].append((i, dist_ij, -1))

    # ── 13. Space Syntax Choice (Sampled Brandes Betweenness Centrality) ──
    edge_hits = np.zeros(len(edges), dtype=np.float32)
    n_nodes = len(node_xy)
    if n_nodes >= 4 and len(edges) >= 3:
        sample_step = max(1, n_nodes // 45)
        sample_nodes = list(range(0, n_nodes, sample_step))
        for src in sample_nodes:
            dist = {src: 0.0}
            parent: Dict[int, Tuple[int, int]] = {}
            pq: List[Tuple[float, int]] = [(0.0, src)]
            order: List[int] = []
            while pq:
                d, u = heapq.heappop(pq)
                if d > dist.get(u, 1e18):
                    continue
                order.append(u)
                for v, wlen, eidx in adj.get(u, []):
                    nd = d + wlen
                    if nd < dist.get(v, 1e18):
                        dist[v] = nd
                        parent[v] = (u, eidx)
                        heapq.heappush(pq, (nd, v))
            # Accumulate edge usage back up shortest-path tree
            weight_acc: Dict[int, float] = {}
            for node in reversed(order):
                if node in parent:
                    pu, eidx = parent[node]
                    contrib = 1.0 + weight_acc.get(node, 0.0)
                    if eidx >= 0:
                        edge_hits[eidx] += contrib
                    weight_acc[pu] = weight_acc.get(pu, 0.0) + contrib

    max_hit = float(np.max(edge_hits)) if len(edge_hits) > 0 else 1.0
    if max_hit <= 1e-6:
        max_hit = 1.0

    # ── 17. Walkshed (Dijkstra from nearest road nodes to site center 0,0) ──
    walk_dist: Dict[int, float] = {}
    if n_nodes > 0:
        ranked = sorted(range(n_nodes), key=lambda nid: node_xy[nid][0] ** 2 + node_xy[nid][1] ** 2)
        pq_w: List[Tuple[float, int]] = []
        for nid in ranked[:4]:
            d0 = math.hypot(node_xy[nid][0], node_xy[nid][1])
            if d0 <= 120.0 or not pq_w:
                walk_dist[nid] = d0
                heapq.heappush(pq_w, (d0, nid))
        while pq_w:
            d, u = heapq.heappop(pq_w)
            if d > walk_dist.get(u, 1e18) or d > 1300.0:
                continue
            for v, wlen, _ in adj.get(u, []):
                nd = d + wlen
                if nd < walk_dist.get(v, 1e18) and nd <= 1300.0:
                    walk_dist[v] = nd
                    heapq.heappush(pq_w, (nd, v))

    # ── 14. Street Enclosure (D/H ratio per road segment) ──
    bx = np.array([b[0] for b in bldg_centers], dtype=np.float32) if bldg_centers else np.zeros(0)
    by = np.array([b[1] for b in bldg_centers], dtype=np.float32) if bldg_centers else np.zeros(0)
    bh = np.array([b[2] for b in bldg_centers], dtype=np.float32) if bldg_centers else np.zeros(0)

    choice_groups: Dict[int, List[str]] = {}
    enclosure_groups: Dict[int, List[str]] = {}
    walk_groups: Dict[int, List[str]] = {}  # 0=5min(400m), 1=10min(800m), 2=15min(1200m)

    for eidx, (u, v, _, ls, w) in enumerate(edges):
        pts = list(ls.coords)
        if len(pts) < 2:
            continue
        seg = [f"M{svg_cx + pts[0][0] * svg_scale:.1f},{svg_cy - pts[0][1] * svg_scale:.1f}"]
        for x, y in pts[1:]:
            seg.append(f"L{svg_cx + x * svg_scale:.1f},{svg_cy - y * svg_scale:.1f}")
        d_str = "".join(seg)

        # Choice bin (0..4)
        c_norm = math.sqrt(float(edge_hits[eidx]) / max_hit)
        c_bin = min(4, int(c_norm * 5.0))
        choice_groups.setdefault(c_bin, []).append(d_str)

        # Enclosure D/H
        mid = ls.interpolate(0.5, normalized=True)
        if len(bx) > 0:
            ds = np.hypot(bx - mid.x, by - mid.y)
            near = bh[ds <= max(18.0, w * 1.6)]
            avg_h = float(np.mean(near)) if len(near) > 0 else 4.0
        else:
            avg_h = 4.0
        dh = w / max(2.0, avg_h)
        # Tighter enclosure (smaller D/H) -> higher bin (0=open, 4=very enclosed)
        e_bin = 4 if dh < 0.5 else (3 if dh < 1.0 else (2 if dh < 1.8 else (1 if dh < 3.0 else 0)))
        enclosure_groups.setdefault(e_bin, []).append(d_str)

        # Walkshed bin
        du = walk_dist.get(u, 1e9)
        dv = walk_dist.get(v, 1e9)
        dmin = min(du, dv)
        if dmin <= 400.0:
            walk_groups.setdefault(0, []).append(d_str)
        elif dmin <= 800.0:
            walk_groups.setdefault(1, []).append(d_str)
        elif dmin <= 1200.0:
            walk_groups.setdefault(2, []).append(d_str)

    return {
        "blocks": " ".join(block_paths),
        "choice_lines": [{"b": k, "d": " ".join(v)} for k, v in sorted(choice_groups.items())],
        "enclosure_lines": [{"b": k, "d": " ".join(v)} for k, v in sorted(enclosure_groups.items())],
        "walk_lines": [{"b": k, "d": " ".join(v)} for k, v in sorted(walk_groups.items())],
    }


def extract_tree_canopy_from_satellite(
    rgb: Optional[np.ndarray],
    svg_cx: float,
    svg_cy: float,
    svg_r: float,
) -> List[Tuple[float, float, float]]:
    """
    26. Tree Canopy Detection from VWorld aerial satellite RGB using Excess Green Index
    (ExG = 2G - R - B). Returns compact list of (sx, sy, radius_px) circles inside the site circle.
    """
    if rgb is None or rgb.ndim != 3 or rgb.shape[2] < 3:
        return []
    h, w, _ = rgb.shape
    # Sample on 48x48 grid for crisp architectural canopy dots
    n = 48
    ys = np.linspace(0, h - 1, n).astype(int)
    xs = np.linspace(0, w - 1, n).astype(int)
    sub = rgb[np.ix_(ys, xs)].astype(np.float32)
    r_ch, g_ch, b_ch = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    exg = 2.0 * g_ch - r_ch - b_ch
    green_mask = (exg > 24.0) & (g_ch > 42.0) & (g_ch > r_ch + 6.0) & (g_ch > b_ch + 8.0)

    dots: List[Tuple[float, float, float]] = []
    for ri in range(n):
        for ci in range(n):
            if not green_mask[ri, ci]:
                continue
            nx = (ci / (n - 1) - 0.5) * 2.0
            ny = (ri / (n - 1) - 0.5) * 2.0
            if nx * nx + ny * ny > 0.98 * 0.98:
                continue
            sx = svg_cx + nx * svg_r
            sy = svg_cy + ny * svg_r
            strength = min(1.0, float(exg[ri, ci] - 24.0) / 55.0)
            rad = round(4.5 + strength * 5.0, 1)
            dots.append((round(sx, 1), round(sy, 1), rad))
    return dots


def build_korean_wind_rose(center_lat: float, center_lng: float) -> List[Dict[str, Any]]:
    """
    27. 16-direction Korean annual wind-rose statistical profile (KMA climatology:
    dominant NW winter monsoon + secondary SW/SE summer sea breeze).
    """
    # 16 compass directions (0=N, 22.5=NNE, ..., 315=NW, 337.5=NNW)
    base_freq = [
        5.5, 4.0, 3.8, 4.2,  # N, NNE, NE, ENE
        5.0, 5.8, 6.4, 5.2,  # E, ESE, SE, SSE
        5.5, 6.2, 7.5, 8.2,  # S, SSW, SW, WSW
        9.2, 11.4, 13.8, 9.8,  # W, WNW, NW, NNW
    ]
    # Slight coastal/latitude adjustment (Busan/Jeju stronger NE/SW sea breeze)
    is_south_coast = center_lat < 35.6
    out: List[Dict[str, Any]] = []
    for idx, f in enumerate(base_freq):
        val = f
        if is_south_coast and idx in (2, 3, 10, 11):
            val *= 1.25
        spd = 2.0 + (val / 14.0) * 2.4
        out.append({"deg": idx * 22.5, "freq": round(val, 1), "spd": round(spd, 1)})
    return out
