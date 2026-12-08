import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Download, Info, Map as MapIcon, MapPin, Search, Upload, X } from 'lucide-react';
import { DEFAULT_VWORLD_API_KEY } from './MinimalMapSelector';
import { DiagramVWorldMap } from './DiagramVWorldMap';
import {
  ALL_28_PANELS,
  buildPanelSvg,
  type CardId,
  type DiagramResponse,
  type PanelCategory,
} from '../utils/diagramSvgBuilder';

interface QgisDiagramGalleryProps {
  initialLat: number;
  initialLng: number;
  onGoWelcome: () => void;
  onGoSite: () => void;
  onGoRegional: () => void;
}

const QUICK_PLACES = [
  { label: '서울 성수동', lat: 37.5445, lng: 127.056 },
  { label: '대전 유성구 궁동', lat: 36.3623, lng: 127.3485 },
  { label: '서울 강남역', lat: 37.4979, lng: 127.0276 },
  { label: '부산 해운대', lat: 35.1631, lng: 129.1635 },
];

const CATEGORY_TABS: Array<{ id: PanelCategory; label: string }> = [
  { id: 'all', label: '전체 (28)' },
  { id: 'law', label: '법·규제' },
  { id: 'urban', label: '도시 조직' },
  { id: 'status', label: '현황' },
  { id: 'access', label: '환경·접근' },
  { id: 'terrain', label: '지형·필지' },
  { id: 'perf', label: '환경 성능' },
  { id: 'aerial_density', label: '항공·밀도' },
];

export const QgisDiagramGallery: React.FC<QgisDiagramGalleryProps> = ({
  initialLat,
  initialLng,
  onGoWelcome,
  onGoSite,
  onGoRegional,
}) => {
  const [centerLat, setCenterLat] = useState<number>(initialLat);
  const [centerLng, setCenterLng] = useState<number>(initialLng);
  const [placeLabel, setPlaceLabel] = useState<string>('선택 대지 중심');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [searching, setSearching] = useState<boolean>(false);

  const [radius, setRadius] = useState<number>(500);
  const [showMapPanel, setShowMapPanel] = useState<boolean>(true);
  const [activeCat, setActiveCat] = useState<PanelCategory>('all');
  const [highRiseM, setHighRiseM] = useState<number>(33);
  const [lowRiseM, setLowRiseM] = useState<number>(12);
  const [data, setData] = useState<DiagramResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [detailCard, setDetailCard] = useState<CardId | null>(null);
  const [openLegend, setOpenLegend] = useState<CardId | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const fetchLiveDiagrams = useCallback(
    async (lat: number, lng: number, rad: number) => {
      setLoading(true);
      setError(null);
      try {
        const res = await fetch('/api/diagrams/generate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            center_lat: lat,
            center_lng: lng,
            radius_meters: rad,
            vworld_key: DEFAULT_VWORLD_API_KEY,
          }),
        });
        if (!res.ok) {
          let msg = `다이어그램 추출 오류 (${res.status})`;
          try {
            const j = await res.json();
            if (j.detail) msg = j.detail;
          } catch {
            // ignore
          }
          throw new Error(msg);
        }
        const json = (await res.json()) as DiagramResponse;
        setData(json);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'QGIS 다이어그램 추출 실패');
      } finally {
        setLoading(false);
      }
    },
    []
  );

  const didInitRef = useRef(false);
  useEffect(() => {
    if (!didInitRef.current) {
      didInitRef.current = true;
      fetchLiveDiagrams(centerLat, centerLng, radius);
    }
  }, [centerLat, centerLng, radius, fetchLiveDiagrams]);

  const handleSearchAddress = async (e: React.FormEvent) => {
    e.preventDefault();
    const q = searchQuery.trim();
    if (!q) return;
    setSearching(true);
    setError(null);
    try {
      const resp = await fetch(
        `https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=kr&q=${encodeURIComponent(q)}`
      );
      const list = (await resp.json()) as Array<{ lat: string; lon: string }>;
      if (!list.length) {
        setError(`"${q}" 위치를 찾을 수 없습니다.`);
      } else {
        const lat = parseFloat(list[0].lat);
        const lng = parseFloat(list[0].lon);
        setPlaceLabel(q);
        setCenterLat(lat);
        setCenterLng(lng);
        fetchLiveDiagrams(lat, lng, radius);
      }
    } catch {
      setError('주소 검색 중 오류가 발생했습니다.');
    } finally {
      setSearching(false);
    }
  };

  const uploadShpOrNgi = useCallback(async (files: File[]) => {
    if (!files.length) return;
    setLoading(true);
    setError(null);
    try {
      const fd = new FormData();
      for (const f of files) fd.append('files', f, f.name);
      fd.append('radius_meters', '0');
      const res = await fetch('/api/diagrams/upload-shp', { method: 'POST', body: fd });
      if (!res.ok) {
        let msg = `파일 업로드 오류 (${res.status})`;
        try {
          const j = await res.json();
          if (j.detail) msg = j.detail;
        } catch {
          // ignore
        }
        throw new Error(msg);
      }
      const json = (await res.json()) as DiagramResponse;
      setPlaceLabel(files.map((f) => f.name).join(', '));
      setData(json);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'SHP/NGI 파싱 실패');
    } finally {
      setLoading(false);
    }
  }, []);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const list = e.target.files ? Array.from(e.target.files) : [];
    if (list.length) uploadShpOrNgi(list);
    e.target.value = '';
  };

  const visiblePanels = useMemo(
    () =>
      activeCat === 'all'
        ? ALL_28_PANELS
        : ALL_28_PANELS.filter((p) => p.cat === activeCat),
    [activeCat]
  );

  const svgMap = useMemo(() => {
    const out: Record<string, string> = {};
    if (!data) return out as Record<CardId, string>;
    for (const p of ALL_28_PANELS) {
      out[p.id] = buildPanelSvg(p.id, data, highRiseM, lowRiseM);
    }
    return out as Record<CardId, string>;
  }, [data, highRiseM, lowRiseM]);

  const downloadSvg = (cardId: CardId, label: string) => {
    const markup = svgMap[cardId];
    if (!markup) return;
    const sized = markup.replace(
      'viewBox="0 0 1000 1000"',
      'viewBox="0 0 1000 1000" width="1000" height="1000"'
    );
    const blob = new Blob([sized], { type: 'image/svg+xml;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `qgis_${label}_${Math.round(data?.radius_meters ?? radius)}m.svg`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const downloadPng = (cardId: CardId, label: string) => {
    const markup = svgMap[cardId];
    if (!markup) return;
    const sized = markup.replace(
      'viewBox="0 0 1000 1000"',
      'viewBox="0 0 1000 1000" width="2000" height="2000"'
    );
    const blob = new Blob([sized], { type: 'image/svg+xml;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = 2000;
      canvas.height = 2000;
      const ctx = canvas.getContext('2d');
      if (ctx) {
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, 2000, 2000);
        ctx.drawImage(img, 0, 0, 2000, 2000);
        canvas.toBlob((pngBlob) => {
          if (!pngBlob) return;
          const dlUrl = URL.createObjectURL(pngBlob);
          const a = document.createElement('a');
          a.href = dlUrl;
          a.download = `qgis_${label}_${Math.round(data?.radius_meters ?? radius)}m.png`;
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

  const activeDetail = ALL_28_PANELS.find((c) => c.id === detailCard) ?? null;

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
          <button type="button" onClick={onGoRegional}>
            <span>광역지도</span>
          </button>
          <button type="button" className="active">
            <span>QGIS 다이어그램</span>
          </button>
        </div>

        <div className="mono-header-right" />
      </header>

      <div
        style={{
          flex: 1,
          background: '#ffffff',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {/* Top Toolbar */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 10,
            padding: '8px 18px',
            borderBottom: '1px solid #e5e7eb',
            background: '#fafafa',
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
            <form onSubmit={handleSearchAddress} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  border: '1px solid #d4d4d4',
                  borderRadius: 4,
                  background: '#fff',
                  padding: '3px 8px',
                }}
              >
                <Search size={12} color="#666" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="주소·지명 검색 (예: 대전 궁동, 성수동)"
                  style={{ border: 'none', outline: 'none', fontSize: 12, width: 200, background: 'transparent' }}
                />
              </div>
              <button
                type="submit"
                disabled={searching || loading}
                style={{
                  padding: '5px 10px',
                  fontSize: 11,
                  borderRadius: 4,
                  border: '1px solid #111',
                  background: '#111',
                  color: '#fff',
                  cursor: 'pointer',
                  fontWeight: 600,
                }}
              >
                {searching ? '검색 중...' : '이동'}
              </button>
            </form>

            {QUICK_PLACES.map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => {
                  setPlaceLabel(p.label);
                  setCenterLat(p.lat);
                  setCenterLng(p.lng);
                  fetchLiveDiagrams(p.lat, p.lng, radius);
                }}
                style={{
                  padding: '4px 8px',
                  fontSize: 11,
                  borderRadius: 4,
                  border: '1px solid #e5e7eb',
                  background: placeLabel === p.label ? '#111' : '#fff',
                  color: placeLabel === p.label ? '#fff' : '#444',
                  cursor: 'pointer',
                }}
              >
                {p.label}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button
              type="button"
              onClick={() => setShowMapPanel((v) => !v)}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '4px 10px',
                fontSize: 11,
                borderRadius: 4,
                border: '1px solid #d4d4d4',
                background: showMapPanel ? '#111' : '#fff',
                color: showMapPanel ? '#fff' : '#333',
                cursor: 'pointer',
                fontWeight: 600,
              }}
            >
              <MapIcon size={12} />
              <span>{showMapPanel ? 'VW 지도 숨기기' : 'VW 지도 열기'}</span>
            </button>

            {[300, 500, 800].map((r) => (
              <button
                key={r}
                type="button"
                onClick={() => {
                  setRadius(r);
                  fetchLiveDiagrams(centerLat, centerLng, r);
                }}
                style={{
                  padding: '4px 10px',
                  fontSize: 11,
                  borderRadius: 4,
                  border: '1px solid #d4d4d4',
                  background: radius === r ? '#111' : '#fff',
                  color: radius === r ? '#fff' : '#333',
                  cursor: 'pointer',
                  fontWeight: radius === r ? 600 : 400,
                }}
              >
                반경 {r}m
              </button>
            ))}

            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={loading}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '4px 10px',
                fontSize: 11,
                borderRadius: 4,
                border: '1px solid #d4d4d4',
                background: '#fff',
                color: '#111',
                cursor: 'pointer',
                fontWeight: 600,
              }}
            >
              <Upload size={12} />
              <span>SHP · NGI</span>
            </button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".zip,.shp,.dbf,.shx,.ngi,.nda"
              onChange={handleFileChange}
              style={{ display: 'none' }}
            />
          </div>
        </div>

        {/* Category Filter + Status Bar */}
        <div
          style={{
            padding: '6px 18px',
            borderBottom: '1px solid #e5e7eb',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 8,
            background: '#fff',
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 4 }}>
            {CATEGORY_TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveCat(tab.id)}
                style={{
                  padding: '3px 9px',
                  fontSize: 11,
                  borderRadius: 999,
                  border: '1px solid #e5e7eb',
                  background: activeCat === tab.id ? '#111' : '#fff',
                  color: activeCat === tab.id ? '#fff' : '#4b5563',
                  cursor: 'pointer',
                  fontWeight: activeCat === tab.id ? 600 : 400,
                }}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 11, color: '#64748b' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3, color: '#111', fontWeight: 600 }}>
              <MapPin size={11} color="#dc2626" />
              {placeLabel}
            </span>
            {data && (
              <>
                <span>· 건물 {data.building_count.toLocaleString()}동</span>
                <span>· 반경 {Math.round(data.radius_meters)}m</span>
                {typeof data.sun_two_hr_pct === 'number' && (
                  <span>· 동지 2h 일조확보 {data.sun_two_hr_pct}%</span>
                )}
              </>
            )}
          </div>
        </div>

        {error && (
          <div style={{ padding: '8px 18px', background: '#fef2f2', color: '#b91c1c', fontSize: 12 }}>
            {error}
          </div>
        )}

        {/* Main Split Body */}
        <div style={{ flex: 1, display: 'flex', minHeight: 0, overflow: 'hidden' }}>
          {showMapPanel && (
            <aside
              style={{
                width: 370,
                flexShrink: 0,
                borderRight: '1px solid #e5e7eb',
                display: 'flex',
                flexDirection: 'column',
                background: '#fafafa',
              }}
            >
              <div style={{ flex: 1, minHeight: 0 }}>
                <DiagramVWorldMap
                  centerLat={centerLat}
                  centerLng={centerLng}
                  radiusMeters={radius}
                  onChangeCenter={(lat, lng) => {
                    setCenterLat(lat);
                    setCenterLng(lng);
                    setPlaceLabel(`${lat.toFixed(4)}, ${lng.toFixed(4)}`);
                  }}
                />
              </div>
              <div
                style={{
                  padding: '12px 14px',
                  borderTop: '1px solid #e5e7eb',
                  background: '#ffffff',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 10,
                }}
              >
                <div>
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      fontSize: 11.5,
                      color: '#555',
                      marginBottom: 4,
                    }}
                  >
                    <span>추출 원형 반경</span>
                    <strong style={{ color: '#111' }}>{radius}m</strong>
                  </div>
                  <input
                    type="range"
                    min={200}
                    max={1200}
                    step={50}
                    value={radius}
                    onChange={(e) => setRadius(Number(e.target.value))}
                    style={{ width: '100%', accentColor: '#111', cursor: 'pointer' }}
                  />
                </div>
                <button
                  type="button"
                  className="mono-primary-btn"
                  disabled={loading}
                  onClick={() => fetchLiveDiagrams(centerLat, centerLng, radius)}
                >
                  {loading ? '28종 도판 분석 중...' : '선택 범위 28종 다이어그램 추출'}
                </button>
              </div>
            </aside>
          )}

          <div style={{ flex: 1, overflow: 'auto', display: 'flex', flexDirection: 'column' }}>
            {loading && !data ? (
              <div
                style={{
                  flex: 1,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 10,
                  color: '#555',
                  fontSize: 13,
                }}
              >
                <div className="mono-spinner" />
                <span>28종 보고서용 대지분석 도판 생성 중 (건축물 · 용도지역 · 지형 · 일조 · 개방감 · 보행권)...</span>
              </div>
            ) : (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
                  alignContent: 'start',
                  borderLeft: '1px solid #e5e7eb',
                  borderTop: '1px solid #e5e7eb',
                  margin: 14,
                  background: '#fff',
                  opacity: loading ? 0.55 : 1,
                  transition: 'opacity 0.15s ease',
                }}
              >
                {visiblePanels.map((card) => (
                  <div
                    key={card.id}
                    style={{
                      borderRight: '1px solid #e5e7eb',
                      borderBottom: '1px solid #e5e7eb',
                      padding: '10px 12px 12px',
                      display: 'flex',
                      flexDirection: 'column',
                      position: 'relative',
                      background: '#ffffff',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginBottom: 4,
                        minHeight: 22,
                      }}
                    >
                      <div>
                        {card.legend && (
                          <button
                            type="button"
                            onClick={() => setOpenLegend(openLegend === card.id ? null : card.id)}
                            style={{
                              border: '1px solid #e5e7eb',
                              background: openLegend === card.id ? '#111' : '#fff',
                              color: openLegend === card.id ? '#fff' : '#666',
                              borderRadius: 999,
                              padding: '1px 7px',
                              fontSize: 10,
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 3,
                              cursor: 'pointer',
                            }}
                          >
                            <Info size={10} />
                            <span>범례</span>
                          </button>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => setDetailCard(card.id)}
                        style={{
                          border: '1px solid #e5e7eb',
                          background: '#fff',
                          color: '#444',
                          borderRadius: 999,
                          padding: '1px 9px',
                          fontSize: 10,
                          cursor: 'pointer',
                        }}
                      >
                        상세
                      </button>
                    </div>

                    {openLegend === card.id && card.legend && (
                      <div
                        style={{
                          position: 'absolute',
                          top: 34,
                          left: 12,
                          zIndex: 10,
                          background: 'rgba(255,255,255,0.97)',
                          border: '1px solid #d4d4d4',
                          borderRadius: 6,
                          padding: '7px 9px',
                          boxShadow: '0 6px 18px rgba(0,0,0,0.08)',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 3,
                          fontSize: 10.5,
                        }}
                      >
                        {card.legend.map((item) => (
                          <div key={item.label} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <span
                              style={{
                                width: 9,
                                height: 9,
                                borderRadius: 2,
                                background: item.color,
                                display: 'inline-block',
                                border: '1px solid rgba(0,0,0,0.1)',
                              }}
                            />
                            <span style={{ color: '#222' }}>{item.label}</span>
                          </div>
                        ))}
                      </div>
                    )}

                    <div
                      onClick={() => setDetailCard(card.id)}
                      style={{
                        width: '100%',
                        maxWidth: 230,
                        margin: '2px auto',
                        aspectRatio: '1 / 1',
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                      }}
                      dangerouslySetInnerHTML={{ __html: svgMap[card.id] || '' }}
                    />

                    <div style={{ marginTop: 6 }}>
                      <div style={{ display: 'flex', alignItems: 'baseline', gap: 5 }}>
                        <span style={{ fontSize: 10.5, color: '#9ca3af', fontWeight: 600 }}>{card.num}</span>
                        <span style={{ fontSize: 12.5, fontWeight: 700, color: '#111' }}>{card.ko}</span>
                      </div>
                      <div style={{ fontSize: 9.5, color: '#9ca3af', letterSpacing: '0.05em', marginLeft: 18 }}>
                        {card.en}
                      </div>

                      {card.id === 'highrise' && (
                        <div style={{ marginLeft: 18, marginTop: 3, fontSize: 10.5, color: '#6b7280', display: 'flex', alignItems: 'center', gap: 4 }}>
                          <input
                            type="number"
                            min={6}
                            max={150}
                            value={highRiseM}
                            onChange={(e) => setHighRiseM(Math.max(3, Number(e.target.value) || 33))}
                            style={{ width: 42, padding: '1px 3px', fontSize: 10.5, border: '1px solid #d4d4d4', borderRadius: 3, textAlign: 'center' }}
                          />
                          <span>m↑ (약 {Math.max(1, Math.round(highRiseM / 3.3))}F)</span>
                        </div>
                      )}

                      {card.id === 'lowrise' && (
                        <div style={{ marginLeft: 18, marginTop: 3, fontSize: 10.5, color: '#6b7280', display: 'flex', alignItems: 'center', gap: 4 }}>
                          <input
                            type="number"
                            min={3}
                            max={60}
                            value={lowRiseM}
                            onChange={(e) => setLowRiseM(Math.max(3, Number(e.target.value) || 12))}
                            style={{ width: 42, padding: '1px 3px', fontSize: 10.5, border: '1px solid #d4d4d4', borderRadius: 3, textAlign: 'center' }}
                          />
                          <span>m↓ (약 {Math.max(1, Math.round(lowRiseM / 3.3))}F)</span>
                        </div>
                      )}

                      {card.id === 'sunlight' && typeof data?.sun_two_hr_pct === 'number' && (
                        <div style={{ marginLeft: 18, marginTop: 2, fontSize: 10, color: '#6b7280' }}>
                          09~15시 연속 2h 확보 {data.sun_two_hr_pct}%
                        </div>
                      )}

                      {card.id === 'topography' && typeof data?.relief === 'number' && (
                        <div style={{ marginLeft: 18, marginTop: 2, fontSize: 10, color: '#6b7280' }}>
                          기복 {data.relief}m ({data.zmin}~{data.zmax}m)
                        </div>
                      )}

                      <div style={{ marginTop: 8, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                        <span
                          style={{
                            width: 12,
                            height: 12,
                            borderRadius: 3,
                            background: card.swatch,
                            display: 'inline-block',
                            border: '1px solid rgba(0,0,0,0.08)',
                          }}
                        />
                        <div style={{ display: 'flex', gap: 6 }}>
                          {card.canDownloadSvg && (
                            <button
                              type="button"
                              onClick={() => downloadSvg(card.id, card.id)}
                              style={{ border: 'none', background: 'transparent', color: '#555', fontSize: 10.5, fontWeight: 600, cursor: 'pointer', padding: '1px 3px' }}
                            >
                              SVG
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => downloadPng(card.id, card.id)}
                            style={{ border: 'none', background: 'transparent', color: '#555', fontSize: 10.5, fontWeight: 600, cursor: 'pointer', padding: '1px 3px' }}
                          >
                            PNG
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Detail Lightbox Modal */}
      {activeDetail && (
        <div
          onClick={() => setDetailCard(null)}
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.45)',
            zIndex: 1000,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 24,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              background: '#fff',
              borderRadius: 10,
              maxWidth: 660,
              width: '100%',
              padding: 20,
              boxShadow: '0 20px 50px rgba(0,0,0,0.2)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
              <div>
                <span style={{ fontSize: 12, color: '#9ca3af', marginRight: 6 }}>{activeDetail.num}</span>
                <strong style={{ fontSize: 16, color: '#111' }}>{activeDetail.ko}</strong>
                <span style={{ fontSize: 11, color: '#9ca3af', marginLeft: 8 }}>{activeDetail.en}</span>
              </div>
              <button
                type="button"
                onClick={() => setDetailCard(null)}
                style={{ border: 'none', background: 'transparent', cursor: 'pointer', color: '#555' }}
              >
                <X size={18} />
              </button>
            </div>

            <div
              style={{ width: '100%', maxWidth: 500, margin: '0 auto', aspectRatio: '1 / 1' }}
              dangerouslySetInnerHTML={{ __html: svgMap[activeDetail.id] || '' }}
            />

            {activeDetail.legend && (
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 12, marginTop: 12, fontSize: 12 }}>
                {activeDetail.legend.map((it) => (
                  <div key={it.label} style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                    <span style={{ width: 11, height: 11, borderRadius: 2, background: it.color, display: 'inline-block' }} />
                    <span>{it.label}</span>
                  </div>
                ))}
              </div>
            )}

            <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              {activeDetail.canDownloadSvg && (
                <button
                  type="button"
                  onClick={() => downloadSvg(activeDetail.id, activeDetail.id)}
                  className="mono-outline-btn"
                >
                  <Download size={13} />
                  <span>.SVG 다운로드</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => downloadPng(activeDetail.id, activeDetail.id)}
                className="mono-primary-btn"
                style={{ width: 'auto', padding: '6px 14px' }}
              >
                <Download size={13} />
                <span>.PNG 다운로드</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
