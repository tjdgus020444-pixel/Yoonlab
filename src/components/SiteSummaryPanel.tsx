import React from 'react';
import {
  Box,
  Building2,
  Download,
  ExternalLink,
  Layers,
  Mountain,
  Sliders,
} from 'lucide-react';
import type {
  RhinoSendResponse,
  SiteAnalysisResponse,
  TerrainMode,
} from '../services/backendApi';

export interface SiteGenParams {
  terrainExaggeration: number;
  defaultBuildingHeight: number;
  baseThickness: number;
  contourInterval: number;
  clipToBounds: boolean;
  highResDem: boolean;
  terrainMode: TerrainMode;
  flattenSlopeDeg: number;
  includeParcels: boolean;
  includeRoadDetails: boolean;
  satelliteMarkingRecovery: boolean;
}

interface SiteSummaryPanelProps {
  analysis: SiteAnalysisResponse | null;
  params: SiteGenParams;
  onChangeParams: (next: SiteGenParams) => void;
  onDownload: (format: '3dm' | 'obj' | 'dxf') => void;
  onSendToRhino: () => void;
  sendingRhino: boolean;
  rhinoStatus: RhinoSendResponse | null;
  isLoading: boolean;
}

export const SiteSummaryPanel: React.FC<SiteSummaryPanelProps> = ({
  analysis,
  params,
  onChangeParams,
  onDownload,
  onSendToRhino,
  sendingRhino,
  rhinoStatus,
  isLoading,
}) => {
  return (
    <aside className="mono-sidebar">
      {/* 1. Area Summary */}
      <section className="mono-section">
        <div className="mono-sec-title">
          <Building2 size={14} />
          <span>영역 요약 정보</span>
        </div>

        {!analysis ? (
          <div className="mono-empty-box">
            {isLoading
              ? 'OSM, 고해상도 DEM, 지적도 데이터를 수집하고 3D 솔리드를 생성하고 있습니다...'
              : '지도에서 사각형 영역을 선택한 뒤 분석을 실행하면 건물 개수, 면적, 용도 분포가 표시됩니다.'}
          </div>
        ) : (
          <>
            <div className="mono-kpi-grid">
              <div className="mono-kpi">
                <span className="k-label">건물 개수</span>
                <strong className="k-val">
                  {analysis.building_count.toLocaleString()}동
                </strong>
              </div>
              <div className="mono-kpi">
                <span className="k-label">대지 면적</span>
                <strong className="k-val">
                  {(analysis.site_area_sqm / 10000).toFixed(2)} ha
                </strong>
              </div>
              <div className="mono-kpi">
                <span className="k-label">총 건축면적</span>
                <strong className="k-val">
                  {Math.round(analysis.total_footprint_sqm).toLocaleString()} m²
                </strong>
              </div>
              <div className="mono-kpi">
                <span className="k-label">추정 건폐율</span>
                <strong className="k-val">
                  {analysis.building_coverage_ratio.toFixed(1)}%
                </strong>
              </div>
              <div className="mono-kpi">
                <span className="k-label">평균 / 최고 높이</span>
                <strong className="k-val">
                  {analysis.avg_building_height}m / {analysis.max_building_height}m
                </strong>
              </div>
              <div className="mono-kpi">
                <span className="k-label">도로 · 수계 · 녹지</span>
                <strong className="k-val">
                  {analysis.road_count} · {analysis.water_count} ·{' '}
                  {analysis.greenery_count}
                </strong>
              </div>
            </div>

            <div className="mono-elev-bar">
              <Mountain size={13} />
              <span>
                표고 {analysis.min_elevation}m ~ {analysis.max_elevation}m (Δh{' '}
                {analysis.elevation_relief}m) · {analysis.elevation_source}
              </span>
            </div>

            <div className="mono-elev-bar" style={{ marginTop: 4 }}>
              <span>
                정밀도로 실측 {analysis.hdmap_mark_count ?? 0} · 횡단보도{' '}
                {analysis.crosswalk_count} · 위성 보완 +
                {analysis.satellite_recovered_count ?? 0} · 필지{' '}
                {analysis.parcel_count.toLocaleString()}
              </span>
            </div>
            {analysis.satellite_source && (
              <div className="mono-elev-bar" style={{ marginTop: 4 }}>
                <span>위성 비교: {analysis.satellite_source}</span>
              </div>
            )}
          </>
        )}
      </section>

      {/* 2. Building Usage Breakdown */}
      {analysis && analysis.usage_breakdown.length > 0 && (
        <section className="mono-section">
          <div className="mono-sec-title">
            <Layers size={14} />
            <span>건물 용도 분포</span>
          </div>

          <div className="mono-usage-list">
            {analysis.usage_breakdown.map((u) => (
              <div key={u.category} className="mono-usage-item">
                <div className="mono-usage-row">
                  <span className="u-label">{u.label}</span>
                  <span className="u-meta">
                    {u.count}동 · {u.ratio_percent}%
                  </span>
                </div>
                <div className="mono-bar-track">
                  <div
                    className="mono-bar-fill"
                    style={{ width: `${Math.max(3, u.ratio_percent)}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* 3. Top Buildings */}
      {analysis && analysis.sample_buildings.length > 0 && (
        <section className="mono-section">
          <div className="mono-sec-title">
            <span>주요 건물 목록 (면적순)</span>
          </div>
          <div className="mono-table-wrap">
            <table className="mono-table">
              <thead>
                <tr>
                  <th>건물명 / 유형</th>
                  <th>높이</th>
                  <th>면적</th>
                </tr>
              </thead>
              <tbody>
                {analysis.sample_buildings.map((b) => (
                  <tr key={b.id}>
                    <td title={`${b.name} (${b.usage})`}>{b.name}</td>
                    <td>{b.height}m</td>
                    <td>{Math.round(b.area_sqm).toLocaleString()}m²</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* 4. Precision 3D Parameters */}
      <section className="mono-section">
        <div className="mono-sec-title">
          <Sliders size={14} />
          <span>정밀 3D 변환 옵션 (원점 0,0,0 · m)</span>
        </div>

        {/* Terrain Flattening Mode */}
        <div className="mono-mode-group">
          <div className="mono-slider-head">
            <span>지형 표현 모드</span>
          </div>
          <div className="mono-seg-3">
            <button
              type="button"
              className={params.terrainMode === 'natural' ? 'active' : ''}
              onClick={() =>
                onChangeParams({ ...params, terrainMode: 'natural' })
              }
            >
              원본 지형
            </button>
            <button
              type="button"
              className={params.terrainMode === 'smart_flat' ? 'active' : ''}
              onClick={() =>
                onChangeParams({ ...params, terrainMode: 'smart_flat' })
              }
            >
              도심 평탄화
            </button>
            <button
              type="button"
              className={params.terrainMode === 'flat' ? 'active' : ''}
              onClick={() => onChangeParams({ ...params, terrainMode: 'flat' })}
            >
              완전 평지
            </button>
          </div>
          {params.terrainMode === 'smart_flat' && (
            <div className="mono-slider" style={{ marginTop: 8 }}>
              <div className="mono-slider-head">
                <span>평탄화 경사 기준 (이하 평지)</span>
                <strong>≤ {params.flattenSlopeDeg}°</strong>
              </div>
              <input
                type="range"
                min={2}
                max={15}
                step={0.5}
                value={params.flattenSlopeDeg}
                onChange={(e) =>
                  onChangeParams({
                    ...params,
                    flattenSlopeDeg: parseFloat(e.target.value),
                  })
                }
              />
              <div className="mono-mode-hint">
                완만한 도심지는 평지로 정리하고, 산·하천·해안 급경사는 유지합니다.
              </div>
            </div>
          )}
        </div>

        <div className="mono-slider">
          <div className="mono-slider-head">
            <span>지형 고도 배율</span>
            <strong>{params.terrainExaggeration.toFixed(1)}×</strong>
          </div>
          <input
            type="range"
            min={0}
            max={3.0}
            step={0.1}
            value={params.terrainExaggeration}
            onChange={(e) =>
              onChangeParams({
                ...params,
                terrainExaggeration: parseFloat(e.target.value),
              })
            }
          />
        </div>

        <div className="mono-slider">
          <div className="mono-slider-head">
            <span>등고선 간격 (Contour)</span>
            <strong>{params.contourInterval} m</strong>
          </div>
          <input
            type="range"
            min={1}
            max={10}
            step={1}
            value={params.contourInterval}
            onChange={(e) =>
              onChangeParams({
                ...params,
                contourInterval: parseInt(e.target.value, 10),
              })
            }
          />
        </div>

        <div className="mono-slider">
          <div className="mono-slider-head">
            <span>기본 건물 높이 (태그 누락 시)</span>
            <strong>{params.defaultBuildingHeight} m</strong>
          </div>
          <input
            type="range"
            min={4}
            max={30}
            step={1}
            value={params.defaultBuildingHeight}
            onChange={(e) =>
              onChangeParams({
                ...params,
                defaultBuildingHeight: parseInt(e.target.value, 10),
              })
            }
          />
        </div>

        <div className="mono-slider">
          <div className="mono-slider-head">
            <span>지형 베이스 두께</span>
            <strong>{params.baseThickness} m</strong>
          </div>
          <input
            type="range"
            min={0}
            max={40}
            step={2}
            value={params.baseThickness}
            onChange={(e) =>
              onChangeParams({
                ...params,
                baseThickness: parseInt(e.target.value, 10),
              })
            }
          />
        </div>

        <div className="mono-check-list">
          <label>
            <input
              type="checkbox"
              checked={params.highResDem}
              onChange={(e) =>
                onChangeParams({ ...params, highResDem: e.target.checked })
              }
            />
            <span>고해상도 DEM (Terrarium 48×48)</span>
          </label>
          <label>
            <input
              type="checkbox"
              checked={params.clipToBounds}
              onChange={(e) =>
                onChangeParams({ ...params, clipToBounds: e.target.checked })
              }
            />
            <span>사각형 경계 정밀 절단 (Boolean Clip)</span>
          </label>
          <label>
            <input
              type="checkbox"
              checked={params.includeRoadDetails}
              onChange={(e) =>
                onChangeParams({ ...params, includeRoadDetails: e.target.checked })
              }
            />
            <span>도로 디테일 (인도 · 15cm 연석 · 횡단보도 · 차선)</span>
          </label>
          <label>
            <input
              type="checkbox"
              checked={params.satelliteMarkingRecovery}
              disabled={!params.includeRoadDetails}
              onChange={(e) =>
                onChangeParams({
                  ...params,
                  satelliteMarkingRecovery: e.target.checked,
                })
              }
            />
            <span>위성지도 비교로 누락 표시선 자동 보완 (CV)</span>
          </label>
          <label>
            <input
              type="checkbox"
              checked={params.includeParcels}
              onChange={(e) =>
                onChangeParams({ ...params, includeParcels: e.target.checked })
              }
            />
            <span>브이월드 연속지적도 필지 경계 포함</span>
          </label>
        </div>
      </section>

      {/* 5. Export & Direct Rhino Transfer */}
      <section className="mono-section mono-export-section">
        <div className="mono-sec-title">
          <Download size={14} />
          <span>3D 모델 내보내기 &amp; Rhino 연동</span>
        </div>

        <div className="mono-dl-row">
          <button
            type="button"
            className="mono-outline-btn strong"
            disabled={!analysis || isLoading}
            onClick={() => onDownload('3dm')}
          >
            <Box size={14} />
            <span>Rhino 네이티브 다운로드 (.3dm 솔리드)</span>
          </button>

          <div className="mono-dl-split">
            <button
              type="button"
              className="mono-outline-btn"
              disabled={!analysis || isLoading}
              onClick={() => onDownload('obj')}
            >
              <Download size={13} />
              <span>.OBJ</span>
            </button>

            <button
              type="button"
              className="mono-outline-btn"
              disabled={!analysis || isLoading}
              onClick={() => onDownload('dxf')}
            >
              <Download size={13} />
              <span>.DXF</span>
            </button>
          </div>
        </div>

        <button
          type="button"
          className="mono-rhino-btn"
          disabled={!analysis || isLoading || sendingRhino}
          onClick={onSendToRhino}
        >
          <ExternalLink size={15} />
          <span>
            {sendingRhino ? 'Rhino로 .3dm 전송 중...' : 'Rhino로 바로 전송 (.3dm)'}
          </span>
        </button>

        {rhinoStatus && (
          <div
            className={`mono-rhino-status ${
              rhinoStatus.success ? 'ok' : 'warn'
            }`}
          >
            <div>{rhinoStatus.message}</div>
            <div className="mono-file-path">{rhinoStatus.file_path}</div>
          </div>
        )}
      </section>
    </aside>
  );
};
