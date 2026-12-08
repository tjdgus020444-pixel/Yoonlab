import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  Download,
  Image as ImageIcon,
  Layers,
  MapPin,
  RotateCcw,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';

interface AdminItem {
  code: string;
  name: string;
  full_name: string;
}

interface RegionalResult {
  map_id: string;
  title: string;
  level: 'sido' | 'sigungu' | 'emd';
  width_meters: number;
  depth_meters: number;
  area_sqkm: number;
  road_count: number;
  building_count: number;
  parcel_count: number;
  contour_count: number;
  svg: string;
}

interface RegionalMapPageProps {
  onGoWelcome: () => void;
  onGoSite: () => void;
}

export const RegionalMapPage: React.FC<RegionalMapPageProps> = ({
  onGoWelcome,
  onGoSite,
}) => {
  const [sidoList, setSidoList] = useState<AdminItem[]>([]);
  const [sigunguList, setSigunguList] = useState<AdminItem[]>([]);
  const [emdList, setEmdList] = useState<AdminItem[]>([]);

  const [selectedSido, setSelectedSido] = useState<string>('30'); // 대전광역시 기본
  const [selectedSigungu, setSelectedSigungu] = useState<string>('');
  const [selectedEmd, setSelectedEmd] = useState<string>('');

  const [showGrid, setShowGrid] = useState<boolean>(true);
  const [showContours, setShowContours] = useState<boolean>(true);
  const [showWater, setShowWater] = useState<boolean>(true);
  const [showRoads, setShowRoads] = useState<boolean>(true);
  const [showBuildings, setShowBuildings] = useState<boolean>(true);
  const [showParcels, setShowParcels] = useState<boolean>(true);
  const [showParent, setShowParent] = useState<boolean>(true);
  const [roadWidthScale, setRoadWidthScale] = useState<number>(1.0);
  const [uniformRoadWidth, setUniformRoadWidth] = useState<boolean>(false);

  const [result, setResult] = useState<RegionalResult | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Interactive pan & zoom for SVG canvas
  const [zoom, setZoom] = useState<number>(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const draggingRef = useRef<{ active: boolean; sx: number; sy: number; px: number; py: number }>({
    active: false,
    sx: 0,
    sy: 0,
    px: 0,
    py: 0,
  });

  // Load Sido list on mount
  useEffect(() => {
    fetch('/api/regional/sido')
      .then((r) => r.json())
      .then((data: AdminItem[]) => setSidoList(data))
      .catch(() => setError('시/도 목록을 불러오지 못했습니다.'));
  }, []);

  // Load Sigungu list when Sido changes
  useEffect(() => {
    if (!selectedSido) {
      setSigunguList([]);
      return;
    }
    fetch(`/api/regional/sigungu?sido_code=${encodeURIComponent(selectedSido)}`)
      .then((r) => r.json())
      .then((data: AdminItem[]) => setSigunguList(data))
      .catch(() => setSigunguList([]));
  }, [selectedSido]);

  // Load Emd list when Sigungu changes
  useEffect(() => {
    if (!selectedSigungu) {
      setEmdList([]);
      return;
    }
    fetch(`/api/regional/emd?sigungu_code=${encodeURIComponent(selectedSigungu)}`)
      .then((r) => r.json())
      .then((data: AdminItem[]) => setEmdList(data))
      .catch(() => setEmdList([]));
  }, [selectedSigungu]);

  const activeLevel: 'sido' | 'sigungu' | 'emd' = selectedEmd
    ? 'emd'
    : selectedSigungu
    ? 'sigungu'
    : 'sido';
  const activeCode = selectedEmd || selectedSigungu || selectedSido;

  const runGenerate = useCallback(
    async (
      overrideLevel?: 'sido' | 'sigungu' | 'emd',
      overrideCode?: string,
      overrideGrid?: boolean
    ) => {
      const level = overrideLevel ?? activeLevel;
      const code = overrideCode ?? activeCode;
      if (!code) return;

      setLoading(true);
      setError(null);
      try {
        const res = await fetch('/api/regional/generate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            level,
            code,
            show_grid: overrideGrid ?? showGrid,
            show_contours: showContours,
            show_water: showWater,
            show_roads: showRoads,
            show_buildings: showBuildings,
            show_parcels: showParcels,
            show_parent: showParent && level !== 'sido',
          }),
        });
        if (!res.ok) {
          let msg = `광역지도 생성 오류 (${res.status})`;
          try {
            const j = await res.json();
            if (j.detail) msg = j.detail;
          } catch {
            // ignore
          }
          throw new Error(msg);
        }
        const data = (await res.json()) as RegionalResult;
        setResult(data);
        setZoom(1);
        setPan({ x: 0, y: 0 });
      } catch (err) {
        setError(err instanceof Error ? err.message : '광역지도 생성 실패');
      } finally {
        setLoading(false);
      }
    },
    [
      activeLevel,
      activeCode,
      showGrid,
      showContours,
      showWater,
      showRoads,
      showBuildings,
      showParcels,
      showParent,
    ]
  );

  const applyQuickPreset = (
    sido: string,
    sigungu: string,
    emd: string,
    gridDefault: boolean
  ) => {
    setSelectedSido(sido);
    setSelectedSigungu(sigungu);
    setSelectedEmd(emd);
    setShowGrid(gridDefault);
    const lv = emd ? 'emd' : sigungu ? 'sigungu' : 'sido';
    const cd = emd || sigungu || sido;
    runGenerate(lv, cd, gridDefault);
  };

  const displaySvg = useMemo(() => {
    if (!result?.svg) return '';
    if (!uniformRoadWidth && Math.abs(roadWidthScale - 1.0) < 0.001) return result.svg;
    return result.svg.replace(
      /data-road-base="([0-9.]+)"(?:\s+data-road-uniform="([0-9.]+)")?\s+stroke-width="[0-9.]+"/g,
      (_match, baseStr: string, uniStr?: string) => {
        const refStr = uniformRoadWidth && uniStr ? uniStr : baseStr;
        const base = parseFloat(refStr);
        const scaled = Number.isFinite(base) ? (base * roadWidthScale).toFixed(3) : refStr;
        const uniAttr = uniStr ? ` data-road-uniform="${uniStr}"` : '';
        return `data-road-base="${baseStr}"${uniAttr} stroke-width="${scaled}"`;
      }
    );
  }, [result, roadWidthScale, uniformRoadWidth]);

  const handleDownloadFile = (ext: 'svg' | 'dxf') => {
    if (!result) return;
    const qs =
      ext === 'svg'
        ? `?road_width_scale=${roadWidthScale.toFixed(2)}&uniform_road_width=${uniformRoadWidth}`
        : '';
    const url = `/api/regional/export/${encodeURIComponent(result.map_id)}/${ext}${qs}`;
    const a = document.createElement('a');
    a.href = url;
    a.download = `${result.title.replace(/\s+/g, '_')}.${ext}`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  const handleDownloadPng = () => {
    if (!result) return;
    const svgBlob = new Blob([displaySvg || result.svg], {
      type: 'image/svg+xml;charset=utf-8',
    });
    const url = URL.createObjectURL(svgBlob);
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = 2400;
      canvas.height = 2000;
      const ctx = canvas.getContext('2d');
      if (ctx) {
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        canvas.toBlob((blob) => {
          if (!blob) return;
          const dlUrl = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = dlUrl;
          a.download = `${result.title.replace(/\s+/g, '_')}.png`;
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          setTimeout(() => URL.revokeObjectURL(dlUrl), 1000);
        }, 'image/png');
      }
      URL.revokeObjectURL(url);
    };
    img.src = url;
  };

  const onWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    setZoom((z) => Math.max(0.5, Math.min(8, +(z * factor).toFixed(3))));
  };

  const onMouseDown = (e: React.MouseEvent) => {
    draggingRef.current = {
      active: true,
      sx: e.clientX,
      sy: e.clientY,
      px: pan.x,
      py: pan.y,
    };
  };

  const onMouseMove = (e: React.MouseEvent) => {
    if (!draggingRef.current.active) return;
    setPan({
      x: draggingRef.current.px + (e.clientX - draggingRef.current.sx),
      y: draggingRef.current.py + (e.clientY - draggingRef.current.sy),
    });
  };

  const onMouseUp = () => {
    draggingRef.current.active = false;
  };

  return (
    <div className="mono-app">
      <header className="mono-header">
        <div
          className="mono-brand"
          style={{ cursor: 'pointer' }}
          onClick={onGoWelcome}
          title="웰컴 페이지로 돌아가기"
        >
          <h1>윤성현 실험실</h1>
        </div>

        <div className="mono-view-tabs">
          <button type="button" onClick={onGoSite}>
            <span>SITE</span>
          </button>
          <button type="button" className="active">
            <span>광역지도</span>
          </button>
        </div>

        <div className="mono-header-right" />
      </header>

      {error && (
        <div className="mono-error-bar">
          <AlertCircle size={14} />
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)}>
            닫기
          </button>
        </div>
      )}

      <main className="mono-main">
        {/* Main White Architectural Line-Art SVG Canvas */}
        <section
          className="regional-canvas-pane"
          onWheel={onWheel}
          onMouseDown={onMouseDown}
          onMouseMove={onMouseMove}
          onMouseUp={onMouseUp}
          onMouseLeave={onMouseUp}
        >
          {result && (
            <div className="regional-canvas-hud">
              <span className="regional-title-tag">{result.title}</span>
              <div className="regional-zoom-btns">
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.min(8, z * 1.25))}
                  title="확대"
                >
                  <ZoomIn size={13} />
                </button>
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.max(0.5, z / 1.25))}
                  title="축소"
                >
                  <ZoomOut size={13} />
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setZoom(1);
                    setPan({ x: 0, y: 0 });
                  }}
                  title="화면 맞춤"
                >
                  <RotateCcw size={13} />
                </button>
              </div>
            </div>
          )}

          {result ? (
            <div
              className="regional-svg-stage"
              style={{
                transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
              }}
              dangerouslySetInnerHTML={{ __html: displaySvg }}
            />
          ) : (
            !loading && (
              <div className="regional-empty">
                <p>
                  우측 패널에서 원하는 <strong>시/도 · 자치구 · 법정동</strong>을 선택한 뒤
                  <br />
                  <strong>광역지도 추출</strong> 버튼을 눌러 건축 도면 스타일의 광역지도를 생성하세요.
                </p>
              </div>
            )
          )}

          {loading && (
            <div className="mono-preview-loading">
              <div className="mono-spinner" />
              <span>행정구역 경계 · 도로망 · 등고선 · 필지 도면 추출 중...</span>
            </div>
          )}
        </section>

        {/* Right Control Sidebar */}
        <aside className="mono-sidebar">
          {/* 1. Region Selector */}
          <section className="mono-section">
            <div className="mono-sec-title">
              <MapPin size={14} />
              <span>행정구역 선택</span>
            </div>

            <div className="regional-select-group">
              <label>
                <span>시 / 도</span>
                <select
                  value={selectedSido}
                  onChange={(e) => {
                    setSelectedSido(e.target.value);
                    setSelectedSigungu('');
                    setSelectedEmd('');
                  }}
                >
                  {sidoList.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                <span>시 / 군 / 구 (선택)</span>
                <select
                  value={selectedSigungu}
                  onChange={(e) => {
                    setSelectedSigungu(e.target.value);
                    setSelectedEmd('');
                  }}
                >
                  <option value="">전체 (시/도 광역)</option>
                  {sigunguList.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                <span>읍 / 면 / 동 (선택)</span>
                <select
                  value={selectedEmd}
                  disabled={!selectedSigungu}
                  onChange={(e) => setSelectedEmd(e.target.value)}
                >
                  <option value="">전체 (자치구)</option>
                  {emdList.map((e) => (
                    <option key={e.code} value={e.code}>
                      {e.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div className="regional-presets">
              <button
                type="button"
                onClick={() => applyQuickPreset('30', '', '', true)}
              >
                대전광역시
              </button>
              <button
                type="button"
                onClick={() => applyQuickPreset('30', '30200', '', true)}
              >
                대전 유성구
              </button>
              <button
                type="button"
                onClick={() => applyQuickPreset('30', '30200', '30200122', false)}
              >
                유성구 궁동
              </button>
              <button
                type="button"
                onClick={() => applyQuickPreset('11', '11200', '', true)}
              >
                서울 성동구
              </button>
            </div>

            <button
              type="button"
              className="mono-primary-btn"
              style={{ marginTop: 10 }}
              disabled={loading || !activeCode}
              onClick={() => runGenerate()}
            >
              {loading ? '광역지도 추출 중...' : '광역지도 추출'}
            </button>
          </section>

          {/* 2. Architectural Line-art Layers */}
          <section className="mono-section">
            <div className="mono-sec-title">
              <Layers size={14} />
              <span>도면 레이어 구성</span>
            </div>

            <div className="mono-check-list" style={{ marginTop: 0 }}>
              <label>
                <input
                  type="checkbox"
                  checked={showParent && activeLevel !== 'sido'}
                  disabled={activeLevel === 'sido'}
                  onChange={(e) => setShowParent(e.target.checked)}
                />
                <span>
                  상위 행정구역 함께 표시 (투명도 60%)
                </span>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={showGrid}
                  onChange={(e) => setShowGrid(e.target.checked)}
                />
                <span>좌표 점선 그리드 (+ 크로스헤어)</span>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={showContours}
                  onChange={(e) => setShowContours(e.target.checked)}
                />
                <span>지형 등고선 (Contours)</span>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={showWater}
                  onChange={(e) => setShowWater(e.target.checked)}
                />
                <span>하천 · 수계</span>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={showRoads}
                  onChange={(e) => setShowRoads(e.target.checked)}
                />
                <span>위계별 도로망</span>
              </label>
              {showRoads && (
                <div
                  style={{
                    padding: '6px 2px 8px 22px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      onClick={() => setUniformRoadWidth(false)}
                      style={{
                        flex: 1,
                        padding: '4px 6px',
                        fontSize: 11,
                        borderRadius: 4,
                        border: '1px solid #d4d4d4',
                        background: !uniformRoadWidth ? '#111' : '#fff',
                        color: !uniformRoadWidth ? '#fff' : '#444',
                        cursor: 'pointer',
                        fontWeight: !uniformRoadWidth ? 600 : 400,
                      }}
                    >
                      위계별 굵기
                    </button>
                    <button
                      type="button"
                      onClick={() => setUniformRoadWidth(true)}
                      style={{
                        flex: 1,
                        padding: '4px 6px',
                        fontSize: 11,
                        borderRadius: 4,
                        border: '1px solid #d4d4d4',
                        background: uniformRoadWidth ? '#111' : '#fff',
                        color: uniformRoadWidth ? '#fff' : '#444',
                        cursor: 'pointer',
                        fontWeight: uniformRoadWidth ? 600 : 400,
                      }}
                    >
                      동일 굵기
                    </button>
                  </div>
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      fontSize: 11,
                      color: '#555',
                    }}
                  >
                    <span>도로 선 굵기</span>
                    <strong style={{ color: '#111', fontVariantNumeric: 'tabular-nums' }}>
                      {roadWidthScale.toFixed(1)}×
                    </strong>
                  </div>
                  <input
                    type="range"
                    min={0.3}
                    max={2.5}
                    step={0.1}
                    value={roadWidthScale}
                    onChange={(e) => setRoadWidthScale(parseFloat(e.target.value))}
                    style={{ width: '100%', accentColor: '#111', cursor: 'pointer' }}
                  />
                </div>
              )}
              <label>
                <input
                  type="checkbox"
                  checked={showBuildings}
                  disabled={activeLevel !== 'emd'}
                  onChange={(e) => setShowBuildings(e.target.checked)}
                />
                <span>건물 외곽선 (읍/면/동 단위)</span>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={showParcels}
                  disabled={activeLevel !== 'emd'}
                  onChange={(e) => setShowParcels(e.target.checked)}
                />
                <span>연속지적도 필지선 (읍/면/동 단위)</span>
              </label>
            </div>
          </section>

          {/* 3. Summary */}
          {result && (
            <section className="mono-section">
              <div className="mono-sec-title">
                <span>추출 도면 요약</span>
              </div>
              <div className="mono-kpi-grid">
                <div className="mono-kpi">
                  <span className="k-label">면적</span>
                  <strong className="k-val">{result.area_sqkm} km²</strong>
                </div>
                <div className="mono-kpi">
                  <span className="k-label">도로망</span>
                  <strong className="k-val">
                    {result.road_count.toLocaleString()}
                  </strong>
                </div>
                <div className="mono-kpi">
                  <span className="k-label">건물 / 필지</span>
                  <strong className="k-val">
                    {result.building_count.toLocaleString()} /{' '}
                    {result.parcel_count.toLocaleString()}
                  </strong>
                </div>
                <div className="mono-kpi">
                  <span className="k-label">등고선</span>
                  <strong className="k-val">
                    {result.contour_count.toLocaleString()}
                  </strong>
                </div>
              </div>
            </section>
          )}

          {/* 4. Export */}
          <section className="mono-section mono-export-section">
            <div className="mono-sec-title">
              <Download size={14} />
              <span>도면 다운로드</span>
            </div>

            <div className="mono-dl-row">
              <button
                type="button"
                className="mono-rhino-btn"
                disabled={!result || loading}
                onClick={() => handleDownloadFile('svg')}
              >
                <Download size={14} />
                <span>벡터 도면 다운로드 (.svg · Illustrator)</span>
              </button>

              <div className="mono-dl-split">
                <button
                  type="button"
                  className="mono-outline-btn"
                  disabled={!result || loading}
                  onClick={() => handleDownloadFile('dxf')}
                >
                  <Download size={13} />
                  <span>.DXF (CAD)</span>
                </button>
                <button
                  type="button"
                  className="mono-outline-btn"
                  disabled={!result || loading}
                  onClick={handleDownloadPng}
                >
                  <ImageIcon size={13} />
                  <span>.PNG</span>
                </button>
              </div>
            </div>
          </section>
        </aside>
      </main>
    </div>
  );
};
