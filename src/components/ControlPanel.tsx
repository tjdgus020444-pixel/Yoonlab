import React, { useEffect, useState } from 'react';
import {
  BarChart3,
  Download,
  Image as ImageIcon,
  Layers,
  Mountain,
  Palette,
  Pause,
  Play,
  Sun,
} from 'lucide-react';
import type {
  LayerVisibility,
  ModelSettings,
  SiteData,
  VisualTheme,
} from '../types/site';

interface ControlPanelProps {
  siteData: SiteData | null;
  settings: ModelSettings;
  onChangeSettings: (next: ModelSettings) => void;
  onExport: (format: 'glb' | 'obj' | 'stl' | 'png') => void;
  exporting: string | null;
}

const THEMES: { id: VisualTheme; label: string; swatch: string }[] = [
  { id: 'architectural', label: 'White Model', swatch: '#f8fafc' },
  { id: 'clay', label: 'Clay / Wood', swatch: '#e6d6c3' },
  { id: 'heatmap', label: 'Height Map', swatch: 'linear-gradient(135deg,#38bdf8,#f59e0b,#ef4444)' },
  { id: 'dark', label: 'Dark Urban', swatch: '#1e293b' },
];

const LAYER_LABELS: { key: keyof LayerVisibility; label: string }[] = [
  { key: 'buildings', label: '건물 매스' },
  { key: 'buildingEdges', label: '건물 윤곽선' },
  { key: 'terrain', label: '지형 (DEM)' },
  { key: 'base', label: '모형 베이스' },
  { key: 'roads', label: '도로망' },
  { key: 'water', label: '수계 (강/호수)' },
  { key: 'parks', label: '공원·녹지' },
  { key: 'contours', label: '등고선' },
];

export const ControlPanel: React.FC<ControlPanelProps> = ({
  siteData,
  settings,
  onChangeSettings,
  onExport,
  exporting,
}) => {
  const [sunPlaying, setSunPlaying] = useState(false);

  // Timelapse animation for solar shadow study
  useEffect(() => {
    if (!sunPlaying) return;
    const timer = window.setInterval(() => {
      onChangeSettings({
        ...settings,
        sunHour: settings.sunHour >= 19.2 ? 6.0 : +(settings.sunHour + 0.15).toFixed(2),
      });
    }, 90);
    return () => window.clearInterval(timer);
  }, [sunPlaying, settings, onChangeSettings]);

  const toggleLayer = (key: keyof LayerVisibility) => {
    onChangeSettings({
      ...settings,
      layers: {
        ...settings.layers,
        [key]: !settings.layers[key],
      },
    });
  };

  const formatHour = (h: number) => {
    const hrs = Math.floor(h);
    const mins = Math.round((h - hrs) * 60);
    return `${String(hrs).padStart(2, '0')}:${String(mins).padStart(2, '0')}`;
  };

  return (
    <aside className="control-panel">
      {/* 1. Visual Theme */}
      <section className="panel-section">
        <div className="section-header">
          <Palette size={14} />
          <span>비주얼 스타일</span>
        </div>
        <div className="theme-grid">
          {THEMES.map((t) => (
            <button
              key={t.id}
              type="button"
              className={`theme-btn ${settings.theme === t.id ? 'active' : ''}`}
              onClick={() => onChangeSettings({ ...settings, theme: t.id })}
            >
              <span
                className="theme-swatch"
                style={{ background: t.swatch }}
              />
              <span>{t.label}</span>
            </button>
          ))}
        </div>
      </section>

      {/* 2. Layers */}
      <section className="panel-section">
        <div className="section-header">
          <Layers size={14} />
          <span>레이어 구성</span>
        </div>
        <div className="layer-grid">
          {LAYER_LABELS.map((item) => (
            <label key={item.key} className="layer-toggle">
              <input
                type="checkbox"
                checked={settings.layers[item.key]}
                onChange={() => toggleLayer(item.key)}
              />
              <span>{item.label}</span>
            </label>
          ))}
        </div>
      </section>

      {/* 3. Terrain & Geometry Parameters */}
      <section className="panel-section">
        <div className="section-header">
          <Mountain size={14} />
          <span>지형 및 모델 파라미터</span>
        </div>

        <div className="slider-row">
          <div className="slider-label">
            <span>지형 고도 배율</span>
            <strong>{settings.terrainExaggeration.toFixed(1)}×</strong>
          </div>
          <input
            type="range"
            min={0}
            max={3.5}
            step={0.1}
            value={settings.terrainExaggeration}
            onChange={(e) =>
              onChangeSettings({
                ...settings,
                terrainExaggeration: parseFloat(e.target.value),
              })
            }
          />
        </div>

        <div className="slider-row">
          <div className="slider-label">
            <span>베이스 두께</span>
            <strong>{settings.baseThickness} m</strong>
          </div>
          <input
            type="range"
            min={4}
            max={60}
            step={2}
            value={settings.baseThickness}
            onChange={(e) =>
              onChangeSettings({
                ...settings,
                baseThickness: parseInt(e.target.value, 10),
              })
            }
          />
        </div>

        <div className="slider-row">
          <div className="slider-label">
            <span>등고선 간격</span>
            <strong>{settings.contourInterval} m</strong>
          </div>
          <input
            type="range"
            min={1}
            max={20}
            step={1}
            value={settings.contourInterval}
            onChange={(e) =>
              onChangeSettings({
                ...settings,
                contourInterval: parseInt(e.target.value, 10),
              })
            }
          />
        </div>

        <label className="layer-toggle" style={{ marginTop: 8 }}>
          <input
            type="checkbox"
            checked={settings.clipToBounds}
            onChange={(e) =>
              onChangeSettings({ ...settings, clipToBounds: e.target.checked })
            }
          />
          <span>영역 바깥 건물/도로 정리 (Clip)</span>
        </label>
      </section>

      {/* 4. Sun & Shadow Simulation */}
      <section className="panel-section">
        <div className="section-header">
          <Sun size={14} />
          <span>일조 · 그림자 시뮬레이션</span>
          <button
            type="button"
            className="mini-icon-btn"
            onClick={() => setSunPlaying((v) => !v)}
            title={sunPlaying ? '일조 애니메이션 정지' : '일조 타임랩스 재생'}
          >
            {sunPlaying ? <Pause size={12} /> : <Play size={12} />}
            <span>{sunPlaying ? '정지' : '재생'}</span>
          </button>
        </div>

        <div className="slider-row">
          <div className="slider-label">
            <span>월 (계절)</span>
            <strong>{settings.sunMonth}월</strong>
          </div>
          <input
            type="range"
            min={1}
            max={12}
            step={1}
            value={settings.sunMonth}
            onChange={(e) =>
              onChangeSettings({
                ...settings,
                sunMonth: parseInt(e.target.value, 10),
              })
            }
          />
        </div>

        <div className="slider-row">
          <div className="slider-label">
            <span>태양 시각</span>
            <strong>{formatHour(settings.sunHour)}</strong>
          </div>
          <input
            type="range"
            min={6}
            max={19.5}
            step={0.1}
            value={settings.sunHour}
            onChange={(e) =>
              onChangeSettings({
                ...settings,
                sunHour: parseFloat(e.target.value),
              })
            }
          />
        </div>

        <label className="layer-toggle" style={{ marginTop: 6 }}>
          <input
            type="checkbox"
            checked={settings.enableShadows}
            onChange={(e) =>
              onChangeSettings({ ...settings, enableShadows: e.target.checked })
            }
          />
          <span>실시간 그림자 활성화</span>
        </label>
      </section>

      {/* 5. Site Metrics */}
      {siteData && (
        <section className="panel-section">
          <div className="section-header">
            <BarChart3 size={14} />
            <span>대지 분석 요약</span>
          </div>
          <div className="metrics-grid">
            <div className="metric-card">
              <span className="m-label">건물 수</span>
              <strong className="m-val">
                {siteData.metrics.buildingCount.toLocaleString()}동
              </strong>
            </div>
            <div className="metric-card">
              <span className="m-label">추정 건폐율</span>
              <strong className="m-val">
                {siteData.metrics.buildingCoverageRatio.toFixed(1)}%
              </strong>
            </div>
            <div className="metric-card">
              <span className="m-label">평균 / 최고 높이</span>
              <strong className="m-val">
                {siteData.metrics.avgBuildingHeight.toFixed(1)}m /{' '}
                {siteData.metrics.maxBuildingHeight.toFixed(0)}m
              </strong>
            </div>
            <div className="metric-card">
              <span className="m-label">표고차 (Δh)</span>
              <strong className="m-val">
                {siteData.terrain.hasRealElevation
                  ? `${siteData.metrics.elevationRelief.toFixed(1)}m`
                  : '평탄'}
              </strong>
            </div>
          </div>
          {siteData.terrain.hasRealElevation && (
            <div className="elev-range">
              표고 범위: {siteData.metrics.minElevation.toFixed(1)}m ~{' '}
              {siteData.metrics.maxElevation.toFixed(1)}m (AWS Terrarium DEM)
            </div>
          )}
        </section>
      )}

      {/* 6. 3D Export */}
      <section className="panel-section">
        <div className="section-header">
          <Download size={14} />
          <span>3D 모델 내보내기</span>
        </div>
        <div className="export-grid">
          <button
            type="button"
            className="export-btn"
            disabled={!siteData || Boolean(exporting)}
            onClick={() => onExport('glb')}
          >
            <strong>.GLB</strong>
            <span>Blender · 웹</span>
          </button>
          <button
            type="button"
            className="export-btn"
            disabled={!siteData || Boolean(exporting)}
            onClick={() => onExport('obj')}
          >
            <strong>.OBJ</strong>
            <span>Rhino · SketchUp</span>
          </button>
          <button
            type="button"
            className="export-btn"
            disabled={!siteData || Boolean(exporting)}
            onClick={() => onExport('stl')}
          >
            <strong>.STL</strong>
            <span>3D 프린팅</span>
          </button>
          <button
            type="button"
            className="export-btn"
            disabled={!siteData || Boolean(exporting)}
            onClick={() => onExport('png')}
          >
            <strong>
              <ImageIcon size={12} style={{ display: 'inline', marginRight: 3 }} />
              .PNG
            </strong>
            <span>현재 뷰 캡처</span>
          </button>
        </div>
      </section>
    </aside>
  );
};
