import type { BoundingBox, TerrainGrid } from '../types/site';
import { createLocalProjection } from '../utils/geo';

const TILE_SIZE = 256;
const TERRARIUM_URL = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium';

function lngToTileXFloat(lng: number, zoom: number): number {
  return ((lng + 180) / 360) * Math.pow(2, zoom);
}

function latToTileYFloat(lat: number, zoom: number): number {
  const latRad = (lat * Math.PI) / 180;
  return (
    ((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) *
    Math.pow(2, zoom)
  );
}

function loadTileImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`타일 로드 실패: ${url}`));
    img.src = url;
  });
}

function decodeTerrariumPixel(r: number, g: number, b: number): number {
  return r * 256 + g + b / 256 - 32768;
}

/**
 * Fetch real-world elevation grid from AWS Mapzen Terrarium tiles (no API key required).
 * Falls back to a flat 0m grid if tiles fail to load.
 */
export async function fetchTerrainGrid(
  bbox: BoundingBox,
  resolution = 64
): Promise<TerrainGrid> {
  const proj = createLocalProjection(bbox);
  const cols = resolution;
  const rows = resolution;
  const elevations = new Float32Array(cols * rows);

  // Pick zoom level so we fetch at most ~9 tiles
  const maxSpanDeg = Math.max(
    Math.abs(bbox.east - bbox.west),
    Math.abs(bbox.north - bbox.south)
  );
  let zoom = 14;
  if (maxSpanDeg > 0.04) zoom = 13;
  if (maxSpanDeg > 0.1) zoom = 12;
  if (maxSpanDeg > 0.25) zoom = 11;

  const minTileX = Math.floor(lngToTileXFloat(bbox.west, zoom));
  const maxTileX = Math.floor(lngToTileXFloat(bbox.east, zoom));
  const minTileY = Math.floor(latToTileYFloat(bbox.north, zoom));
  const maxTileY = Math.floor(latToTileYFloat(bbox.south, zoom));

  const tilesX = maxTileX - minTileX + 1;
  const tilesY = maxTileY - minTileY + 1;

  try {
    const canvas = document.createElement('canvas');
    canvas.width = tilesX * TILE_SIZE;
    canvas.height = tilesY * TILE_SIZE;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx) throw new Error('Canvas 2D context unavailable');

    const tilePromises: Promise<void>[] = [];
    for (let ty = minTileY; ty <= maxTileY; ty++) {
      for (let tx = minTileX; tx <= maxTileX; tx++) {
        const url = `${TERRARIUM_URL}/${zoom}/${tx}/${ty}.png`;
        const dx = (tx - minTileX) * TILE_SIZE;
        const dy = (ty - minTileY) * TILE_SIZE;
        tilePromises.push(
          loadTileImage(url).then((img) => {
            ctx.drawImage(img, dx, dy);
          })
        );
      }
    }

    await Promise.all(tilePromises);
    const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const pixels = imgData.data;
    const cw = canvas.width;
    const ch = canvas.height;

    const sampleCanvasElev = (px: number, py: number): number => {
      const cx = Math.max(0, Math.min(cw - 1, px));
      const cy = Math.max(0, Math.min(ch - 1, py));
      const x0 = Math.floor(cx);
      const y0 = Math.floor(cy);
      const x1 = Math.min(cw - 1, x0 + 1);
      const y1 = Math.min(ch - 1, y0 + 1);
      const fx = cx - x0;
      const fy = cy - y0;

      const at = (x: number, y: number) => {
        const idx = (y * cw + x) * 4;
        return decodeTerrariumPixel(pixels[idx], pixels[idx + 1], pixels[idx + 2]);
      };

      const v00 = at(x0, y0);
      const v10 = at(x1, y0);
      const v01 = at(x0, y1);
      const v11 = at(x1, y1);
      const top = v00 * (1 - fx) + v10 * fx;
      const bot = v01 * (1 - fx) + v11 * fx;
      return top * (1 - fy) + bot * fy;
    };

    for (let r = 0; r < rows; r++) {
      const v = r / (rows - 1); // 0 = north, 1 = south
      const lat = bbox.north - v * (bbox.north - bbox.south);
      const tileYf = latToTileYFloat(lat, zoom);
      const py = (tileYf - minTileY) * TILE_SIZE;

      for (let c = 0; c < cols; c++) {
        const u = c / (cols - 1); // 0 = west, 1 = east
        const lng = bbox.west + u * (bbox.east - bbox.west);
        const tileXf = lngToTileXFloat(lng, zoom);
        const px = (tileXf - minTileX) * TILE_SIZE;

        elevations[r * cols + c] = sampleCanvasElev(px, py);
      }
    }

    // Light 3x3 smoothing pass to soften 30m DEM stair-stepping
    const smoothed = new Float32Array(elevations.length);
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        let sum = 0;
        let weight = 0;
        for (let dr = -1; dr <= 1; dr++) {
          for (let dc = -1; dc <= 1; dc++) {
            const nr = r + dr;
            const nc = c + dc;
            if (nr >= 0 && nr < rows && nc >= 0 && nc < cols) {
              const w = dr === 0 && dc === 0 ? 4 : dr === 0 || dc === 0 ? 2 : 1;
              sum += elevations[nr * cols + nc] * w;
              weight += w;
            }
          }
        }
        smoothed[r * cols + c] = sum / weight;
      }
    }

    let minElev = Infinity;
    let maxElev = -Infinity;
    for (let i = 0; i < smoothed.length; i++) {
      const e = smoothed[i];
      if (e < minElev) minElev = e;
      if (e > maxElev) maxElev = e;
    }

    return {
      cols,
      rows,
      widthMeters: proj.widthMeters,
      depthMeters: proj.depthMeters,
      elevations: smoothed,
      minElevation: minElev,
      maxElevation: maxElev,
      hasRealElevation: true,
    };
  } catch (err) {
    console.warn('DEM 타일 로드 실패, 평탄 지형으로 대체합니다:', err);
    return {
      cols,
      rows,
      widthMeters: proj.widthMeters,
      depthMeters: proj.depthMeters,
      elevations,
      minElevation: 0,
      maxElevation: 0,
      hasRealElevation: false,
    };
  }
}

/**
 * Sample relative terrain height (in meters above minElevation, scaled by exaggeration)
 * at local world coordinates (x, z).
 */
export function sampleTerrainY(
  terrain: TerrainGrid,
  x: number,
  z: number,
  exaggeration: number
): number {
  if (!terrain.hasRealElevation || exaggeration === 0) return 0;

  const u = (x / terrain.widthMeters + 0.5) * (terrain.cols - 1);
  const v = (z / terrain.depthMeters + 0.5) * (terrain.rows - 1);

  const cu = Math.max(0, Math.min(terrain.cols - 1, u));
  const cv = Math.max(0, Math.min(terrain.rows - 1, v));

  const c0 = Math.floor(cu);
  const r0 = Math.floor(cv);
  const c1 = Math.min(terrain.cols - 1, c0 + 1);
  const r1 = Math.min(terrain.rows - 1, r0 + 1);

  const fu = cu - c0;
  const fv = cv - r0;

  const e00 = terrain.elevations[r0 * terrain.cols + c0];
  const e10 = terrain.elevations[r0 * terrain.cols + c1];
  const e01 = terrain.elevations[r1 * terrain.cols + c0];
  const e11 = terrain.elevations[r1 * terrain.cols + c1];

  const top = e00 * (1 - fu) + e10 * fu;
  const bot = e01 * (1 - fu) + e11 * fu;
  const elev = top * (1 - fv) + bot * fv;

  return (elev - terrain.minElevation) * exaggeration;
}
