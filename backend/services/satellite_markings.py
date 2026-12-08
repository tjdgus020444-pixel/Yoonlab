from __future__ import annotations

import asyncio
import io
import math
import os
from dataclasses import dataclass
from typing import List, Optional, Tuple
import cv2
import httpx
import numpy as np
from PIL import Image
from shapely.geometry import MultiPolygon, Polygon

TILE_SIZE = 256
ESRI_SAT_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
VWORLD_SAT_URL = (
    "https://api.vworld.kr/req/wmts/1.0.0/{key}/Satellite/{z}/{y}/{x}.jpeg"
)
DEFAULT_VWORLD_API_KEY = "BC66F4FF-12D6-4CD9-9F97-046A0BAEB7F9"


@dataclass
class SatelliteImageData:
    rgb: np.ndarray  # shape (H, W, 3), uint8, row 0 = north (+Y), row H-1 = south (-Y)
    width_meters: float
    depth_meters: float
    source: str


@dataclass
class SatelliteRecoveredMarkings:
    white_polys: List[Polygon]
    yellow_polys: List[Polygon]
    source: str


def _lng_to_tile_x(lng: float, zoom: int) -> float:
    return ((lng + 180.0) / 360.0) * (2 ** zoom)


def _lat_to_tile_y(lat: float, zoom: int) -> float:
    rad = math.radians(lat)
    return (
        (1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) / 2.0
    ) * (2 ** zoom)


async def fetch_satellite_image(
    south: float,
    west: float,
    north: float,
    east: float,
    width_meters: float,
    depth_meters: float,
    vworld_key: Optional[str] = None,
) -> Optional[SatelliteImageData]:
    """
    Download and stitch high-resolution satellite/aerial imagery aligned to the exact bbox.
    Prefers VWorld Satellite (Korean aerial orthoimagery) when a key is provided,
    and falls back to Esri World Imagery (no API key required).
    """
    max_span = max(width_meters, depth_meters)
    zoom = 19
    if max_span > 480:
        zoom = 18
    if max_span > 1050:
        zoom = 17
    if max_span > 2200:
        zoom = 16

    min_tx = int(math.floor(_lng_to_tile_x(west, zoom)))
    max_tx = int(math.floor(_lng_to_tile_x(east, zoom)))
    min_ty = int(math.floor(_lat_to_tile_y(north, zoom)))
    max_ty = int(math.floor(_lat_to_tile_y(south, zoom)))

    tiles_x = max_tx - min_tx + 1
    tiles_y = max_ty - min_ty + 1
    # Cap tile downloads to keep latency snappy (<= 49 tiles)
    while tiles_x * tiles_y > 49 and zoom > 15:
        zoom -= 1
        min_tx = int(math.floor(_lng_to_tile_x(west, zoom)))
        max_tx = int(math.floor(_lng_to_tile_x(east, zoom)))
        min_ty = int(math.floor(_lat_to_tile_y(north, zoom)))
        max_ty = int(math.floor(_lat_to_tile_y(south, zoom)))
        tiles_x = max_tx - min_tx + 1
        tiles_y = max_ty - min_ty + 1

    key = (vworld_key or os.environ.get("VWORLD_API_KEY") or DEFAULT_VWORLD_API_KEY).strip()
    use_vworld = bool(key) and not key.startswith("http")

    async def download_mosaic(provider: str) -> Optional[np.ndarray]:
        headers = {"User-Agent": "SiteCraft3D/2.0"}
        if provider == "vworld":
            headers["Referer"] = "http://localhost:5173/"

        async with httpx.AsyncClient(timeout=12.0, headers=headers) as client:
            async def get_one(tx: int, ty: int) -> Tuple[int, int, Optional[np.ndarray]]:
                url = (
                    VWORLD_SAT_URL.format(key=key, z=zoom, x=tx, y=ty)
                    if provider == "vworld"
                    else ESRI_SAT_URL.format(z=zoom, x=tx, y=ty)
                )
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        return (tx, ty, None)
                    if not resp.headers.get("content-type", "").startswith("image/"):
                        return (tx, ty, None)
                    img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                    return (tx, ty, np.asarray(img, dtype=np.uint8))
                except Exception:
                    return (tx, ty, None)

            tasks = [
                get_one(tx, ty)
                for ty in range(min_ty, max_ty + 1)
                for tx in range(min_tx, max_tx + 1)
            ]
            tiles = await asyncio.gather(*tasks)

        ok_count = sum(1 for _, _, arr in tiles if arr is not None)
        if ok_count == 0:
            return None

        mosaic = np.zeros((tiles_y * TILE_SIZE, tiles_x * TILE_SIZE, 3), dtype=np.uint8)
        for tx, ty, arr in tiles:
            if arr is None:
                continue
            dx = (tx - min_tx) * TILE_SIZE
            dy = (ty - min_ty) * TILE_SIZE
            mosaic[dy : dy + TILE_SIZE, dx : dx + TILE_SIZE] = arr
        return mosaic

    mosaic = None
    source_label = ""
    if use_vworld:
        mosaic = await download_mosaic("vworld")
        if mosaic is not None:
            source_label = f"VWorld Satellite (z{zoom})"

    if mosaic is None:
        mosaic = await download_mosaic("esri")
        if mosaic is not None:
            source_label = f"Esri Imagery (z{zoom})"

    if mosaic is None:
        return None

    # Crop exact bounding box from the stitched mosaic
    x0 = int(round((_lng_to_tile_x(west, zoom) - min_tx) * TILE_SIZE))
    x1 = int(round((_lng_to_tile_x(east, zoom) - min_tx) * TILE_SIZE))
    y0 = int(round((_lat_to_tile_y(north, zoom) - min_ty) * TILE_SIZE))
    y1 = int(round((_lat_to_tile_y(south, zoom) - min_ty) * TILE_SIZE))

    mh, mw = mosaic.shape[:2]
    x0 = max(0, min(mw - 2, x0))
    x1 = max(x0 + 2, min(mw, x1))
    y0 = max(0, min(mh - 2, y0))
    y1 = max(y0 + 2, min(mh, y1))

    cropped = mosaic[y0:y1, x0:x1]
    # Limit maximum dimension to 1600px for fast CV processing
    ch, cw = cropped.shape[:2]
    max_dim = max(ch, cw)
    if max_dim > 1600:
        scale = 1600.0 / max_dim
        cropped = cv2.resize(
            cropped,
            (max(2, int(cw * scale)), max(2, int(ch * scale))),
            interpolation=cv2.INTER_AREA,
        )

    return SatelliteImageData(
        rgb=cropped,
        width_meters=width_meters,
        depth_meters=depth_meters,
        source=source_label,
    )


def _iter_polygons(geom) -> List[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        out: List[Polygon] = []
        for g in geom.geoms:
            out.extend(_iter_polygons(g))
        return out
    return []


def _rasterize_geom(
    geom,
    img_w: int,
    img_h: int,
    width_m: float,
    depth_m: float,
) -> np.ndarray:
    """Rasterize local-meter Shapely geometry into a binary uint8 mask (0 or 255)."""
    mask = np.zeros((img_h, img_w), dtype=np.uint8)
    half_w = width_m * 0.5
    half_d = depth_m * 0.5
    sx = img_w / max(1e-6, width_m)
    sy = img_h / max(1e-6, depth_m)

    def to_px(coords) -> np.ndarray:
        pts = [
            [
                int(round((x + half_w) * sx)),
                int(round((half_d - y) * sy)),
            ]
            for x, y in coords
        ]
        return np.array(pts, dtype=np.int32)

    for poly in _iter_polygons(geom):
        ext = to_px(poly.exterior.coords)
        if len(ext) >= 3:
            cv2.fillPoly(mask, [ext], 255)
        for hole in poly.interiors:
            hpts = to_px(hole.coords)
            if len(hpts) >= 3:
                cv2.fillPoly(mask, [hpts], 0)
    return mask


def extract_missing_markings_from_satellite(
    sat: SatelliteImageData,
    carriageway_union,
    existing_markings_geom=None,
) -> SatelliteRecoveredMarkings:
    """
    Compare high-resolution satellite imagery against existing OSM road markings
    strictly inside the carriageway polygon, and recover missing white/yellow paint markings
    (crosswalks, stop lines, lane dashes, arrows, yellow lines) while filtering out vehicles.
    """
    if sat is None or carriageway_union is None or carriageway_union.is_empty:
        return SatelliteRecoveredMarkings([], [], sat.source if sat else "")

    rgb = sat.rgb
    img_h, img_w = rgb.shape[:2]
    ppm_x = img_w / max(1e-6, sat.width_meters)
    ppm_y = img_h / max(1e-6, sat.depth_meters)
    ppm = (ppm_x + ppm_y) * 0.5
    half_w = sat.width_meters * 0.5
    half_d = sat.depth_meters * 0.5

    # 1. Road interior mask (erode slightly by ~0.35m to exclude bright concrete curbs)
    road_mask = _rasterize_geom(
        carriageway_union, img_w, img_h, sat.width_meters, sat.depth_meters
    )
    erode_px = max(1, int(round(0.35 * ppm)))
    kernel_erode = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (erode_px * 2 + 1, erode_px * 2 + 1)
    )
    road_mask = cv2.erode(road_mask, kernel_erode, iterations=1)

    # 2. Exclude areas already covered by OSM-generated markings (+0.6m margin)
    search_mask = road_mask.copy()
    if existing_markings_geom is not None and not existing_markings_geom.is_empty:
        try:
            existing_buf = existing_markings_geom.buffer(0.6)
            existing_mask = _rasterize_geom(
                existing_buf, img_w, img_h, sat.width_meters, sat.depth_meters
            )
            search_mask = cv2.bitwise_and(search_mask, cv2.bitwise_not(existing_mask))
        except Exception:
            pass

    if cv2.countNonZero(search_mask) < 20:
        return SatelliteRecoveredMarkings([], [], sat.source)

    # 3. Color + Local Contrast (Top-Hat) paint detection in HSV
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    h_ch = hsv[:, :, 0]
    s_ch = hsv[:, :, 1]
    v_ch = hsv[:, :, 2].astype(np.float32)

    # Local asphalt background brightness (~5m neighborhood)
    blur_k = max(9, int(round(5.0 * ppm)) | 1)
    blur_k = min(blur_k, 41)
    bg_v = cv2.GaussianBlur(v_ch, (blur_k, blur_k), 0)
    local_diff = v_ch - bg_v

    in_search = search_mask > 0

    # White road paint: bright, low saturation, locally brighter than surrounding asphalt
    white_bin = (
        in_search
        & (v_ch >= 158.0)
        & (s_ch <= 65)
        & (local_diff >= 18.0)
    ).astype(np.uint8) * 255

    # Yellow road paint: yellow hue (14..38), medium-high saturation, locally bright
    yellow_bin = (
        in_search
        & (h_ch >= 14)
        & (h_ch <= 38)
        & (s_ch >= 65)
        & (v_ch >= 115.0)
        & (local_diff >= 12.0)
    ).astype(np.uint8) * 255

    # Clean tiny speckle noise while preserving thin 0.15m stripes
    k_open = np.ones((2, 2), dtype=np.uint8)
    white_bin = cv2.morphologyEx(white_bin, cv2.MORPH_OPEN, k_open)
    yellow_bin = cv2.morphologyEx(yellow_bin, cv2.MORPH_OPEN, k_open)

    def contours_to_filtered_polys(bin_mask: np.ndarray) -> List[Polygon]:
        contours, _ = cv2.findContours(
            bin_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        polys: List[Polygon] = []
        for cnt in contours:
            if len(cnt) < 3:
                continue
            area_px = cv2.contourArea(cnt)
            area_m2 = area_px / max(1e-6, ppm_x * ppm_y)
            # Filter out tiny noise (< 0.16 m^2) and huge glare/concrete patches (> 16 m^2)
            if area_m2 < 0.16 or area_m2 > 16.0:
                continue

            # Minimum rotated bounding box in meters: rejects cars (width ~1.8m) while keeping stripes/arrows
            (_, _), (rw_px, rh_px), _ = cv2.minAreaRect(cnt)
            short_m = min(rw_px, rh_px) / max(1e-6, ppm)
            long_m = max(rw_px, rh_px) / max(1e-6, ppm)

            if long_m < 0.65:
                continue
            # Cars/vans have short dimension > 1.25m and chunky aspect ratio; stripes/arrows are slender
            if short_m > 1.15:
                continue

            # Simplify contour smoothly
            eps = max(0.7, 0.18 * ppm)
            approx = cv2.approxPolyDP(cnt, eps, True)
            if len(approx) < 3:
                continue

            coords = [
                (
                    float(pt[0][0]) / ppm_x - half_w,
                    half_d - float(pt[0][1]) / ppm_y,
                )
                for pt in approx
            ]
            try:
                poly = Polygon(coords)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if not poly.is_empty and poly.area >= 0.15:
                    polys.append(poly)
            except Exception:
                continue
        return polys

    white_polys = contours_to_filtered_polys(white_bin)
    yellow_polys = contours_to_filtered_polys(yellow_bin)

    return SatelliteRecoveredMarkings(
        white_polys=white_polys,
        yellow_polys=yellow_polys,
        source=sat.source,
    )


def refine_sidewalks_with_satellite(
    sat: SatelliteImageData,
    base_sidewalk_geom,
    carriageway_union,
    building_union=None,
    water_union=None,
    clip_box=None,
):
    """
    Refine OSM sidewalk polygons using high-resolution satellite imagery:
    - Samples paved concrete/sidewalk-block appearance within a 0..4.5m band outside
      the carriageway (excluding buildings, water, and carriageway).
    - Removes green/vegetated or dark unpaved false sidewalk zones and expands onto
      actual paved plaza/sidewalk strips visible in the imagery.
    - Applies morphological smoothing to eliminate jagged slivers and tiny fragments.
    """
    if sat is None or carriageway_union is None or carriageway_union.is_empty:
        return base_sidewalk_geom

    rgb = sat.rgb
    img_h, img_w = rgb.shape[:2]
    ppm_x = img_w / max(1e-6, sat.width_meters)
    ppm_y = img_h / max(1e-6, sat.depth_meters)
    ppm = (ppm_x + ppm_y) * 0.5
    half_w = sat.width_meters * 0.5
    half_d = sat.depth_meters * 0.5

    # 1. Define plausible sidewalk search band: 0..4.5m outside carriageway, minus road/buildings/water
    try:
        band = carriageway_union.buffer(4.5, cap_style=2, join_style=2, resolution=3)
        band = band.difference(carriageway_union)
        if base_sidewalk_geom is not None and not base_sidewalk_geom.is_empty:
            band = band.union(base_sidewalk_geom)
        if building_union is not None and not building_union.is_empty:
            band = band.difference(building_union)
        if water_union is not None and not water_union.is_empty:
            band = band.difference(water_union)
        if clip_box is not None:
            band = band.intersection(clip_box)
    except Exception:
        return base_sidewalk_geom

    band_mask = _rasterize_geom(band, img_w, img_h, sat.width_meters, sat.depth_meters)
    if cv2.countNonZero(band_mask) < 40:
        return base_sidewalk_geom

    # 2. Classify paved sidewalk pixels vs vegetation / dark shadow / unpaved ground
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    h_ch = hsv[:, :, 0]
    s_ch = hsv[:, :, 1]
    v_ch = hsv[:, :, 2]

    in_band = band_mask > 0
    # Green vegetation / trees (Hue 34..95 with moderate-high saturation)
    is_green = (h_ch >= 34) & (h_ch <= 95) & (s_ch >= 42)
    # Paved concrete / sidewalk blocks: low-to-medium saturation, mid-to-bright value, non-green
    is_paved = in_band & (~is_green) & (s_ch <= 95) & (v_ch >= 95)

    paved_mask = (is_paved.astype(np.uint8)) * 255

    # Combine with base OSM sidewalk (keep OSM sidewalk where it's not clearly vegetation,
    # and add satellite-verified paved sidewalk strips within the band)
    if base_sidewalk_geom is not None and not base_sidewalk_geom.is_empty:
        base_mask = _rasterize_geom(
            base_sidewalk_geom, img_w, img_h, sat.width_meters, sat.depth_meters
        )
        # Keep OSM sidewalk except dense green vegetation patches
        osm_clean = cv2.bitwise_and(
            base_mask, ((~is_green).astype(np.uint8)) * 255
        )
        combined = cv2.bitwise_or(osm_clean, paved_mask)
    else:
        combined = paved_mask

    # 3. Morphological closing (fill tree/car gaps along sidewalks) + opening (remove noise)
    close_r = max(2, int(round(0.85 * ppm)))
    open_r = max(1, int(round(0.55 * ppm)))
    k_close = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (close_r * 2 + 1, close_r * 2 + 1)
    )
    k_open = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (open_r * 2 + 1, open_r * 2 + 1)
    )
    combined = cv2.morphologyEx(combined, cv2.MORPH_CLOSE, k_close)
    combined = cv2.morphologyEx(combined, cv2.MORPH_OPEN, k_open)
    # Re-clip strictly inside the valid band
    combined = cv2.bitwise_and(combined, band_mask)

    # 4. Vectorize back to clean Shapely polygons (preserve holes via RETR_CCOMP)
    contours, hierarchy = cv2.findContours(
        combined, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
    )
    if not contours or hierarchy is None:
        return base_sidewalk_geom

    hier = hierarchy[0]
    eps = max(0.8, 0.35 * ppm)

    def cnt_to_ring(cnt) -> Optional[List[Tuple[float, float]]]:
        approx = cv2.approxPolyDP(cnt, eps, True)
        if len(approx) < 3:
            return None
        return [
            (
                float(pt[0][0]) / ppm_x - half_w,
                half_d - float(pt[0][1]) / ppm_y,
            )
            for pt in approx
        ]

    polys: List[Polygon] = []
    for idx, cnt in enumerate(contours):
        if hier[idx][3] != -1:
            continue  # Skip inner holes at top level
        outer = cnt_to_ring(cnt)
        if not outer:
            continue
        holes: List[List[Tuple[float, float]]] = []
        child = hier[idx][2]
        while child != -1:
            hr = cnt_to_ring(contours[child])
            if hr:
                holes.append(hr)
            child = hier[child][0]
        try:
            p = Polygon(outer, holes)
            if not p.is_valid:
                p = p.buffer(0)
            if not p.is_empty and p.area >= 4.0:
                polys.append(p)
        except Exception:
            continue

    if not polys:
        return base_sidewalk_geom

    from shapely.ops import unary_union

    try:
        refined = unary_union(polys)
        if carriageway_union is not None and not carriageway_union.is_empty:
            refined = refined.difference(carriageway_union)
        if building_union is not None and not building_union.is_empty:
            refined = refined.difference(building_union)
        if clip_box is not None:
            refined = refined.intersection(clip_box)
        # Clean sliver artifacts
        refined = refined.buffer(-0.25, join_style=2).buffer(0.25, join_style=2)
        refined = refined.simplify(0.25, preserve_topology=True)
        return refined
    except Exception:
        return base_sidewalk_geom
