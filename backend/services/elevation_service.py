from __future__ import annotations

import asyncio
import io
import math
from dataclasses import dataclass
from typing import List, Tuple
import httpx
import numpy as np
from PIL import Image

TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TILE_SIZE = 256


@dataclass
class TerrainGrid:
    cols: int
    rows: int
    width_meters: float
    depth_meters: float
    # Row 0 = south (-Y), Row rows-1 = north (+Y); Col 0 = west (-X), Col cols-1 = east (+X)
    elevations: np.ndarray  # shape (rows, cols)
    min_elevation: float
    max_elevation: float
    source: str

    def sample_z(self, x: float, y: float, exaggeration: float = 1.0) -> float:
        """Bilinear interpolation of relative elevation (meters above min_elevation)."""
        if self.source == "flat" or exaggeration == 0.0:
            return 0.0
        u = (x / max(1e-6, self.width_meters) + 0.5) * (self.cols - 1)
        v = (y / max(1e-6, self.depth_meters) + 0.5) * (self.rows - 1)

        cu = max(0.0, min(float(self.cols - 1), u))
        cv = max(0.0, min(float(self.rows - 1), v))

        c0 = int(cu)
        r0 = int(cv)
        c1 = min(self.cols - 1, c0 + 1)
        r1 = min(self.rows - 1, r0 + 1)

        fu = cu - c0
        fv = cv - r0

        e00 = float(self.elevations[r0, c0])
        e10 = float(self.elevations[r0, c1])
        e01 = float(self.elevations[r1, c0])
        e11 = float(self.elevations[r1, c1])

        bot = e00 * (1.0 - fu) + e10 * fu
        top = e01 * (1.0 - fu) + e11 * fu
        elev = bot * (1.0 - fv) + top * fv
        return (elev - self.min_elevation) * exaggeration


def _lng_to_tile_x(lng: float, zoom: int) -> float:
    return ((lng + 180.0) / 360.0) * (2 ** zoom)


def _lat_to_tile_y(lat: float, zoom: int) -> float:
    rad = math.radians(lat)
    return (
        (1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) / 2.0
    ) * (2 ** zoom)


async def _fetch_terrarium_grid(
    south: float,
    west: float,
    north: float,
    east: float,
    rows: int,
    cols: int,
) -> np.ndarray:
    """
    Fetch high-resolution elevation grid from AWS Mapzen Terrarium 30m DEM tiles.
    Decodes RGB -> meters via (R * 256 + G + B / 256) - 32768 with bilinear sampling + 3x3 smoothing.
    """
    max_span = max(abs(east - west), abs(north - south))
    zoom = 14
    if max_span > 0.04:
        zoom = 13
    if max_span > 0.12:
        zoom = 12

    min_tx = int(math.floor(_lng_to_tile_x(west, zoom)))
    max_tx = int(math.floor(_lng_to_tile_x(east, zoom)))
    min_ty = int(math.floor(_lat_to_tile_y(north, zoom)))
    max_ty = int(math.floor(_lat_to_tile_y(south, zoom)))

    tiles_x = max_tx - min_tx + 1
    tiles_y = max_ty - min_ty + 1

    async with httpx.AsyncClient(timeout=15.0) as client:
        async def download_tile(tx: int, ty: int) -> Tuple[int, int, np.ndarray]:
            url = TERRARIUM_URL.format(z=zoom, x=tx, y=ty)
            resp = await client.get(url)
            resp.raise_for_status()
            img = Image.open(io.BytesIO(resp.content)).convert("RGB")
            arr = np.asarray(img, dtype=np.float64)
            elev = (arr[:, :, 0] * 256.0 + arr[:, :, 1] + arr[:, :, 2] / 256.0) - 32768.0
            return (tx, ty, elev)

        tasks = [
            download_tile(tx, ty)
            for ty in range(min_ty, max_ty + 1)
            for tx in range(min_tx, max_tx + 1)
        ]
        results = await asyncio.gather(*tasks)

    mosaic = np.zeros((tiles_y * TILE_SIZE, tiles_x * TILE_SIZE), dtype=np.float64)
    for tx, ty, elev in results:
        dx = (tx - min_tx) * TILE_SIZE
        dy = (ty - min_ty) * TILE_SIZE
        mosaic[dy : dy + TILE_SIZE, dx : dx + TILE_SIZE] = elev

    mh, mw = mosaic.shape
    lats = np.linspace(south, north, rows)  # Row 0 = south, Row -1 = north
    lngs = np.linspace(west, east, cols)    # Col 0 = west, Col -1 = east

    grid = np.zeros((rows, cols), dtype=np.float64)
    for r, lat in enumerate(lats):
        py = (_lat_to_tile_y(float(lat), zoom) - min_ty) * TILE_SIZE
        py = max(0.0, min(float(mh - 1), py))
        y0 = int(py)
        y1 = min(mh - 1, y0 + 1)
        fy = py - y0

        for c, lng in enumerate(lngs):
            px = (_lng_to_tile_x(float(lng), zoom) - min_tx) * TILE_SIZE
            px = max(0.0, min(float(mw - 1), px))
            x0 = int(px)
            x1 = min(mw - 1, x0 + 1)
            fx = px - x0

            v00 = mosaic[y0, x0]
            v10 = mosaic[y0, x1]
            v01 = mosaic[y1, x0]
            v11 = mosaic[y1, x1]
            grid[r, c] = (v00 * (1 - fx) + v10 * fx) * (1 - fy) + (
                v01 * (1 - fx) + v11 * fx
            ) * fy

    # Light 3x3 Gaussian-like smoothing to remove 30m DEM stair-stepping
    padded = np.pad(grid, 1, mode="edge")
    smoothed = (
        4.0 * padded[1:-1, 1:-1]
        + 2.0 * (padded[:-2, 1:-1] + padded[2:, 1:-1] + padded[1:-1, :-2] + padded[1:-1, 2:])
        + 1.0 * (padded[:-2, :-2] + padded[:-2, 2:] + padded[2:, :-2] + padded[2:, 2:])
    ) / 16.0
    return smoothed


async def _fetch_open_elevation(points: List[Tuple[float, float]]) -> List[float]:
    payload = {
        "locations": [{"latitude": lat, "longitude": lng} for lat, lng in points]
    }
    async with httpx.AsyncClient(timeout=18.0) as client:
        resp = await client.post(
            "https://api.open-elevation.com/api/v1/lookup",
            json=payload,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if len(results) != len(points):
            raise ValueError("Open-Elevation returned mismatched point count")
        return [float(item.get("elevation", 0.0)) for item in results]


async def _fetch_open_meteo_elevation(points: List[Tuple[float, float]]) -> List[float]:
    elevations: List[float] = []
    async with httpx.AsyncClient(timeout=15.0) as client:
        for i in range(0, len(points), 100):
            batch = points[i : i + 100]
            lats = ",".join(f"{p[0]:.6f}" for p in batch)
            lngs = ",".join(f"{p[1]:.6f}" for p in batch)
            resp = await client.get(
                "https://api.open-meteo.com/v1/elevation",
                params={"latitude": lats, "longitude": lngs},
            )
            resp.raise_for_status()
            vals = resp.json().get("elevation", [])
            if len(vals) != len(batch):
                raise ValueError("Open-Meteo returned mismatched point count")
            elevations.extend(float(v) for v in vals)
    return elevations


async def fetch_elevation_grid(
    south: float,
    west: float,
    north: float,
    east: float,
    width_meters: float,
    depth_meters: float,
    resolution: int = 48,
    high_res_dem: bool = True,
) -> TerrainGrid:
    """
    Fetch terrain elevation grid.
    - high_res_dem=True: AWS Terrarium 30m DEM (up to 64x64 grid), falls back to Open-Elevation / Open-Meteo.
    - high_res_dem=False: Open-Elevation API (12x12 grid).
    """
    if high_res_dem:
        rows = max(12, min(64, resolution))
        cols = rows
        try:
            grid = await _fetch_terrarium_grid(south, west, north, east, rows, cols)
            return TerrainGrid(
                cols=cols,
                rows=rows,
                width_meters=width_meters,
                depth_meters=depth_meters,
                elevations=grid,
                min_elevation=float(np.min(grid)),
                max_elevation=float(np.max(grid)),
                source=f"AWS Terrarium DEM ({rows}×{cols})",
            )
        except Exception:
            pass

    # Fallback / standard Open-Elevation
    rows = max(6, min(14, resolution))
    cols = rows
    lats = np.linspace(south, north, rows)
    lngs = np.linspace(west, east, cols)
    points = [(float(lat), float(lng)) for lat in lats for lng in lngs]

    source = f"Open-Elevation API ({rows}×{cols})"
    try:
        values = await _fetch_open_elevation(points)
    except Exception:
        try:
            values = await _fetch_open_meteo_elevation(points)
            source = f"Open-Meteo Elevation ({rows}×{cols})"
        except Exception:
            values = [0.0] * len(points)
            source = "flat"

    grid = np.array(values, dtype=np.float64).reshape((rows, cols))
    return TerrainGrid(
        cols=cols,
        rows=rows,
        width_meters=width_meters,
        depth_meters=depth_meters,
        elevations=grid,
        min_elevation=float(np.min(grid)),
        max_elevation=float(np.max(grid)),
        source=source,
    )


def apply_terrain_mode(
    terrain: TerrainGrid,
    mode: str = "natural",
    flatten_slope_deg: float = 6.0,
) -> TerrainGrid:
    """
    Post-process terrain elevation grid:
    - 'natural': Keep original DEM elevations.
    - 'flat': Flatten entire site to 0m.
    - 'smart_flat': Gradient soft-thresholding + 2D Poisson reconstruction.
      Gentle urban slopes (<= flatten_slope_deg) become perfectly flat,
      while steep slopes (mountains, riverbanks, cliffs) are preserved smoothly.
    """
    if mode == "natural" or terrain.source == "flat":
        return terrain

    if mode == "flat":
        zeros = np.zeros_like(terrain.elevations, dtype=np.float64)
        return TerrainGrid(
            cols=terrain.cols,
            rows=terrain.rows,
            width_meters=terrain.width_meters,
            depth_meters=terrain.depth_meters,
            elevations=zeros,
            min_elevation=0.0,
            max_elevation=0.0,
            source="완전 평지 (Flat)",
        )

    if mode == "smart_flat":
        z = terrain.elevations.astype(np.float64)
        rows, cols = z.shape
        dx = terrain.width_meters / max(1, cols - 1)
        dy = terrain.depth_meters / max(1, rows - 1)
        slope_thresh = math.tan(math.radians(flatten_slope_deg))

        # Forward differences on grid edges
        gx = (z[:, 1:] - z[:, :-1]) / max(1e-6, dx)  # shape (rows, cols-1)
        gy = (z[1:, :] - z[:-1, :]) / max(1e-6, dy)  # shape (rows-1, cols)

        # Estimate local slope magnitude at each edge using neighborhood
        gx_mag = np.abs(gx)
        gy_mag = np.abs(gy)

        # Soft-threshold gradients: slopes below threshold vanish to 0 (flat urban areas),
        # steep slopes (mountains / rivers / coasts) retain excess gradient smoothly.
        gx_filt = np.sign(gx) * np.maximum(0.0, gx_mag - slope_thresh)
        gy_filt = np.sign(gy) * np.maximum(0.0, gy_mag - slope_thresh)

        # If no edge exceeds the steep-slope threshold, the entire site is urban-flat
        if float(np.max(np.abs(gx_filt))) < 1e-6 and float(np.max(np.abs(gy_filt))) < 1e-6:
            med = float(np.median(z))
            flat_z = np.full_like(z, med)
            return TerrainGrid(
                cols=cols,
                rows=rows,
                width_meters=terrain.width_meters,
                depth_meters=terrain.depth_meters,
                elevations=flat_z,
                min_elevation=med,
                max_elevation=med,
                source=f"{terrain.source} · 도심 평탄화(≤{flatten_slope_deg:.0f}°)",
            )

        # Divergence of filtered gradient field (in grid-index units)
        # Reconstruct Z' minimizing ||∇Z' - (gx_filt, gy_filt)||^2 with Neumann boundary conditions
        fx = gx_filt * dx  # delta-z across x edges
        fy = gy_filt * dy  # delta-z across y edges

        div = np.zeros_like(z)
        div[:, :-1] -= fx
        div[:, 1:] += fx
        div[:-1, :] -= fy
        div[1:, :] += fy

        # Degree matrix (number of neighbors per cell: 2 at corners, 3 on edges, 4 interior)
        deg = np.full_like(z, 4.0)
        deg[0, :] -= 1.0
        deg[-1, :] -= 1.0
        deg[:, 0] -= 1.0
        deg[:, -1] -= 1.0

        # Fast vectorized Red-Black SOR solver (converges in ~180 iterations, <10ms for 48x48)
        u = z - float(np.median(z))
        omega = 1.65
        rr, cc = np.indices((rows, cols))
        red = (rr + cc) % 2 == 0
        black = ~red

        for _ in range(220):
            for mask in (red, black):
                nb = np.zeros_like(u)
                nb[1:, :] += u[:-1, :]
                nb[:-1, :] += u[1:, :]
                nb[:, 1:] += u[:, :-1]
                nb[:, :-1] += u[:, 1:]
                target = (nb + div) / deg
                u[mask] = (1.0 - omega) * u[mask] + omega * target[mask]

        # Snap tiny residual ripples (< 0.25m from the flat urban median) to exact 0
        u_med = float(np.median(u))
        u = u - u_med
        u = np.where(np.abs(u) < 0.25, 0.0, np.sign(u) * (np.abs(u) - 0.25))

        # Shift back near original median elevation for accurate metric display
        reconstructed = u + float(np.median(z))
        return TerrainGrid(
            cols=cols,
            rows=rows,
            width_meters=terrain.width_meters,
            depth_meters=terrain.depth_meters,
            elevations=reconstructed,
            min_elevation=float(np.min(reconstructed)),
            max_elevation=float(np.max(reconstructed)),
            source=f"{terrain.source} · 도심 평탄화(≤{flatten_slope_deg:.0f}°)",
        )

    return terrain
