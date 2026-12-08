import React, { useEffect, useRef, useState } from 'react';
import L from '../utils/leafletSetup';
import { DEFAULT_VWORLD_API_KEY } from './MinimalMapSelector';

type VWorldLayerId = 'vworld_white' | 'vworld_base' | 'vworld_sat';

interface DiagramVWorldMapProps {
  centerLat: number;
  centerLng: number;
  radiusMeters: number;
  onChangeCenter: (lat: number, lng: number) => void;
}

export const DiagramVWorldMap: React.FC<DiagramVWorldMapProps> = ({
  centerLat,
  centerLng,
  radiusMeters,
  onChangeCenter,
}) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const tileRef = useRef<L.TileLayer | null>(null);
  const circleRef = useRef<L.Circle | null>(null);
  const markerRef = useRef<L.CircleMarker | null>(null);
  const cbRef = useRef(onChangeCenter);
  cbRef.current = onChangeCenter;

  const [layerId, setLayerId] = useState<VWorldLayerId>('vworld_white');

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    const map = L.map(host, {
      center: [centerLat, centerLng],
      zoom: 15,
      zoomControl: true,
      attributionControl: false,
    });
    mapRef.current = map;

    const tile = L.tileLayer(
      `/api/tiles/vworld_white/{z}/{x}/{y}?key=${encodeURIComponent(DEFAULT_VWORLD_API_KEY)}`,
      { maxZoom: 19 }
    ).addTo(map);
    tileRef.current = tile;

    const circle = L.circle([centerLat, centerLng], {
      radius: radiusMeters,
      color: '#111111',
      weight: 1.8,
      dashArray: '5 4',
      fillColor: '#111111',
      fillOpacity: 0.08,
    }).addTo(map);
    circleRef.current = circle;

    const marker = L.circleMarker([centerLat, centerLng], {
      radius: 5.5,
      color: '#ffffff',
      weight: 2,
      fillColor: '#dc2626',
      fillOpacity: 1,
    }).addTo(map);
    markerRef.current = marker;

    map.on('click', (e: L.LeafletMouseEvent) => {
      cbRef.current(
        Number(e.latlng.lat.toFixed(6)),
        Number(e.latlng.lng.toFixed(6))
      );
    });

    const ro = new ResizeObserver(() => {
      map.invalidateSize();
    });
    ro.observe(host);

    return () => {
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Switch VWorld basemap (백지도 / 일반 / 위성)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (tileRef.current) {
      map.removeLayer(tileRef.current);
    }
    tileRef.current = L.tileLayer(
      `/api/tiles/${layerId}/{z}/{x}/{y}?key=${encodeURIComponent(DEFAULT_VWORLD_API_KEY)}`,
      { maxZoom: 19 }
    ).addTo(map);
  }, [layerId]);

  // Sync center & radius circle on map
  useEffect(() => {
    const map = mapRef.current;
    const circle = circleRef.current;
    const marker = markerRef.current;
    if (!map || !circle || !marker) return;
    circle.setLatLng([centerLat, centerLng]);
    circle.setRadius(radiusMeters);
    marker.setLatLng([centerLat, centerLng]);
    const dist = map.getCenter().distanceTo(L.latLng(centerLat, centerLng));
    if (dist > radiusMeters * 0.8) {
      map.setView([centerLat, centerLng], map.getZoom(), { animate: true });
    }
  }, [centerLat, centerLng, radiusMeters]);

  return (
    <div style={{ position: 'relative', width: '100%', height: '100%', minHeight: 320 }}>
      <div ref={hostRef} style={{ width: '100%', height: '100%' }} />

      {/* VWorld Basemap Switcher (백지도 · 일반 · 위성) */}
      <div
        style={{
          position: 'absolute',
          top: 10,
          right: 10,
          zIndex: 500,
          display: 'flex',
          background: 'rgba(255,255,255,0.95)',
          border: '1px solid #d4d4d4',
          borderRadius: 5,
          overflow: 'hidden',
          boxShadow: '0 2px 8px rgba(0,0,0,0.08)',
        }}
      >
        {(
          [
            { id: 'vworld_white', label: '백지도' },
            { id: 'vworld_base', label: '일반' },
            { id: 'vworld_sat', label: '위성' },
          ] as const
        ).map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setLayerId(item.id)}
            style={{
              padding: '4px 9px',
              fontSize: 11,
              border: 'none',
              background: layerId === item.id ? '#111' : 'transparent',
              color: layerId === item.id ? '#fff' : '#333',
              cursor: 'pointer',
              fontWeight: layerId === item.id ? 600 : 400,
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      {/* Bottom Hint */}
      <div
        style={{
          position: 'absolute',
          bottom: 10,
          left: 10,
          zIndex: 500,
          background: 'rgba(255,255,255,0.92)',
          border: '1px solid #e5e7eb',
          borderRadius: 4,
          padding: '3px 8px',
          fontSize: 10.5,
          color: '#333',
          pointerEvents: 'none',
        }}
      >
        지도를 클릭해 추출 중심점을 지정하세요 (반경 {radiusMeters}m)
      </div>
    </div>
  );
};
