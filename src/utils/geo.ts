import type { BoundingBox, Point2D } from '../types/site';

const EARTH_RADIUS = 6378137; // WGS84 meters
const DEG2RAD = Math.PI / 180;

export interface LocalProjection {
  centerLat: number;
  centerLng: number;
  metersPerDegLat: number;
  metersPerDegLng: number;
  widthMeters: number;
  depthMeters: number;
  project(lat: number, lng: number): Point2D;
}

/**
 * Equirectangular local tangent-plane projection centered on the bounding box.
 * X: East (+), West (-)
 * Z: South (+), North (-)  — matches Three.js Y-up right-handed coordinate system
 */
export function createLocalProjection(bbox: BoundingBox): LocalProjection {
  const centerLat = (bbox.north + bbox.south) / 2;
  const centerLng = (bbox.east + bbox.west) / 2;
  const latRad = centerLat * DEG2RAD;

  const metersPerDegLat = (Math.PI / 180) * EARTH_RADIUS;
  const metersPerDegLng = metersPerDegLat * Math.cos(latRad);

  const widthMeters = Math.abs(bbox.east - bbox.west) * metersPerDegLng;
  const depthMeters = Math.abs(bbox.north - bbox.south) * metersPerDegLat;

  return {
    centerLat,
    centerLng,
    metersPerDegLat,
    metersPerDegLng,
    widthMeters,
    depthMeters,
    project(lat: number, lng: number): Point2D {
      return {
        x: (lng - centerLng) * metersPerDegLng,
        z: -(lat - centerLat) * metersPerDegLat,
      };
    },
  };
}

export function getBBoxDimensions(bbox: BoundingBox): {
  widthMeters: number;
  depthMeters: number;
  areaSqm: number;
} {
  const proj = createLocalProjection(bbox);
  return {
    widthMeters: proj.widthMeters,
    depthMeters: proj.depthMeters,
    areaSqm: proj.widthMeters * proj.depthMeters,
  };
}

/**
 * Create a square bounding box centered at (lat, lng) with side length in meters.
 */
export function createBBoxFromCenter(
  lat: number,
  lng: number,
  sizeMeters: number
): BoundingBox {
  const half = sizeMeters / 2;
  const metersPerDegLat = (Math.PI / 180) * EARTH_RADIUS;
  const metersPerDegLng = metersPerDegLat * Math.cos(lat * DEG2RAD);
  const dLat = half / metersPerDegLat;
  const dLng = half / metersPerDegLng;
  return {
    south: lat - dLat,
    north: lat + dLat,
    west: lng - dLng,
    east: lng + dLng,
  };
}

/**
 * Signed area of a 2D polygon using shoelace formula (m^2).
 */
export function polygonArea2D(points: Point2D[]): number {
  if (points.length < 3) return 0;
  let sum = 0;
  for (let i = 0; i < points.length; i++) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    sum += a.x * b.z - b.x * a.z;
  }
  return Math.abs(sum) * 0.5;
}

/**
 * Compute approximate solar position (azimuth & elevation in radians)
 * for a given latitude, month (1..12), and local solar hour (0..24).
 */
export function computeSunPosition(
  latDeg: number,
  month: number,
  hour: number
): { altitude: number; azimuth: number; direction: [number, number, number] } {
  // Approximate day of year (15th of the month)
  const dayOfYear = Math.round((month - 0.5) * 30.44);
  // Solar declination
  const declination = -23.44 * DEG2RAD * Math.cos(((2 * Math.PI) / 365) * (dayOfYear + 10));
  const lat = latDeg * DEG2RAD;
  // Hour angle: 0 at 12:00, negative morning, positive afternoon
  const hourAngle = (hour - 12) * 15 * DEG2RAD;

  const sinAlt =
    Math.sin(lat) * Math.sin(declination) +
    Math.cos(lat) * Math.cos(declination) * Math.cos(hourAngle);
  const altitude = Math.asin(Math.max(-1, Math.min(1, sinAlt)));

  const cosAlt = Math.max(0.001, Math.cos(altitude));
  const cosAz =
    (Math.sin(declination) - Math.sin(lat) * Math.sin(altitude)) /
    (Math.cos(lat) * cosAlt);
  let azimuth = Math.acos(Math.max(-1, Math.min(1, cosAz)));
  if (hourAngle > 0) {
    azimuth = 2 * Math.PI - azimuth;
  }

  // Convert to Three.js world vector (+X East, +Y Up, +Z South, -Z North)
  // Azimuth 0 = North (-Z), PI/2 = East (+X), PI = South (+Z), 3PI/2 = West (-X)
  const clampedAlt = Math.max(0.06, altitude);
  const x = Math.cos(clampedAlt) * Math.sin(azimuth);
  const y = Math.sin(clampedAlt);
  const z = -Math.cos(clampedAlt) * Math.cos(azimuth);

  return { altitude, azimuth, direction: [x, y, z] };
}
