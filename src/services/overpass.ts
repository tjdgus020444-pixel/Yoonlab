import type {
  AreaFeature,
  BoundingBox,
  BuildingFeature,
  Point2D,
  RoadFeature,
} from '../types/site';
import { createLocalProjection, polygonArea2D } from '../utils/geo';

const OVERPASS_ENDPOINTS = [
  'https://overpass-api.de/api/interpreter',
  'https://overpass.kumi.systems/api/interpreter',
  'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
];

interface OsmNode {
  type: 'node';
  id: number;
  lat: number;
  lon: number;
}

interface OsmWay {
  type: 'way';
  id: number;
  nodes: number[];
  tags?: Record<string, string>;
}

interface OsmRelationMember {
  type: 'node' | 'way' | 'relation';
  ref: number;
  role: string;
}

interface OsmRelation {
  type: 'relation';
  id: number;
  members: OsmRelationMember[];
  tags?: Record<string, string>;
}

type OsmElement = OsmNode | OsmWay | OsmRelation;

interface OverpassResponse {
  elements: OsmElement[];
}

export interface ParsedOsmSite {
  buildings: BuildingFeature[];
  roads: RoadFeature[];
  water: AreaFeature[];
  parks: AreaFeature[];
}

function parseLengthMeters(raw?: string): number | undefined {
  if (!raw) return undefined;
  const cleaned = raw.trim().toLowerCase();
  const match = cleaned.match(/^([0-9]+(?:\.[0-9]+)?)\s*(m|meter|meters|ft|feet|')?$/);
  if (!match) return undefined;
  const val = parseFloat(match[1]);
  if (Number.isNaN(val) || val <= 0) return undefined;
  const unit = match[2];
  if (unit === 'ft' || unit === 'feet' || unit === "'") {
    return val * 0.3048;
  }
  return val;
}

function inferBuildingHeight(
  tags: Record<string, string> | undefined,
  defaultHeight: number
): { height: number; minHeight: number; levels?: number } {
  if (!tags) return { height: defaultHeight, minHeight: 0 };

  const minHeight = parseLengthMeters(tags['min_height']) ?? 0;
  const directHeight = parseLengthMeters(tags['height']);
  const levelsRaw = tags['building:levels'] ? parseFloat(tags['building:levels']) : NaN;
  const roofLevelsRaw = tags['roof:levels'] ? parseFloat(tags['roof:levels']) : 0;
  const levels = !Number.isNaN(levelsRaw) && levelsRaw > 0 ? levelsRaw : undefined;

  if (directHeight !== undefined) {
    return { height: Math.max(2.5, directHeight), minHeight, levels };
  }

  if (levels !== undefined) {
    const floorHeight = tags['building'] === 'industrial' || tags['building'] === 'warehouse' ? 4.5 : 3.3;
    const roofH = !Number.isNaN(roofLevelsRaw) && roofLevelsRaw > 0 ? roofLevelsRaw * 2.5 : 0;
    return { height: Math.max(3, levels * floorHeight + roofH), minHeight, levels };
  }

  // Infer reasonable height by building type when OSM tags omit height/levels
  const bType = (tags['building'] || '').toLowerCase();
  const typeHeights: Record<string, number> = {
    apartments: 24,
    residential: 12,
    house: 6.5,
    detached: 6.5,
    semidetached_house: 6.5,
    terrace: 7.5,
    commercial: 16,
    office: 22,
    retail: 8,
    school: 12,
    university: 16,
    hospital: 20,
    hotel: 24,
    industrial: 9,
    warehouse: 8,
    garage: 3.5,
    garages: 3.5,
    shed: 3,
    greenhouse: 3.5,
    roof: 4,
    church: 14,
    cathedral: 22,
    train_station: 14,
    public: 14,
    civic: 15,
  };

  return {
    height: typeHeights[bType] ?? defaultHeight,
    minHeight,
    levels,
  };
}

function getRoadWidth(highway: string): number {
  const widths: Record<string, number> = {
    motorway: 16,
    trunk: 14,
    primary: 11,
    secondary: 9,
    tertiary: 7.5,
    residential: 5.5,
    unclassified: 5,
    living_street: 4.5,
    service: 3.8,
    pedestrian: 3.5,
    footway: 2.0,
    cycleway: 2.2,
    path: 1.8,
    track: 3.0,
    motorway_link: 8,
    trunk_link: 7,
    primary_link: 6.5,
    secondary_link: 6,
  };
  return widths[highway] ?? 4.5;
}

/**
 * Stitch multiple open OSM ways from a multipolygon relation into closed rings.
 */
function stitchWayRings(wayNodeLists: number[][]): number[][] {
  const rings: number[][] = [];
  const open: number[][] = [];

  for (const nodes of wayNodeLists) {
    if (nodes.length < 2) continue;
    if (nodes[0] === nodes[nodes.length - 1] && nodes.length >= 4) {
      rings.push(nodes.slice(0, -1));
    } else {
      open.push([...nodes]);
    }
  }

  while (open.length > 0) {
    const current = open.shift()!;
    let extended = true;
    while (extended && current[0] !== current[current.length - 1]) {
      extended = false;
      const tail = current[current.length - 1];
      for (let i = 0; i < open.length; i++) {
        const candidate = open[i];
        if (candidate[0] === tail) {
          current.push(...candidate.slice(1));
          open.splice(i, 1);
          extended = true;
          break;
        } else if (candidate[candidate.length - 1] === tail) {
          current.push(...candidate.slice(0, -1).reverse());
          open.splice(i, 1);
          extended = true;
          break;
        }
      }
    }
    if (current.length >= 3) {
      if (current[0] === current[current.length - 1]) {
        current.pop();
      }
      if (current.length >= 3) rings.push(current);
    }
  }

  return rings;
}

export async function fetchOsmSiteData(
  bbox: BoundingBox,
  defaultBuildingHeight = 10,
  onStatus?: (msg: string) => void
): Promise<ParsedOsmSite> {
  const b = `${bbox.south.toFixed(6)},${bbox.west.toFixed(6)},${bbox.north.toFixed(
    6
  )},${bbox.east.toFixed(6)}`;

  const query = `
[out:json][timeout:35];
(
  way["building"](${b});
  relation["building"](${b});
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street|service|pedestrian|footway|cycleway|motorway_link|trunk_link|primary_link|secondary_link)$"](${b});
  way["natural"="water"](${b});
  relation["natural"="water"](${b});
  way["waterway"="riverbank"](${b});
  way["leisure"="park"](${b});
  relation["leisure"="park"](${b});
  way["landuse"~"^(forest|grass|recreation_ground|meadow|village_green)$"](${b});
  way["natural"~"^(wood|grassland)$"](${b});
);
out body;
>;
out skel qt;
`.trim();

  let data: OverpassResponse | null = null;
  let lastError: Error | null = null;

  for (let i = 0; i < OVERPASS_ENDPOINTS.length; i++) {
    const endpoint = OVERPASS_ENDPOINTS[i];
    try {
      onStatus?.(
        i === 0
          ? 'OpenStreetMap 건물·도로·수계 데이터 요청 중...'
          : `대체 Overpass 서버(${i + 1})로 재시도 중...`
      );
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        },
        body: `data=${encodeURIComponent(query)}`,
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status} (${endpoint})`);
      }
      data = (await res.json()) as OverpassResponse;
      break;
    } catch (err) {
      lastError = err instanceof Error ? err : new Error(String(err));
    }
  }

  if (!data) {
    throw new Error(
      `OSM Overpass 데이터를 가져오지 못했습니다. 잠시 후 다시 시도하거나 영역을 조금 줄여주세요. (${lastError?.message ?? ''})`
    );
  }

  onStatus?.('공간 지오메트리 파싱 및 투영 중...');

  const proj = createLocalProjection(bbox);
  const nodeMap = new Map<number, Point2D>();
  const wayMap = new Map<number, OsmWay>();
  const relations: OsmRelation[] = [];

  for (const el of data.elements) {
    if (el.type === 'node') {
      nodeMap.set(el.id, proj.project(el.lat, el.lon));
    } else if (el.type === 'way') {
      wayMap.set(el.id, el);
    } else if (el.type === 'relation') {
      relations.push(el);
    }
  }

  const resolveRing = (nodeIds: number[]): Point2D[] => {
    const pts: Point2D[] = [];
    for (const id of nodeIds) {
      const p = nodeMap.get(id);
      if (p) pts.push(p);
    }
    // Remove duplicate closing point
    if (
      pts.length > 2 &&
      pts[0].x === pts[pts.length - 1].x &&
      pts[0].z === pts[pts.length - 1].z
    ) {
      pts.pop();
    }
    return pts;
  };

  const buildings: BuildingFeature[] = [];
  const roads: RoadFeature[] = [];
  const water: AreaFeature[] = [];
  const parks: AreaFeature[] = [];

  const consumedWayIds = new Set<number>();

  // 1. Process relations (multipolygon buildings, water, parks)
  for (const rel of relations) {
    const tags = rel.tags || {};
    const isBuilding = Boolean(tags['building']);
    const isWater = tags['natural'] === 'water' || tags['waterway'] === 'riverbank';
    const isPark = tags['leisure'] === 'park';

    if (!isBuilding && !isWater && !isPark) continue;

    const outerNodeLists: number[][] = [];
    const innerNodeLists: number[][] = [];

    for (const m of rel.members) {
      if (m.type !== 'way') continue;
      const w = wayMap.get(m.ref);
      if (!w) continue;
      if (m.role === 'inner') {
        innerNodeLists.push(w.nodes);
        consumedWayIds.add(w.id);
      } else {
        outerNodeLists.push(w.nodes);
        consumedWayIds.add(w.id);
      }
    }

    const outerRings = stitchWayRings(outerNodeLists)
      .map(resolveRing)
      .filter((r) => r.length >= 3);
    const innerRings = stitchWayRings(innerNodeLists)
      .map(resolveRing)
      .filter((r) => r.length >= 3);

    for (let idx = 0; idx < outerRings.length; idx++) {
      const outer = outerRings[idx];
      const holes = idx === 0 ? innerRings : [];
      if (isBuilding) {
        const { height, minHeight, levels } = inferBuildingHeight(
          tags,
          defaultBuildingHeight
        );
        buildings.push({
          id: `rel-${rel.id}-${idx}`,
          outer,
          holes,
          height,
          minHeight,
          levels,
          name: tags['name'],
          buildingType: tags['building'],
          footprintArea: polygonArea2D(outer),
        });
      } else if (isWater) {
        water.push({
          id: `rel-water-${rel.id}-${idx}`,
          outer,
          holes,
          kind: 'water',
          name: tags['name'],
        });
      } else if (isPark) {
        parks.push({
          id: `rel-park-${rel.id}-${idx}`,
          outer,
          holes,
          kind: 'park',
          name: tags['name'],
        });
      }
    }
  }

  // 2. Process standalone ways
  for (const way of wayMap.values()) {
    const tags = way.tags;
    if (!tags) continue;

    if (tags['building'] && !consumedWayIds.has(way.id)) {
      const ring = resolveRing(way.nodes);
      if (ring.length >= 3) {
        const { height, minHeight, levels } = inferBuildingHeight(
          tags,
          defaultBuildingHeight
        );
        buildings.push({
          id: `way-${way.id}`,
          outer: ring,
          holes: [],
          height,
          minHeight,
          levels,
          name: tags['name'],
          buildingType: tags['building'],
          footprintArea: polygonArea2D(ring),
        });
      }
      continue;
    }

    if (tags['highway']) {
      const pts: Point2D[] = [];
      for (const nid of way.nodes) {
        const p = nodeMap.get(nid);
        if (p) pts.push(p);
      }
      if (pts.length >= 2) {
        roads.push({
          id: `road-${way.id}`,
          points: pts,
          highwayType: tags['highway'],
          width: getRoadWidth(tags['highway']),
          name: tags['name'],
        });
      }
      continue;
    }

    if (
      (tags['natural'] === 'water' || tags['waterway'] === 'riverbank') &&
      !consumedWayIds.has(way.id)
    ) {
      const ring = resolveRing(way.nodes);
      if (ring.length >= 3) {
        water.push({
          id: `water-${way.id}`,
          outer: ring,
          holes: [],
          kind: 'water',
          name: tags['name'],
        });
      }
      continue;
    }

    const isParkWay =
      tags['leisure'] === 'park' ||
      ['forest', 'grass', 'recreation_ground', 'meadow', 'village_green'].includes(
        tags['landuse'] || ''
      ) ||
      ['wood', 'grassland'].includes(tags['natural'] || '');

    if (isParkWay && !consumedWayIds.has(way.id)) {
      const ring = resolveRing(way.nodes);
      if (ring.length >= 3) {
        parks.push({
          id: `park-${way.id}`,
          outer: ring,
          holes: [],
          kind: 'park',
          name: tags['name'],
        });
      }
    }
  }

  return { buildings, roads, water, parks };
}
