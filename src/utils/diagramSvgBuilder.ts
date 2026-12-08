export interface DiagramBuilding {
  d: string;
  h: number;
  flr: number;
  yr: number;
  u: string;
}

export interface DiagramZone {
  d: string;
  c: string;
  label: string;
}

export interface DiagramRoad {
  d: string;
  w: number;
  t?: number;
}

export interface BinnedPath {
  b: number;
  d: string;
}

export interface TransitPoint {
  x: number;
  y: number;
  k: 'subway' | 'bus';
  nm: string;
}

export interface WindSlice {
  deg: number;
  freq: number;
  spd: number;
}

export interface DiagramResponse {
  center_lat: number;
  center_lng: number;
  radius_meters: number;
  building_count: number;
  zoning_count: number;
  aerial_data_url: string;
  buildings: DiagramBuilding[];
  zoning: DiagramZone[];
  roads: DiagramRoad[];
  district_plan?: string;
  facilities_park?: string;
  facilities_public?: string;
  parks?: string;
  rivers?: string;
  transit?: TransitPoint[];
  cadastral?: string;
  parcel_infra?: string;
  parcel_sizes?: BinnedPath[];
  trees?: [number, number, number][];
  wind_rose?: WindSlice[];
  relief?: number;
  zmin?: number;
  zmax?: number;
  topo_bands?: BinnedPath[];
  contours?: string;
  slope_cells?: BinnedPath[];
  aspect_cells?: BinnedPath[];
  sun_two_hr_pct?: number;
  sun_cells?: BinnedPath[];
  svf_cells?: BinnedPath[];
  viewshed_cells?: BinnedPath[];
  kde_cells?: BinnedPath[];
  blocks?: string;
  choice_lines?: BinnedPath[];
  enclosure_lines?: BinnedPath[];
  walk_lines?: BinnedPath[];
  source?: string;
  detected_layers?: string[];
}

export type CardId =
  | 'aerial'
  | 'buildings'
  | 'usage'
  | 'age'
  | 'height'
  | 'highrise'
  | 'lowrise'
  | 'zoning'
  | 'district_plan'
  | 'facilities'
  | 'blocks'
  | 'roads'
  | 'choice'
  | 'enclosure'
  | 'parks_water'
  | 'transit'
  | 'walkshed'
  | 'topography'
  | 'slope'
  | 'aspect'
  | 'cadastral'
  | 'parcel_size'
  | 'sunlight'
  | 'svf'
  | 'viewshed'
  | 'trees'
  | 'wind_rose'
  | 'density';

export type PanelCategory =
  | 'all'
  | 'law'
  | 'urban'
  | 'status'
  | 'access'
  | 'terrain'
  | 'perf'
  | 'aerial_density';

export interface PanelMeta {
  id: CardId;
  num: string;
  ko: string;
  en: string;
  cat: Exclude<PanelCategory, 'all'>;
  swatch: string;
  canDownloadSvg: boolean;
  legend?: Array<{ color: string; label: string }>;
}

export const USAGE_COLORS: Record<string, { color: string; label: string }> = {
  residential: { color: '#f6b97c', label: '주거' },
  commercial: { color: '#ef6c8e', label: '상업·근린' },
  office: { color: '#7aa6e8', label: '업무' },
  public: { color: '#6ec5a0', label: '교육·공공' },
  industrial: { color: '#a78bfa', label: '산업·물류' },
  other: { color: '#cbd5e1', label: '기타' },
};

const AGE_COLORS = ['#7f1d1d', '#b43e21', '#d96b38', '#ea9b6e', '#f5c7a9', '#fce5d4'];
const HEIGHT_COLORS = ['#dbeafe', '#93c5fd', '#3b82f6', '#1d4ed8', '#1e3a8a'];
const TOPO_COLORS = ['#f7fee7', '#d9f99d', '#a3e635', '#65a30d', '#3f6212', '#1a2e05'];
const SLOPE_COLORS = ['#f0fdf4', '#bbf7d0', '#fde047', '#fb923c', '#dc2626'];
const ASPECT_COLORS = ['#3b82f6', '#06b6d4', '#10b981', '#84cc16', '#f59e0b', '#f97316', '#ef4444', '#8b5cf6'];
const PARCEL_SIZE_COLORS = ['#fef3c7', '#fcd34d', '#f59e0b', '#d97706', '#92400e'];
const SUN_COLORS = ['#1e3a8a', '#3b82f6', '#93c5fd', '#fde047', '#f59e0b'];
const SVF_COLORS = ['#1e1b4b', '#312e81', '#4f46e5', '#60a5fa', '#bae6fd'];
const VIEWSHED_COLORS = ['#0f766e', '#14b8a6', '#5eead4', '#ccfbf1'];
const KDE_COLORS = ['#fef2f2', '#fecaca', '#f87171', '#dc2626', '#7f1d1d'];
const CHOICE_COLORS = ['#cbd5e1', '#94a3b8', '#f59e0b', '#ea580c', '#b91c1c'];
const ENCLOSURE_COLORS = ['#bae6fd', '#60a5fa', '#6366f1', '#9333ea', '#581c87'];
const WALK_COLORS = ['#059669', '#34d399', '#a7f3d0'];

export const ZONING_COLORS: Record<string, { color: string; label: string }> = {
  res: { color: '#f4a9be', label: '주거지역' },
  res_semi: { color: '#f08aa8', label: '준주거지역' },
  com: { color: '#f69374', label: '상업지역' },
  ind: { color: '#c4b5fd', label: '공업지역' },
  green: { color: '#f6e394', label: '녹지지역' },
  mgmt: { color: '#d9e5b4', label: '관리지역' },
  agri: { color: '#c5e1a5', label: '농림지역' },
  nat: { color: '#a7d7c5', label: '자연환경보전' },
  other: { color: '#e5e7eb', label: '기타' },
};

export const ALL_28_PANELS: PanelMeta[] = [
  { id: 'aerial', num: '01', ko: '항공사진', en: 'AERIAL', cat: 'aerial_density', swatch: '#4b5563', canDownloadSvg: false },
  { id: 'buildings', num: '02', ko: '건물', en: 'BUILDINGS', cat: 'urban', swatch: '#111111', canDownloadSvg: true },
  { id: 'usage', num: '03', ko: '건축물 용도', en: 'BUILDING USE', cat: 'status', swatch: '#ef6c8e', canDownloadSvg: true, legend: Object.values(USAGE_COLORS) },
  {
    id: 'age', num: '04', ko: '준공 연대', en: 'BUILDING AGE', cat: 'status', swatch: '#d96b38', canDownloadSvg: true,
    legend: [
      { color: AGE_COLORS[0], label: '~1979' }, { color: AGE_COLORS[1], label: '1980s' },
      { color: AGE_COLORS[2], label: '1990s' }, { color: AGE_COLORS[3], label: '2000s' },
      { color: AGE_COLORS[4], label: '2010s' }, { color: AGE_COLORS[5], label: '2020s+' },
    ],
  },
  {
    id: 'height', num: '05', ko: '건축물 높이', en: 'BUILDING HEIGHT', cat: 'status', swatch: '#3b82f6', canDownloadSvg: true,
    legend: [
      { color: HEIGHT_COLORS[0], label: '~6m' }, { color: HEIGHT_COLORS[1], label: '6~12m' },
      { color: HEIGHT_COLORS[2], label: '12~20m' }, { color: HEIGHT_COLORS[3], label: '20~33m' },
      { color: HEIGHT_COLORS[4], label: '33m+' },
    ],
  },
  { id: 'highrise', num: '06', ko: '고층', en: 'HIGH-RISE', cat: 'status', swatch: '#e11d74', canDownloadSvg: true },
  { id: 'lowrise', num: '07', ko: '저층', en: 'LOW-RISE', cat: 'status', swatch: '#9333ea', canDownloadSvg: true },
  { id: 'zoning', num: '08', ko: '용도지역', en: 'ZONING', cat: 'law', swatch: '#f4a9be', canDownloadSvg: true, legend: Object.values(ZONING_COLORS).slice(0, 6) },
  {
    id: 'district_plan', num: '09', ko: '지구단위계획', en: 'DISTRICT PLAN', cat: 'law', swatch: '#6366f1', canDownloadSvg: true,
    legend: [{ color: '#818cf8', label: '지구단위계획구역' }, { color: '#d1d5db', label: '기존 건물' }],
  },
  {
    id: 'facilities', num: '10', ko: '도시계획시설', en: 'URBAN FACILITIES', cat: 'law', swatch: '#10b981', canDownloadSvg: true,
    legend: [{ color: '#34d399', label: '공간·공원시설' }, { color: '#60a5fa', label: '공공·문화·교육' }],
  },
  { id: 'blocks', num: '11', ko: '가구(街區)', en: 'URBAN BLOCKS', cat: 'urban', swatch: '#64748b', canDownloadSvg: true },
  {
    id: 'roads', num: '12', ko: '도로', en: 'ROADS', cat: 'urban', swatch: '#334155', canDownloadSvg: true,
    legend: [
      { color: '#111827', label: '주간선(대로)' }, { color: '#475569', label: '보조간선(로)' },
      { color: '#94a3b8', label: '생활도로' }, { color: '#cbd5e1', label: '이면도로(길)' },
    ],
  },
  {
    id: 'choice', num: '13', ko: '선택도', en: 'CHOICE (SYNTAX)', cat: 'urban', swatch: '#ea580c', canDownloadSvg: true,
    legend: [
      { color: CHOICE_COLORS[4], label: '최상위 통행축' }, { color: CHOICE_COLORS[2], label: '중간 통행축' },
      { color: CHOICE_COLORS[0], label: '이면/저통행' },
    ],
  },
  {
    id: 'enclosure', num: '14', ko: '가로 위요감', en: 'ENCLOSURE (D/H)', cat: 'urban', swatch: '#7c3aed', canDownloadSvg: true,
    legend: [
      { color: ENCLOSURE_COLORS[4], label: 'D/H < 0.5 (강한 위요)' },
      { color: ENCLOSURE_COLORS[2], label: 'D/H 1.0~1.8' },
      { color: ENCLOSURE_COLORS[0], label: 'D/H > 3.0 (개방)' },
    ],
  },
  {
    id: 'parks_water', num: '15', ko: '공원·녹지·하천', en: 'PARKS & WATER', cat: 'access', swatch: '#22c55e', canDownloadSvg: true,
    legend: [{ color: '#6ee7b7', label: '공원·녹지·임야' }, { color: '#60a5fa', label: '하천·수계' }],
  },
  {
    id: 'transit', num: '16', ko: '지하철·버스', en: 'TRANSIT', cat: 'access', swatch: '#0284c7', canDownloadSvg: true,
    legend: [{ color: '#dc2626', label: '지하철역' }, { color: '#0284c7', label: '버스정류장' }],
  },
  {
    id: 'walkshed', num: '17', ko: '도보권', en: 'WALKSHED', cat: 'access', swatch: '#059669', canDownloadSvg: true,
    legend: [
      { color: WALK_COLORS[0], label: '도보 5분 (400m)' },
      { color: WALK_COLORS[1], label: '도보 10분 (800m)' },
      { color: WALK_COLORS[2], label: '도보 15분 (1.2km)' },
    ],
  },
  {
    id: 'topography', num: '18', ko: '지형·등고선', en: 'TOPOGRAPHY', cat: 'terrain', swatch: '#65a30d', canDownloadSvg: true,
    legend: [{ color: TOPO_COLORS[0], label: '저지대' }, { color: TOPO_COLORS[2], label: '중간' }, { color: TOPO_COLORS[5], label: '고지대' }],
  },
  {
    id: 'slope', num: '19', ko: '경사도', en: 'SLOPE', cat: 'terrain', swatch: '#f97316', canDownloadSvg: true,
    legend: [
      { color: SLOPE_COLORS[0], label: '0~5° (평지)' }, { color: SLOPE_COLORS[1], label: '5~10°' },
      { color: SLOPE_COLORS[2], label: '10~15°' }, { color: SLOPE_COLORS[3], label: '15~20°' },
      { color: SLOPE_COLORS[4], label: '20°+ (급경사)' },
    ],
  },
  {
    id: 'aspect', num: '20', ko: '경사 방향', en: 'ASPECT', cat: 'terrain', swatch: '#06b6d4', canDownloadSvg: true,
    legend: [
      { color: ASPECT_COLORS[0], label: 'N 북' }, { color: ASPECT_COLORS[2], label: 'E 동' },
      { color: ASPECT_COLORS[4], label: 'S 남' }, { color: ASPECT_COLORS[6], label: 'W 서' },
    ],
  },
  { id: 'cadastral', num: '21', ko: '지적', en: 'CADASTRAL', cat: 'terrain', swatch: '#94a3b8', canDownloadSvg: true },
  {
    id: 'parcel_size', num: '22', ko: '필지 규모', en: 'PARCEL SIZE', cat: 'terrain', swatch: '#d97706', canDownloadSvg: true,
    legend: [
      { color: PARCEL_SIZE_COLORS[0], label: '~150m²' }, { color: PARCEL_SIZE_COLORS[1], label: '150~330m²' },
      { color: PARCEL_SIZE_COLORS[2], label: '330~660m²' }, { color: PARCEL_SIZE_COLORS[3], label: '660~1500m²' },
      { color: PARCEL_SIZE_COLORS[4], label: '1500m²+' },
    ],
  },
  {
    id: 'sunlight', num: '23', ko: '일조시간', en: 'SUNLIGHT (동지)', cat: 'perf', swatch: '#f59e0b', canDownloadSvg: true,
    legend: [
      { color: SUN_COLORS[0], label: '< 1시간' }, { color: SUN_COLORS[1], label: '1~2시간' },
      { color: SUN_COLORS[2], label: '2~4시간' }, { color: SUN_COLORS[3], label: '4~6시간' },
      { color: SUN_COLORS[4], label: '6시간+' },
    ],
  },
  {
    id: 'svf', num: '24', ko: '개방감', en: 'SKY VIEW FACTOR', cat: 'perf', swatch: '#4f46e5', canDownloadSvg: true,
    legend: [
      { color: SVF_COLORS[0], label: '0~20% (폐쇄)' }, { color: SVF_COLORS[2], label: '40~60%' },
      { color: SVF_COLORS[4], label: '80~100% (개방)' },
    ],
  },
  {
    id: 'viewshed', num: '25', ko: '높이별 가시권', en: 'VIEWSHED', cat: 'perf', swatch: '#0d9488', canDownloadSvg: true,
    legend: [
      { color: VIEWSHED_COLORS[0], label: '10m부터 가시' }, { color: VIEWSHED_COLORS[1], label: '20m부터 가시' },
      { color: VIEWSHED_COLORS[2], label: '35m부터 가시' }, { color: VIEWSHED_COLORS[3], label: '50m부터 가시' },
    ],
  },
  {
    id: 'trees', num: '26', ko: '수목', en: 'TREE CANOPY', cat: 'perf', swatch: '#15803d', canDownloadSvg: true,
    legend: [{ color: '#16a34a', label: '위성 검출 수관(ExG)' }],
  },
  { id: 'wind_rose', num: '27', ko: '바람장미', en: 'WIND ROSE', cat: 'perf', swatch: '#0284c7', canDownloadSvg: true },
  {
    id: 'density', num: '28', ko: '밀도', en: 'DENSITY (KDE)', cat: 'aerial_density', swatch: '#dc2626', canDownloadSvg: true,
    legend: [{ color: KDE_COLORS[1], label: '저밀' }, { color: KDE_COLORS[2], label: '중밀' }, { color: KDE_COLORS[4], label: '고밀(연면적)' }],
  },
];

function getAgeColor(yr: number): string {
  if (!yr) return '#e5e7eb';
  if (yr < 1980) return AGE_COLORS[0];
  if (yr < 1990) return AGE_COLORS[1];
  if (yr < 2000) return AGE_COLORS[2];
  if (yr < 2010) return AGE_COLORS[3];
  if (yr < 2020) return AGE_COLORS[4];
  return AGE_COLORS[5];
}

function getHeightColor(h: number): string {
  if (h <= 6) return HEIGHT_COLORS[0];
  if (h <= 12) return HEIGHT_COLORS[1];
  if (h <= 20) return HEIGHT_COLORS[2];
  if (h <= 33) return HEIGHT_COLORS[3];
  return HEIGHT_COLORS[4];
}

export function buildPanelSvg(
  cardId: CardId,
  data: DiagramResponse | null,
  highRiseM: number,
  lowRiseM: number
): string {
  if (!data) return '';
  const clipId = `clip_${cardId}`;
  const pin = `<circle cx="500" cy="500" r="5.5" fill="#dc2626" stroke="#ffffff" stroke-width="2" />`;
  const allBldgD = data.buildings.map((b) => b.d).join(' ');

  const parts: string[] = [
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000" style="width:100%;height:100%;display:block;">`,
    `  <defs><clipPath id="${clipId}"><circle cx="500" cy="500" r="470" /></clipPath></defs>`,
    `  <rect width="1000" height="1000" fill="#ffffff" />`,
    `  <circle cx="500" cy="500" r="470" fill="#fafafa" />`,
    `  <g clip-path="url(#${clipId})">`,
  ];

  const addBinned = (bins: BinnedPath[] | undefined, palette: string[], opacity = 1.0) => {
    if (!bins) return;
    for (const item of bins) {
      const col = palette[Math.min(palette.length - 1, Math.max(0, item.b))];
      parts.push(`    <path d="${item.d}" fill="${col}" fill-opacity="${opacity}" fill-rule="nonzero" />`);
    }
  };

  switch (cardId) {
    case 'aerial':
      if (data.aerial_data_url) {
        parts.push(
          `    <image href="${data.aerial_data_url}" x="30" y="30" width="940" height="940" preserveAspectRatio="xMidYMid slice" />`,
          `    <line x1="500" y1="30" x2="500" y2="970" stroke="#ffffff" stroke-opacity="0.35" stroke-width="1" />`,
          `    <line x1="30" y1="500" x2="970" y2="500" stroke="#ffffff" stroke-opacity="0.35" stroke-width="1" />`
        );
      }
      parts.push(`    ${pin}`);
      break;

    case 'buildings':
      parts.push(`    <path d="${allBldgD}" fill="#111111" fill-rule="nonzero" />`, `    ${pin}`);
      break;

    case 'usage': {
      const groups: Record<string, string[]> = {};
      for (const b of data.buildings) {
        const col = (USAGE_COLORS[b.u] ?? USAGE_COLORS.other).color;
        (groups[col] ||= []).push(b.d);
      }
      for (const [col, ds] of Object.entries(groups)) {
        parts.push(`    <path d="${ds.join(' ')}" fill="${col}" fill-rule="nonzero" />`);
      }
      parts.push(`    ${pin}`);
      break;
    }

    case 'age': {
      const groups: Record<string, string[]> = {};
      for (const b of data.buildings) {
        const col = getAgeColor(b.yr);
        (groups[col] ||= []).push(b.d);
      }
      for (const [col, ds] of Object.entries(groups)) {
        parts.push(`    <path d="${ds.join(' ')}" fill="${col}" fill-rule="nonzero" />`);
      }
      parts.push(`    ${pin}`);
      break;
    }

    case 'height': {
      const groups: Record<string, string[]> = {};
      for (const b of data.buildings) {
        const col = getHeightColor(b.h);
        (groups[col] ||= []).push(b.d);
      }
      for (const [col, ds] of Object.entries(groups)) {
        parts.push(`    <path d="${ds.join(' ')}" fill="${col}" fill-rule="nonzero" />`);
      }
      parts.push(`    ${pin}`);
      break;
    }

    case 'highrise': {
      const hi: string[] = [];
      const rest: string[] = [];
      for (const b of data.buildings) (b.h >= highRiseM ? hi : rest).push(b.d);
      if (rest.length) parts.push(`    <path d="${rest.join(' ')}" fill="#e8eaed" fill-rule="nonzero" />`);
      if (hi.length) parts.push(`    <path d="${hi.join(' ')}" fill="#e11d74" fill-rule="nonzero" />`);
      parts.push(`    ${pin}`);
      break;
    }

    case 'lowrise': {
      const lo: string[] = [];
      const rest: string[] = [];
      for (const b of data.buildings) (b.h <= lowRiseM ? lo : rest).push(b.d);
      if (rest.length) parts.push(`    <path d="${rest.join(' ')}" fill="#e8eaed" fill-rule="nonzero" />`);
      if (lo.length) parts.push(`    <path d="${lo.join(' ')}" fill="#9333ea" fill-rule="nonzero" />`);
      parts.push(`    ${pin}`);
      break;
    }

    case 'zoning': {
      const groups: Record<string, string[]> = {};
      for (const z of data.zoning) {
        const col = (ZONING_COLORS[z.c] ?? ZONING_COLORS.other).color;
        (groups[col] ||= []).push(z.d);
      }
      for (const [col, ds] of Object.entries(groups)) {
        parts.push(`    <path d="${ds.join(' ')}" fill="${col}" fill-rule="nonzero" />`);
      }
      for (const rd of data.roads) {
        parts.push(`    <path d="${rd.d}" fill="none" stroke="#ffffff" stroke-width="${rd.w}" stroke-linecap="round" />`);
      }
      parts.push(`    ${pin}`);
      break;
    }

    case 'district_plan':
      parts.push(`    <path d="${allBldgD}" fill="#e2e8f0" fill-rule="nonzero" />`);
      if (data.district_plan) {
        parts.push(
          `    <path d="${data.district_plan}" fill="#6366f1" fill-opacity="0.32" stroke="#4f46e5" stroke-width="3" fill-rule="nonzero" />`
        );
      }
      parts.push(`    ${pin}`);
      break;

    case 'facilities':
      parts.push(`    <path d="${allBldgD}" fill="#eef0f3" fill-rule="nonzero" />`);
      if (data.facilities_park) {
        parts.push(`    <path d="${data.facilities_park}" fill="#34d399" fill-opacity="0.7" fill-rule="nonzero" />`);
      }
      if (data.facilities_public) {
        parts.push(`    <path d="${data.facilities_public}" fill="#60a5fa" fill-opacity="0.7" fill-rule="nonzero" />`);
      }
      // Also highlight public-use buildings when WFS facility polygons are sparse
      {
        const pubB = data.buildings.filter((b) => b.u === 'public').map((b) => b.d).join(' ');
        if (pubB) parts.push(`    <path d="${pubB}" fill="#3b82f6" fill-rule="nonzero" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'blocks':
      if (data.blocks) {
        parts.push(`    <path d="${data.blocks}" fill="#cbd5e1" stroke="#ffffff" stroke-width="2" fill-rule="nonzero" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'roads': {
      const tierCfg = [
        { col: '#111827', w: 5.5 },
        { col: '#475569', w: 3.4 },
        { col: '#94a3b8', w: 2.0 },
        { col: '#cbd5e1', w: 1.2 },
      ];
      for (let t = 3; t >= 0; t--) {
        const ds = data.roads.filter((r) => (r.t ?? 3) === t).map((r) => r.d).join(' ');
        if (ds) {
          parts.push(
            `    <path d="${ds}" fill="none" stroke="${tierCfg[t].col}" stroke-width="${tierCfg[t].w}" stroke-linecap="round" stroke-linejoin="round" />`
          );
        }
      }
      parts.push(`    ${pin}`);
      break;
    }

    case 'choice':
      parts.push(`    <path d="${allBldgD}" fill="#f1f5f9" fill-rule="nonzero" />`);
      for (const item of data.choice_lines || []) {
        const col = CHOICE_COLORS[Math.min(4, item.b)];
        const w = 1.4 + item.b * 1.15;
        parts.push(`    <path d="${item.d}" fill="none" stroke="${col}" stroke-width="${w.toFixed(1)}" stroke-linecap="round" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'enclosure':
      parts.push(`    <path d="${allBldgD}" fill="#eef0f3" fill-rule="nonzero" />`);
      for (const item of data.enclosure_lines || []) {
        const col = ENCLOSURE_COLORS[Math.min(4, item.b)];
        const w = 2.0 + item.b * 0.9;
        parts.push(`    <path d="${item.d}" fill="none" stroke="${col}" stroke-width="${w.toFixed(1)}" stroke-linecap="round" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'parks_water':
      parts.push(`    <path d="${allBldgD}" fill="#f1f5f9" fill-rule="nonzero" />`);
      if (data.parks) parts.push(`    <path d="${data.parks}" fill="#6ee7b7" fill-opacity="0.82" fill-rule="nonzero" />`);
      if (data.rivers) parts.push(`    <path d="${data.rivers}" fill="#60a5fa" fill-opacity="0.85" fill-rule="nonzero" />`);
      parts.push(`    ${pin}`);
      break;

    case 'transit':
      parts.push(`    <path d="${allBldgD}" fill="#eef0f3" fill-rule="nonzero" />`);
      for (const rd of data.roads) {
        parts.push(`    <path d="${rd.d}" fill="none" stroke="#d1d5db" stroke-width="1.2" />`);
      }
      // 250m & 500m reference rings
      {
        const r250 = (250 / Math.max(1, data.radius_meters)) * 470;
        parts.push(`    <circle cx="500" cy="500" r="${r250.toFixed(1)}" fill="none" stroke="#94a3b8" stroke-dasharray="6 6" stroke-width="1.5" />`);
      }
      for (const pt of data.transit || []) {
        if (pt.k === 'subway') {
          parts.push(`    <circle cx="${pt.x}" cy="${pt.y}" r="11" fill="#dc2626" stroke="#ffffff" stroke-width="2.5" />`);
        } else {
          parts.push(`    <circle cx="${pt.x}" cy="${pt.y}" r="6" fill="#0284c7" stroke="#ffffff" stroke-width="1.8" />`);
        }
      }
      parts.push(`    ${pin}`);
      break;

    case 'walkshed':
      parts.push(`    <path d="${allBldgD}" fill="#f1f5f9" fill-rule="nonzero" />`);
      for (const item of [...(data.walk_lines || [])].reverse()) {
        const col = WALK_COLORS[Math.min(2, item.b)];
        const w = item.b === 0 ? 4.2 : item.b === 1 ? 3.2 : 2.2;
        parts.push(`    <path d="${item.d}" fill="none" stroke="${col}" stroke-width="${w}" stroke-linecap="round" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'topography':
      addBinned(data.topo_bands, TOPO_COLORS, 0.72);
      if (data.contours) {
        parts.push(`    <path d="${data.contours}" fill="none" stroke="#365314" stroke-opacity="0.55" stroke-width="1.1" />`);
      }
      parts.push(`    <path d="${allBldgD}" fill="#111111" fill-opacity="0.22" fill-rule="nonzero" />`, `    ${pin}`);
      break;

    case 'slope':
      addBinned(data.slope_cells, SLOPE_COLORS, 0.85);
      parts.push(`    <path d="${allBldgD}" fill="#111111" fill-opacity="0.18" fill-rule="nonzero" />`, `    ${pin}`);
      break;

    case 'aspect':
      addBinned(data.aspect_cells, ASPECT_COLORS, 0.75);
      parts.push(`    <path d="${allBldgD}" fill="#111111" fill-opacity="0.18" fill-rule="nonzero" />`, `    ${pin}`);
      break;

    case 'cadastral':
      if (data.cadastral) {
        parts.push(`    <path d="${data.cadastral}" fill="#ffffff" stroke="#475569" stroke-width="1.0" fill-rule="nonzero" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'parcel_size':
      if (data.parcel_infra) {
        parts.push(`    <path d="${data.parcel_infra}" fill="#e2e8f0" stroke="#ffffff" stroke-width="0.6" fill-rule="nonzero" />`);
      }
      addBinned(data.parcel_sizes, PARCEL_SIZE_COLORS, 0.92);
      if (data.cadastral) {
        parts.push(`    <path d="${data.cadastral}" fill="none" stroke="#ffffff" stroke-width="0.7" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'sunlight':
      addBinned(data.sun_cells, SUN_COLORS, 0.88);
      parts.push(`    <path d="${allBldgD}" fill="#111111" fill-opacity="0.65" fill-rule="nonzero" />`, `    ${pin}`);
      break;

    case 'svf':
      addBinned(data.svf_cells, SVF_COLORS, 0.88);
      parts.push(`    <path d="${allBldgD}" fill="#ffffff" fill-opacity="0.85" fill-rule="nonzero" />`, `    ${pin}`);
      break;

    case 'viewshed':
      parts.push(`    <path d="${allBldgD}" fill="#e5e7eb" fill-rule="nonzero" />`);
      addBinned(data.viewshed_cells, VIEWSHED_COLORS, 0.78);
      parts.push(`    ${pin}`);
      break;

    case 'trees':
      parts.push(`    <path d="${allBldgD}" fill="#e5e7eb" fill-rule="nonzero" />`);
      for (const [tx, ty, tr] of data.trees || []) {
        parts.push(`    <circle cx="${tx}" cy="${ty}" r="${tr}" fill="#16a34a" fill-opacity="0.75" />`);
      }
      parts.push(`    ${pin}`);
      break;

    case 'wind_rose': {
      // Clean 16-direction architectural wind rose diagram
      for (const rRing of [110, 220, 330, 420]) {
        parts.push(`    <circle cx="500" cy="500" r="${rRing}" fill="none" stroke="#e2e8f0" stroke-width="1.5" />`);
      }
      parts.push(
        `    <line x1="500" y1="60" x2="500" y2="940" stroke="#cbd5e1" stroke-width="1.2" />`,
        `    <line x1="60" y1="500" x2="940" y2="500" stroke="#cbd5e1" stroke-width="1.2" />`
      );
      const wr = data.wind_rose || [];
      const maxF = Math.max(1, ...wr.map((w) => w.freq));
      for (const w of wr) {
        const a1 = ((w.deg - 9.5 - 90) * Math.PI) / 180;
        const a2 = ((w.deg + 9.5 - 90) * Math.PI) / 180;
        const rad = 40 + (w.freq / maxF) * 370;
        const x1 = 500 + Math.cos(a1) * rad;
        const y1 = 500 + Math.sin(a1) * rad;
        const x2 = 500 + Math.cos(a2) * rad;
        const y2 = 500 + Math.sin(a2) * rad;
        const col = w.freq / maxF > 0.7 ? '#0284c7' : w.freq / maxF > 0.45 ? '#38bdf8' : '#bae6fd';
        parts.push(`    <path d="M500,500 L${x1.toFixed(1)},${y1.toFixed(1)} A${rad.toFixed(1)},${rad.toFixed(1)} 0 0,1 ${x2.toFixed(1)},${y2.toFixed(1)} Z" fill="${col}" fill-opacity="0.88" stroke="#ffffff" stroke-width="1.5" />`);
      }
      parts.push(
        `    <text x="500" y="54" text-anchor="middle" font-size="28" font-weight="700" fill="#111">N</text>`,
        `    <text x="954" y="510" text-anchor="middle" font-size="24" font-weight="600" fill="#64748b">E</text>`,
        `    <text x="500" y="968" text-anchor="middle" font-size="24" font-weight="600" fill="#64748b">S</text>`,
        `    <text x="46" y="510" text-anchor="middle" font-size="24" font-weight="600" fill="#64748b">W</text>`,
        `    ${pin}`
      );
      break;
    }

    case 'density':
      addBinned(data.kde_cells, KDE_COLORS, 0.85);
      parts.push(`    <path d="${allBldgD}" fill="#111111" fill-opacity="0.22" fill-rule="nonzero" />`, `    ${pin}`);
      break;
  }

  parts.push(`  </g>`);
  parts.push(`  <circle cx="500" cy="500" r="470" fill="none" stroke="#e5e7eb" stroke-width="1.5" />`);
  parts.push(`</svg>`);
  return parts.join('\n');
}
