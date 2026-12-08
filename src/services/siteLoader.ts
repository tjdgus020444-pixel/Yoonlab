import type { BoundingBox, SiteData, SiteMetrics } from '../types/site';
import { createLocalProjection } from '../utils/geo';
import { fetchTerrainGrid } from './elevation';
import { fetchOsmSiteData } from './overpass';

export async function loadSiteData(
  bbox: BoundingBox,
  defaultBuildingHeight: number,
  onStatus?: (msg: string) => void
): Promise<SiteData> {
  const proj = createLocalProjection(bbox);

  onStatus?.('지형 고도(DEM) 및 OpenStreetMap 데이터 동시 로드 중...');

  const [terrain, osm] = await Promise.all([
    fetchTerrainGrid(bbox, 64),
    fetchOsmSiteData(bbox, defaultBuildingHeight, onStatus),
  ]);

  const areaSqm = proj.widthMeters * proj.depthMeters;
  let totalHeight = 0;
  let maxBuildingHeight = 0;
  let totalFootprintArea = 0;

  for (const b of osm.buildings) {
    totalHeight += b.height;
    if (b.height > maxBuildingHeight) maxBuildingHeight = b.height;
    totalFootprintArea += b.footprintArea;
  }

  const buildingCount = osm.buildings.length;
  const avgBuildingHeight = buildingCount > 0 ? totalHeight / buildingCount : 0;
  const buildingCoverageRatio =
    areaSqm > 0 ? Math.min(100, (totalFootprintArea / areaSqm) * 100) : 0;

  const metrics: SiteMetrics = {
    widthMeters: proj.widthMeters,
    depthMeters: proj.depthMeters,
    areaSqm,
    buildingCount,
    roadCount: osm.roads.length,
    avgBuildingHeight,
    maxBuildingHeight,
    totalFootprintArea,
    buildingCoverageRatio,
    minElevation: terrain.minElevation,
    maxElevation: terrain.maxElevation,
    elevationRelief: terrain.maxElevation - terrain.minElevation,
  };

  return {
    bbox,
    centerLat: proj.centerLat,
    centerLng: proj.centerLng,
    widthMeters: proj.widthMeters,
    depthMeters: proj.depthMeters,
    terrain,
    buildings: osm.buildings,
    roads: osm.roads,
    water: osm.water,
    parks: osm.parks,
    metrics,
    fetchedAt: new Date().toLocaleTimeString('ko-KR'),
  };
}
