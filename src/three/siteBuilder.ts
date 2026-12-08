import * as THREE from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import type {
  AreaFeature,
  BuildingFeature,
  ModelSettings,
  Point2D,
  RoadFeature,
  SiteData,
  TerrainGrid,
  VisualTheme,
} from '../types/site';
import { sampleTerrainY } from '../services/elevation';

export interface ThemePalette {
  background: number;
  fog: number;
  terrain: number;
  base: number;
  building: number;
  buildingEdge: number;
  road: number;
  water: number;
  park: number;
  contour: number;
  ambientIntensity: number;
  sunColor: number;
  sunIntensity: number;
  hemiSky: number;
  hemiGround: number;
}

export const THEME_PALETTES: Record<VisualTheme, ThemePalette> = {
  architectural: {
    background: 0xeef1f5,
    fog: 0xeef1f5,
    terrain: 0xe4e8ee,
    base: 0x262c36,
    building: 0xfafbfc,
    buildingEdge: 0x9aa4b2,
    road: 0xc9d0da,
    water: 0x8ecae6,
    park: 0xc8dec2,
    contour: 0xadb7c4,
    ambientIntensity: 0.45,
    sunColor: 0xfff8eb,
    sunIntensity: 1.65,
    hemiSky: 0xffffff,
    hemiGround: 0xcbd5e1,
  },
  clay: {
    background: 0xf3ede4,
    fog: 0xf3ede4,
    terrain: 0xe4d6c2,
    base: 0x47382e,
    building: 0xf7f1e7,
    buildingEdge: 0xae977e,
    road: 0xd1bfa9,
    water: 0x8cb8bf,
    park: 0xb7c4a0,
    contour: 0xb7a28a,
    ambientIntensity: 0.48,
    sunColor: 0xfff2dc,
    sunIntensity: 1.6,
    hemiSky: 0xfff8ee,
    hemiGround: 0xcab8a1,
  },
  heatmap: {
    background: 0xedf0f5,
    fog: 0xedf0f5,
    terrain: 0xe2e6ed,
    base: 0x1e2430,
    building: 0xffffff,
    buildingEdge: 0x4b5563,
    road: 0xcbd2dc,
    water: 0x93c5fd,
    park: 0xd1e7d5,
    contour: 0x9ca3af,
    ambientIntensity: 0.55,
    sunColor: 0xffffff,
    sunIntensity: 1.35,
    hemiSky: 0xffffff,
    hemiGround: 0xd1d5db,
  },
  dark: {
    background: 0x0d121b,
    fog: 0x0d121b,
    terrain: 0x1a2232,
    base: 0x080c12,
    building: 0x334563,
    buildingEdge: 0x6c8ec4,
    road: 0x243046,
    water: 0x183a5a,
    park: 0x1d382d,
    contour: 0x344663,
    ambientIntensity: 0.55,
    sunColor: 0xdbeafe,
    sunIntensity: 1.5,
    hemiSky: 0x64748b,
    hemiGround: 0x0f172a,
  },
};

function heightToHeatmapColor(height: number, maxHeight: number): THREE.Color {
  const t = Math.max(0, Math.min(1, height / Math.max(25, maxHeight)));
  const color = new THREE.Color();
  // Blue-Teal (low) -> Mint -> Amber -> Coral Red (tall)
  if (t < 0.33) {
    const k = t / 0.33;
    color.setRGB(0.22 + 0.1 * k, 0.56 + 0.24 * k, 0.78 - 0.18 * k);
  } else if (t < 0.66) {
    const k = (t - 0.33) / 0.33;
    color.setRGB(0.32 + 0.64 * k, 0.8 - 0.1 * k, 0.6 - 0.42 * k);
  } else {
    const k = (t - 0.66) / 0.34;
    color.setRGB(0.96 - 0.08 * k, 0.7 - 0.46 * k, 0.18 + 0.06 * k);
  }
  return color;
}

function buildTerrainSurfaceGeometry(
  terrain: TerrainGrid,
  exaggeration: number
): THREE.BufferGeometry {
  const { cols, rows, widthMeters, depthMeters } = terrain;
  const positions = new Float32Array(cols * rows * 3);
  const indices: number[] = [];

  const halfW = widthMeters / 2;
  const halfD = depthMeters / 2;

  for (let r = 0; r < rows; r++) {
    const z = -halfD + (r / (rows - 1)) * depthMeters;
    for (let c = 0; c < cols; c++) {
      const x = -halfW + (c / (cols - 1)) * widthMeters;
      const elev = terrain.hasRealElevation
        ? (terrain.elevations[r * cols + c] - terrain.minElevation) * exaggeration
        : 0;
      const idx = (r * cols + c) * 3;
      positions[idx] = x;
      positions[idx + 1] = elev;
      positions[idx + 2] = z;
    }
  }

  for (let r = 0; r < rows - 1; r++) {
    for (let c = 0; c < cols - 1; c++) {
      const a = r * cols + c;
      const b = a + 1;
      const d = (r + 1) * cols + c;
      const e = d + 1;
      indices.push(a, d, b);
      indices.push(b, d, e);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

function buildBaseSkirtGeometry(
  terrain: TerrainGrid,
  exaggeration: number,
  baseThickness: number
): THREE.BufferGeometry {
  const { cols, rows, widthMeters, depthMeters } = terrain;
  const halfW = widthMeters / 2;
  const halfD = depthMeters / 2;
  const bottomY = -Math.max(2, baseThickness);

  const pos: number[] = [];

  const getPt = (r: number, c: number): [number, number, number] => {
    const x = -halfW + (c / (cols - 1)) * widthMeters;
    const z = -halfD + (r / (rows - 1)) * depthMeters;
    const y = terrain.hasRealElevation
      ? (terrain.elevations[r * cols + c] - terrain.minElevation) * exaggeration
      : 0;
    return [x, y, z];
  };

  const pushQuad = (
    a: [number, number, number],
    b: [number, number, number],
    c: [number, number, number],
    d: [number, number, number]
  ) => {
    // Two triangles: a-b-c and a-c-d
    pos.push(...a, ...b, ...c, ...a, ...c, ...d);
  };

  // North edge (r = 0, facing -Z)
  for (let c = 0; c < cols - 1; c++) {
    const p0 = getPt(0, c);
    const p1 = getPt(0, c + 1);
    pushQuad(p0, p1, [p1[0], bottomY, p1[2]], [p0[0], bottomY, p0[2]]);
  }
  // South edge (r = rows - 1, facing +Z)
  for (let c = 0; c < cols - 1; c++) {
    const p0 = getPt(rows - 1, c);
    const p1 = getPt(rows - 1, c + 1);
    pushQuad(p1, p0, [p0[0], bottomY, p0[2]], [p1[0], bottomY, p1[2]]);
  }
  // West edge (c = 0, facing -X)
  for (let r = 0; r < rows - 1; r++) {
    const p0 = getPt(r, 0);
    const p1 = getPt(r + 1, 0);
    pushQuad(p1, p0, [p0[0], bottomY, p0[2]], [p1[0], bottomY, p1[2]]);
  }
  // East edge (c = cols - 1, facing +X)
  for (let r = 0; r < rows - 1; r++) {
    const p0 = getPt(r, cols - 1);
    const p1 = getPt(r + 1, cols - 1);
    pushQuad(p0, p1, [p1[0], bottomY, p1[2]], [p0[0], bottomY, p0[2]]);
  }

  // Bottom cap (facing -Y)
  pushQuad(
    [-halfW, bottomY, -halfD],
    [halfW, bottomY, -halfD],
    [halfW, bottomY, halfD],
    [-halfW, bottomY, halfD]
  );

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.computeVertexNormals();
  return geo;
}

function buildContourLines(
  terrain: TerrainGrid,
  exaggeration: number,
  interval: number
): THREE.BufferGeometry | null {
  if (!terrain.hasRealElevation || exaggeration === 0 || interval <= 0) return null;
  const relief = (terrain.maxElevation - terrain.minElevation) * exaggeration;
  if (relief < interval) return null;

  const { cols, rows, widthMeters, depthMeters } = terrain;
  const halfW = widthMeters / 2;
  const halfD = depthMeters / 2;
  const segments: number[] = [];

  const getV = (r: number, c: number): [number, number, number] => {
    const x = -halfW + (c / (cols - 1)) * widthMeters;
    const z = -halfD + (r / (rows - 1)) * depthMeters;
    const y = (terrain.elevations[r * cols + c] - terrain.minElevation) * exaggeration;
    return [x, y, z];
  };

  const intersectEdge = (
    p1: [number, number, number],
    p2: [number, number, number],
    level: number
  ): [number, number, number] | null => {
    const d1 = p1[1] - level;
    const d2 = p2[1] - level;
    if ((d1 < 0 && d2 < 0) || (d1 > 0 && d2 > 0) || d1 === d2) return null;
    const t = d1 / (d1 - d2);
    return [
      p1[0] + (p2[0] - p1[0]) * t,
      level + 0.16,
      p1[2] + (p2[2] - p1[2]) * t,
    ];
  };

  const processTri = (
    a: [number, number, number],
    b: [number, number, number],
    c: [number, number, number]
  ) => {
    const minY = Math.min(a[1], b[1], c[1]);
    const maxY = Math.max(a[1], b[1], c[1]);
    const startLevel = Math.ceil(minY / interval) * interval;
    for (let lvl = startLevel; lvl <= maxY; lvl += interval) {
      if (lvl <= 0.01) continue;
      const pts: [number, number, number][] = [];
      const e1 = intersectEdge(a, b, lvl);
      const e2 = intersectEdge(b, c, lvl);
      const e3 = intersectEdge(c, a, lvl);
      if (e1) pts.push(e1);
      if (e2) pts.push(e2);
      if (e3) pts.push(e3);
      if (pts.length >= 2) {
        segments.push(...pts[0], ...pts[1]);
      }
    }
  };

  for (let r = 0; r < rows - 1; r++) {
    for (let c = 0; c < cols - 1; c++) {
      const a = getV(r, c);
      const b = getV(r, c + 1);
      const d = getV(r + 1, c);
      const e = getV(r + 1, c + 1);
      processTri(a, d, b);
      processTri(b, d, e);
    }
  }

  if (segments.length === 0) return null;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(segments, 3));
  return geo;
}

function isCentroidInBounds(pts: Point2D[], halfW: number, halfD: number): boolean {
  let sx = 0;
  let sz = 0;
  for (const p of pts) {
    sx += p.x;
    sz += p.z;
  }
  const cx = sx / pts.length;
  const cz = sz / pts.length;
  return Math.abs(cx) <= halfW && Math.abs(cz) <= halfD;
}

function buildBuildingsGroup(
  buildings: BuildingFeature[],
  terrain: TerrainGrid,
  settings: ModelSettings,
  palette: ThemePalette,
  maxBuildingHeight: number
): THREE.Group {
  const group = new THREE.Group();
  group.name = 'Buildings';

  const halfW = terrain.widthMeters / 2;
  const halfD = terrain.depthMeters / 2;
  const geometries: THREE.BufferGeometry[] = [];
  const edgePositions: number[] = [];

  for (const b of buildings) {
    if (b.outer.length < 3) continue;
    if (settings.clipToBounds && !isCentroidInBounds(b.outer, halfW, halfD)) {
      continue;
    }

    // Create 2D shape in (x, -z) so rotateX(-PI/2) maps to (x, y, z)
    const shape = new THREE.Shape();
    shape.moveTo(b.outer[0].x, -b.outer[0].z);
    for (let i = 1; i < b.outer.length; i++) {
      shape.lineTo(b.outer[i].x, -b.outer[i].z);
    }
    shape.closePath();

    for (const hole of b.holes) {
      if (hole.length < 3) continue;
      const holePath = new THREE.Path();
      holePath.moveTo(hole[0].x, -hole[0].z);
      for (let i = 1; i < hole.length; i++) {
        holePath.lineTo(hole[i].x, -hole[i].z);
      }
      holePath.closePath();
      shape.holes.push(holePath);
    }

    // Sample terrain elevation under footprint so buildings never float on slopes
    let minGround = Infinity;
    let maxGround = -Infinity;
    for (const p of b.outer) {
      const gy = sampleTerrainY(terrain, p.x, p.z, settings.terrainExaggeration);
      if (gy < minGround) minGround = gy;
      if (gy > maxGround) maxGround = gy;
    }
    if (!Number.isFinite(minGround)) {
      minGround = 0;
      maxGround = 0;
    }

    const foundationDepth = b.minHeight > 0 ? 0 : 2.5;
    const baseY = b.minHeight > 0 ? maxGround + b.minHeight : minGround - foundationDepth;
    const topY = maxGround + b.height;
    const extrudeDepth = Math.max(1.5, topY - baseY);

    let geo: THREE.BufferGeometry;
    try {
      geo = new THREE.ExtrudeGeometry(shape, {
        depth: extrudeDepth,
        bevelEnabled: false,
        steps: 1,
      });
    } catch {
      continue;
    }

    geo.rotateX(-Math.PI / 2);
    geo.translate(0, baseY, 0);

    // Strip UVs to ensure clean mergeGeometries compatibility
    if (geo.getAttribute('uv')) {
      geo.deleteAttribute('uv');
    }

    // Ensure non-indexed for uniform merging & crisp architectural shading
    const nonIndexed = geo.index ? geo.toNonIndexed() : geo;
    nonIndexed.computeVertexNormals();

    if (settings.theme === 'heatmap') {
      const col = heightToHeatmapColor(b.height, maxBuildingHeight);
      const count = nonIndexed.getAttribute('position').count;
      const colors = new Float32Array(count * 3);
      for (let i = 0; i < count; i++) {
        colors[i * 3] = col.r;
        colors[i * 3 + 1] = col.g;
        colors[i * 3 + 2] = col.b;
      }
      nonIndexed.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    }

    geometries.push(nonIndexed);

    if (settings.layers.buildingEdges) {
      const edges = new THREE.EdgesGeometry(nonIndexed, 32);
      const posAttr = edges.getAttribute('position');
      for (let i = 0; i < posAttr.count; i++) {
        edgePositions.push(posAttr.getX(i), posAttr.getY(i), posAttr.getZ(i));
      }
      edges.dispose();
    }

    if (nonIndexed !== geo) geo.dispose();
  }

  if (geometries.length > 0) {
    const merged = mergeGeometries(geometries, false);
    for (const g of geometries) g.dispose();

    if (merged) {
      const mat = new THREE.MeshStandardMaterial({
        color: settings.theme === 'heatmap' ? 0xffffff : palette.building,
        vertexColors: settings.theme === 'heatmap',
        roughness: settings.theme === 'dark' ? 0.55 : 0.78,
        metalness: settings.theme === 'dark' ? 0.18 : 0.04,
      });
      const mesh = new THREE.Mesh(merged, mat);
      mesh.name = 'BuildingsMesh';
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      group.add(mesh);
    }
  }

  if (settings.layers.buildingEdges && edgePositions.length > 0) {
    const edgeGeo = new THREE.BufferGeometry();
    edgeGeo.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(edgePositions, 3)
    );
    const edgeMat = new THREE.LineBasicMaterial({
      color: palette.buildingEdge,
      transparent: true,
      opacity: settings.theme === 'dark' ? 0.5 : 0.45,
    });
    const lines = new THREE.LineSegments(edgeGeo, edgeMat);
    lines.name = 'BuildingEdges';
    group.add(lines);
  }

  return group;
}

function buildRoadsMesh(
  roads: RoadFeature[],
  terrain: TerrainGrid,
  settings: ModelSettings,
  palette: ThemePalette
): THREE.Mesh | null {
  const halfW = terrain.widthMeters / 2;
  const halfD = terrain.depthMeters / 2;
  const positions: number[] = [];

  for (const road of roads) {
    const pts = road.points;
    if (pts.length < 2) continue;
    const hw = road.width * 0.5;

    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[i];
      const p1 = pts[i + 1];

      if (settings.clipToBounds) {
        const midX = (p0.x + p1.x) * 0.5;
        const midZ = (p0.z + p1.z) * 0.5;
        if (Math.abs(midX) > halfW + 10 || Math.abs(midZ) > halfD + 10) continue;
      }

      const dx = p1.x - p0.x;
      const dz = p1.z - p0.z;
      const len = Math.hypot(dx, dz);
      if (len < 0.2) continue;

      const nx = (-dz / len) * hw;
      const nz = (dx / len) * hw;

      const ax = p0.x + nx;
      const az = p0.z + nz;
      const bx = p0.x - nx;
      const bz = p0.z - nz;
      const cx = p1.x - nx;
      const cz = p1.z - nz;
      const dxp = p1.x + nx;
      const dzp = p1.z + nz;

      const offset = 0.26;
      const ay = sampleTerrainY(terrain, ax, az, settings.terrainExaggeration) + offset;
      const by = sampleTerrainY(terrain, bx, bz, settings.terrainExaggeration) + offset;
      const cy = sampleTerrainY(terrain, cx, cz, settings.terrainExaggeration) + offset;
      const dy = sampleTerrainY(terrain, dxp, dzp, settings.terrainExaggeration) + offset;

      positions.push(
        ax, ay, az,
        bx, by, bz,
        cx, cy, cz,
        ax, ay, az,
        cx, cy, cz,
        dxp, dy, dzp
      );
    }
  }

  if (positions.length === 0) return null;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.computeVertexNormals();

  const mat = new THREE.MeshStandardMaterial({
    color: palette.road,
    roughness: 0.9,
    metalness: 0.02,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.name = 'Roads';
  mesh.receiveShadow = true;
  return mesh;
}

function buildAreaLayerMesh(
  features: AreaFeature[],
  terrain: TerrainGrid,
  settings: ModelSettings,
  colorHex: number,
  yOffset: number,
  name: string,
  roughness: number
): THREE.Mesh | null {
  const halfW = terrain.widthMeters / 2;
  const halfD = terrain.depthMeters / 2;
  const geometries: THREE.BufferGeometry[] = [];

  for (const f of features) {
    if (f.outer.length < 3) continue;
    if (settings.clipToBounds && !isCentroidInBounds(f.outer, halfW + 20, halfD + 20)) {
      continue;
    }

    const shape = new THREE.Shape();
    shape.moveTo(f.outer[0].x, -f.outer[0].z);
    for (let i = 1; i < f.outer.length; i++) {
      shape.lineTo(f.outer[i].x, -f.outer[i].z);
    }
    shape.closePath();

    for (const hole of f.holes) {
      if (hole.length < 3) continue;
      const hp = new THREE.Path();
      hp.moveTo(hole[0].x, -hole[0].z);
      for (let i = 1; i < hole.length; i++) {
        hp.lineTo(hole[i].x, -hole[i].z);
      }
      hp.closePath();
      shape.holes.push(hp);
    }

    try {
      const geo = new THREE.ShapeGeometry(shape);
      geo.rotateX(-Math.PI / 2);
      if (geo.getAttribute('uv')) geo.deleteAttribute('uv');
      const nonIdx = geo.index ? geo.toNonIndexed() : geo;
      const pos = nonIdx.getAttribute('position');
      for (let i = 0; i < pos.count; i++) {
        const vx = pos.getX(i);
        const vz = pos.getZ(i);
        const vy = sampleTerrainY(terrain, vx, vz, settings.terrainExaggeration) + yOffset;
        pos.setY(i, vy);
      }
      nonIdx.computeVertexNormals();
      geometries.push(nonIdx);
      if (nonIdx !== geo) geo.dispose();
    } catch {
      continue;
    }
  }

  if (geometries.length === 0) return null;
  const merged = mergeGeometries(geometries, false);
  for (const g of geometries) g.dispose();
  if (!merged) return null;

  const mat = new THREE.MeshStandardMaterial({
    color: colorHex,
    roughness,
    metalness: name === 'Water' ? 0.15 : 0.02,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(merged, mat);
  mesh.name = name;
  mesh.receiveShadow = true;
  return mesh;
}

/**
 * Build the complete 3D architectural site model group from SiteData and ModelSettings.
 */
export function buildSiteModelGroup(
  siteData: SiteData,
  settings: ModelSettings
): THREE.Group {
  const root = new THREE.Group();
  root.name = 'SiteModel3D';
  const palette = THEME_PALETTES[settings.theme];

  // 1. Terrain surface
  if (settings.layers.terrain) {
    const terrainGeo = buildTerrainSurfaceGeometry(
      siteData.terrain,
      settings.terrainExaggeration
    );
    const terrainMat = new THREE.MeshStandardMaterial({
      color: palette.terrain,
      roughness: 0.92,
      metalness: 0.02,
    });
    const terrainMesh = new THREE.Mesh(terrainGeo, terrainMat);
    terrainMesh.name = 'Terrain';
    terrainMesh.receiveShadow = true;
    root.add(terrainMesh);
  }

  // 2. Solid architectural model base (plinth)
  if (settings.layers.base) {
    const baseGeo = buildBaseSkirtGeometry(
      siteData.terrain,
      settings.terrainExaggeration,
      settings.baseThickness
    );
    const baseMat = new THREE.MeshStandardMaterial({
      color: palette.base,
      roughness: 0.85,
      metalness: 0.08,
    });
    const baseMesh = new THREE.Mesh(baseGeo, baseMat);
    baseMesh.name = 'ModelBase';
    baseMesh.receiveShadow = true;
    root.add(baseMesh);
  }

  // 3. Topographic contours
  if (settings.layers.contours) {
    const contourGeo = buildContourLines(
      siteData.terrain,
      settings.terrainExaggeration,
      settings.contourInterval
    );
    if (contourGeo) {
      const contourMat = new THREE.LineBasicMaterial({
        color: palette.contour,
        transparent: true,
        opacity: 0.65,
      });
      const contours = new THREE.LineSegments(contourGeo, contourMat);
      contours.name = 'Contours';
      root.add(contours);
    }
  }

  // 4. Parks / Greenery
  if (settings.layers.parks && siteData.parks.length > 0) {
    const parksMesh = buildAreaLayerMesh(
      siteData.parks,
      siteData.terrain,
      settings,
      palette.park,
      0.14,
      'Parks',
      0.95
    );
    if (parksMesh) root.add(parksMesh);
  }

  // 5. Water bodies
  if (settings.layers.water && siteData.water.length > 0) {
    const waterMesh = buildAreaLayerMesh(
      siteData.water,
      siteData.terrain,
      settings,
      palette.water,
      0.2,
      'Water',
      0.35
    );
    if (waterMesh) root.add(waterMesh);
  }

  // 6. Roads
  if (settings.layers.roads && siteData.roads.length > 0) {
    const roadsMesh = buildRoadsMesh(
      siteData.roads,
      siteData.terrain,
      settings,
      palette
    );
    if (roadsMesh) root.add(roadsMesh);
  }

  // 7. Buildings
  if (settings.layers.buildings && siteData.buildings.length > 0) {
    const buildingsGroup = buildBuildingsGroup(
      siteData.buildings,
      siteData.terrain,
      settings,
      palette,
      siteData.metrics.maxBuildingHeight
    );
    root.add(buildingsGroup);
  }

  return root;
}

export function disposeObject3D(obj: THREE.Object3D): void {
  obj.traverse((child) => {
    if (child instanceof THREE.Mesh || child instanceof THREE.LineSegments) {
      child.geometry?.dispose();
      if (Array.isArray(child.material)) {
        child.material.forEach((m) => m.dispose());
      } else {
        child.material?.dispose();
      }
    }
  });
}
