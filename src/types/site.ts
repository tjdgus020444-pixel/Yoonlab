export interface BoundingBox {
  south: number;
  west: number;
  north: number;
  east: number;
}

export interface Point2D {
  x: number; // meters, East positive
  z: number; // meters, South positive (Three.js right-handed Y-up)
}

export interface BuildingFeature {
  id: string;
  outer: Point2D[];
  holes: Point2D[][];
  height: number; // meters
  minHeight: number; // meters
  levels?: number;
  name?: string;
  buildingType?: string;
  footprintArea: number; // m^2
}

export interface RoadFeature {
  id: string;
  points: Point2D[];
  highwayType: string;
  width: number; // meters
  name?: string;
}

export interface AreaFeature {
  id: string;
  outer: Point2D[];
  holes: Point2D[][];
  kind: 'water' | 'park';
  name?: string;
}

export interface TerrainGrid {
  cols: number;
  rows: number;
  widthMeters: number;
  depthMeters: number;
  /** Row-major elevations in meters, length = cols * rows. Row 0 = north, Row rows-1 = south */
  elevations: Float32Array;
  minElevation: number;
  maxElevation: number;
  hasRealElevation: boolean;
}

export interface SiteMetrics {
  widthMeters: number;
  depthMeters: number;
  areaSqm: number;
  buildingCount: number;
  roadCount: number;
  avgBuildingHeight: number;
  maxBuildingHeight: number;
  totalFootprintArea: number;
  buildingCoverageRatio: number; // 0..100 %
  minElevation: number;
  maxElevation: number;
  elevationRelief: number;
}

export interface SiteData {
  bbox: BoundingBox;
  centerLat: number;
  centerLng: number;
  widthMeters: number;
  depthMeters: number;
  terrain: TerrainGrid;
  buildings: BuildingFeature[];
  roads: RoadFeature[];
  water: AreaFeature[];
  parks: AreaFeature[];
  metrics: SiteMetrics;
  fetchedAt: string;
}

export type VisualTheme = 'architectural' | 'clay' | 'heatmap' | 'dark';

export interface LayerVisibility {
  terrain: boolean;
  base: boolean;
  buildings: boolean;
  roads: boolean;
  water: boolean;
  parks: boolean;
  contours: boolean;
  buildingEdges: boolean;
}

export interface ModelSettings {
  theme: VisualTheme;
  layers: LayerVisibility;
  terrainExaggeration: number; // 0 to 4
  baseThickness: number; // meters
  defaultBuildingHeight: number; // meters (used when height missing)
  contourInterval: number; // meters
  sunMonth: number; // 1..12
  sunHour: number; // 5..20 (decimal hour)
  enableShadows: boolean;
  clipToBounds: boolean;
}

export interface GeocodeResult {
  displayName: string;
  lat: number;
  lng: number;
}
