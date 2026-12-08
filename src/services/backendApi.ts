import type { BoundingBox } from '../types/site';

export interface UsageBreakdownItem {
  category: string;
  label: string;
  count: number;
  total_area_sqm: number;
  ratio_percent: number;
}

export interface SampleBuildingItem {
  id: string;
  name: string;
  usage: string;
  height: number;
  levels?: number | null;
  area_sqm: number;
}

export interface PreviewMeshLayer {
  positions: number[];
}

export interface PreviewMeshPayload {
  terrain: PreviewMeshLayer;
  base: PreviewMeshLayer;
  buildings: PreviewMeshLayer;
  roads: PreviewMeshLayer;
  sidewalks?: PreviewMeshLayer;
  curbs?: PreviewMeshLayer;
  crosswalks?: PreviewMeshLayer;
  centerlines?: PreviewMeshLayer;
  road_markings?: PreviewMeshLayer;
  water?: PreviewMeshLayer;
  sea?: PreviewMeshLayer;
  greenery: PreviewMeshLayer;
  railways_bridges?: PreviewMeshLayer;
  contours?: PreviewMeshLayer;
  parcels?: PreviewMeshLayer;
}

export interface SiteAnalysisResponse {
  site_id: string;
  center_lat: number;
  center_lng: number;
  width_meters: number;
  depth_meters: number;
  site_area_sqm: number;
  building_count: number;
  total_footprint_sqm: number;
  building_coverage_ratio: number;
  avg_building_height: number;
  max_building_height: number;
  road_count: number;
  crosswalk_count: number;
  hdmap_mark_count?: number;
  satellite_recovered_count?: number;
  satellite_source?: string;
  water_count: number;
  greenery_count: number;
  parcel_count: number;
  contour_count: number;
  min_elevation: number;
  max_elevation: number;
  elevation_relief: number;
  elevation_source: string;
  usage_breakdown: UsageBreakdownItem[];
  sample_buildings: SampleBuildingItem[];
  preview_mesh?: PreviewMeshPayload | null;
}

export type TerrainMode = 'natural' | 'smart_flat' | 'flat';

export interface AnalyzeParams {
  bbox: BoundingBox;
  terrainExaggeration: number;
  defaultBuildingHeight: number;
  gridResolution: number;
  baseThickness: number;
  contourInterval: number;
  clipToBounds: boolean;
  highResDem: boolean;
  terrainMode: TerrainMode;
  flattenSlopeDeg: number;
  includeParcels: boolean;
  includeRoadDetails: boolean;
  satelliteMarkingRecovery: boolean;
  vworldKey?: string;
}

export interface RhinoSendResponse {
  success: boolean;
  mode: string;
  file_path: string;
  message: string;
}

export async function analyzeSiteBackend(
  params: AnalyzeParams
): Promise<SiteAnalysisResponse> {
  const res = await fetch('/api/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      south: params.bbox.south,
      west: params.bbox.west,
      north: params.bbox.north,
      east: params.bbox.east,
      terrain_exaggeration: params.terrainExaggeration,
      default_building_height: params.defaultBuildingHeight,
      grid_resolution: params.gridResolution,
      base_thickness: params.baseThickness,
      contour_interval: params.contourInterval,
      clip_to_bounds: params.clipToBounds,
      high_res_dem: params.highResDem,
      terrain_mode: params.terrainMode,
      flatten_slope_deg: params.flattenSlopeDeg,
      include_parcels: params.includeParcels,
      include_road_details: params.includeRoadDetails,
      satellite_marking_recovery: params.satelliteMarkingRecovery,
      vworld_key: params.vworldKey || undefined,
    }),
  });

  if (!res.ok) {
    let detail = `서버 오류 (${res.status})`;
    try {
      const err = await res.json();
      if (err.detail) detail = err.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await res.json()) as SiteAnalysisResponse;
}

export function getExportUrl(
  siteId: string,
  format: '3dm' | 'obj' | 'dxf'
): string {
  return `/api/export/${encodeURIComponent(siteId)}/${format}`;
}

export async function sendToRhinoBackend(
  siteId: string,
  format: '3dm' | 'obj' | 'dxf' = '3dm'
): Promise<RhinoSendResponse> {
  const res = await fetch('/api/send-to-rhino', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ site_id: siteId, format }),
  });

  if (!res.ok) {
    let detail = `Rhino 전송 실패 (${res.status})`;
    try {
      const err = await res.json();
      if (err.detail) detail = err.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await res.json()) as RhinoSendResponse;
}
