import React, { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {
  BoxSelect,
  Crosshair,
  Layers,
  MapPin,
  Search,
  Sparkles,
} from 'lucide-react';
import type { BoundingBox, GeocodeResult } from '../types/site';
import { createBBoxFromCenter, getBBoxDimensions } from '../utils/geo';
import { searchLocation } from '../services/geocoder';

interface MapSelectorProps {
  bbox: BoundingBox;
  onChangeBBox: (bbox: BoundingBox) => void;
  onGenerate: () => void;
  isLoading: boolean;
}

type BasemapId = 'light' | 'osm' | 'satellite';

const BASEMAPS: Record<
  BasemapId,
  { label: string; url: string; attribution: string }
> = {
  light: {
    label: 'Light',
    url: 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png',
    attribution: '&copy; OpenStreetMap &copy; CARTO',
  },
  osm: {
    label: 'OSM',
    url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '&copy; OpenStreetMap contributors',
  },
  satellite: {
    label: 'Satellite',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution: '&copy; Esri',
  },
};

const QUICK_PLACES = [
  { name: '성수동', lat: 37.5445, lng: 127.056 },
  { name: '광화문', lat: 37.5724, lng: 126.9769 },
  { name: '남산·명동', lat: 37.5565, lng: 126.986 },
  { name: '강남역', lat: 37.4979, lng: 127.0276 },
  { name: '시부야', lat: 35.6595, lng: 139.7004 },
  { name: '맨해튼', lat: 40.7527, lng: -73.9772 },
];

export const MapSelector: React.FC<MapSelectorProps> = ({
  bbox,
  onChangeBBox,
  onGenerate,
  isLoading,
}) => {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const tileLayerRef = useRef<L.TileLayer | null>(null);
  const rectRef = useRef<L.Rectangle | null>(null);

  const [basemap, setBasemap] = useState<BasemapId>('light');
  const [drawMode, setDrawMode] = useState<boolean>(false);
  const drawModeRef = useRef<boolean>(false);
  drawModeRef.current = drawMode;

  const [query, setQuery] = useState('');
  const [results, setResults] = useState<GeocodeResult[]>([]);
  const [searching, setSearching] = useState(false);

  const dims = getBBoxDimensions(bbox);
  const isTooLarge = dims.widthMeters > 2400 || dims.depthMeters > 2400;

  // Initialize Leaflet map
  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return;

    const centerLat = (bbox.north + bbox.south) / 2;
    const centerLng = (bbox.east + bbox.west) / 2;

    const map = L.map(mapContainerRef.current, {
      center: [centerLat, centerLng],
      zoom: 16,
      zoomControl: false,
      boxZoom: false, // Free up Shift+drag for bounding box selection
    });

    L.control.zoom({ position: 'bottomright' }).addTo(map);

    const tile = L.tileLayer(BASEMAPS.light.url, {
      attribution: BASEMAPS.light.attribution,
      maxZoom: 19,
    }).addTo(map);
    tileLayerRef.current = tile;

    const rect = L.rectangle(
      [
        [bbox.south, bbox.west],
        [bbox.north, bbox.east],
      ],
      {
        color: '#2563eb',
        weight: 2.5,
        fillColor: '#3b82f6',
        fillOpacity: 0.16,
        dashArray: '6 4',
      }
    ).addTo(map);
    rectRef.current = rect;

    // Drag-to-draw bounding box (when drawMode is active OR Shift key is held)
    let isDrawing = false;
    let startLatLng: L.LatLng | null = null;

    const onMouseDown = (e: L.LeafletMouseEvent) => {
      if (!drawModeRef.current && !e.originalEvent.shiftKey) return;
      isDrawing = true;
      startLatLng = e.latlng;
      map.dragging.disable();
      L.DomEvent.preventDefault(e.originalEvent);
    };

    const onMouseMove = (e: L.LeafletMouseEvent) => {
      if (!isDrawing || !startLatLng || !rectRef.current) return;
      const south = Math.min(startLatLng.lat, e.latlng.lat);
      const north = Math.max(startLatLng.lat, e.latlng.lat);
      const west = Math.min(startLatLng.lng, e.latlng.lng);
      const east = Math.max(startLatLng.lng, e.latlng.lng);
      rectRef.current.setBounds([
        [south, west],
        [north, east],
      ]);
    };

    const onMouseUp = (e: L.LeafletMouseEvent) => {
      if (!isDrawing || !startLatLng) return;
      isDrawing = false;
      map.dragging.enable();

      const south = Math.min(startLatLng.lat, e.latlng.lat);
      const north = Math.max(startLatLng.lat, e.latlng.lat);
      const west = Math.min(startLatLng.lng, e.latlng.lng);
      const east = Math.max(startLatLng.lng, e.latlng.lng);

      // Ignore tiny accidental clicks (< ~25m)
      if (Math.abs(north - south) > 0.00025 && Math.abs(east - west) > 0.00025) {
        onChangeBBox({ south, west, north, east });
      }
      startLatLng = null;
      if (drawModeRef.current) {
        setDrawMode(false);
      }
    };

    map.on('mousedown', onMouseDown);
    map.on('mousemove', onMouseMove);
    map.on('mouseup', onMouseUp);

    mapRef.current = map;

    const ro = new ResizeObserver(() => {
      map.invalidateSize();
    });
    ro.observe(mapContainerRef.current);

    return () => {
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Sync rectangle when bbox prop updates
  useEffect(() => {
    if (!rectRef.current) return;
    rectRef.current.setBounds([
      [bbox.south, bbox.west],
      [bbox.north, bbox.east],
    ]);
  }, [bbox]);

  // Switch basemap tiles
  useEffect(() => {
    if (!mapRef.current) return;
    if (tileLayerRef.current) {
      mapRef.current.removeLayer(tileLayerRef.current);
    }
    const cfg = BASEMAPS[basemap];
    tileLayerRef.current = L.tileLayer(cfg.url, {
      attribution: cfg.attribution,
      maxZoom: 19,
    }).addTo(mapRef.current);
  }, [basemap]);

  // Cursor hint when draw mode is active
  useEffect(() => {
    const container = mapRef.current?.getContainer();
    if (!container) return;
    container.style.cursor = drawMode ? 'crosshair' : '';
  }, [drawMode]);

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    try {
      const items = await searchLocation(query);
      setResults(items);
    } catch (err) {
      console.error(err);
    } finally {
      setSearching(false);
    }
  };

  const flyToLocation = (lat: number, lng: number, sizeMeters = 500) => {
    const newBox = createBBoxFromCenter(lat, lng, sizeMeters);
    onChangeBBox(newBox);
    mapRef.current?.flyTo([lat, lng], 16, { duration: 0.7 });
    setResults([]);
  };

  const applyPresetSize = (sizeMeters: number) => {
    const map = mapRef.current;
    const center = map
      ? map.getCenter()
      : {
          lat: (bbox.north + bbox.south) / 2,
          lng: (bbox.east + bbox.west) / 2,
        };
    onChangeBBox(createBBoxFromCenter(center.lat, center.lng, sizeMeters));
  };

  return (
    <div className="map-wrapper">
      <div ref={mapContainerRef} className="leaflet-container-host" />

      {/* Top-left search & quick jump overlay */}
      <div className="map-overlay-top-left">
        <form onSubmit={handleSearch} className="search-box">
          <Search size={15} className="search-icon" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="주소 또는 장소 검색 (예: 성수동, 강남역, Shibuya)"
          />
          <button type="submit" disabled={searching}>
            {searching ? '...' : '검색'}
          </button>
        </form>

        {results.length > 0 && (
          <div className="search-results">
            {results.map((r, i) => (
              <button
                key={i}
                type="button"
                className="search-result-item"
                onClick={() => flyToLocation(r.lat, r.lng, 500)}
              >
                <MapPin size={13} />
                <span>{r.displayName}</span>
              </button>
            ))}
          </div>
        )}

        <div className="quick-places">
          {QUICK_PLACES.map((p) => (
            <button
              key={p.name}
              type="button"
              className="chip-btn"
              onClick={() => flyToLocation(p.lat, p.lng, 500)}
            >
              {p.name}
            </button>
          ))}
        </div>
      </div>

      {/* Top-right basemap & draw tools */}
      <div className="map-overlay-top-right">
        <button
          type="button"
          className={`map-tool-btn ${drawMode ? 'active' : ''}`}
          onClick={() => setDrawMode((v) => !v)}
          title="지도 위를 드래그하여 사각형 영역을 선택합니다 (또는 Shift + 드래그)"
        >
          <BoxSelect size={15} />
          <span>{drawMode ? '드래그하여 영역 지정 중...' : '사각형 드래그 선택'}</span>
        </button>

        <div className="preset-group">
          <span className="preset-label">
            <Crosshair size={13} /> 중심 기준
          </span>
          {[250, 500, 800, 1200].map((sz) => (
            <button
              key={sz}
              type="button"
              className="preset-btn"
              onClick={() => applyPresetSize(sz)}
            >
              {sz}m
            </button>
          ))}
        </div>

        <div className="basemap-switcher">
          <Layers size={13} />
          {(Object.keys(BASEMAPS) as BasemapId[]).map((id) => (
            <button
              key={id}
              type="button"
              className={basemap === id ? 'active' : ''}
              onClick={() => setBasemap(id)}
            >
              {BASEMAPS[id].label}
            </button>
          ))}
        </div>
      </div>

      {/* Bottom-left selection summary & Generate CTA */}
      <div className="map-overlay-bottom-left">
        <div className="bbox-info-card">
          <div className="bbox-metrics">
            <div>
              <span className="label">선택 영역</span>
              <strong>
                {Math.round(dims.widthMeters)}m × {Math.round(dims.depthMeters)}m
              </strong>
            </div>
            <div>
              <span className="label">면적</span>
              <strong>{(dims.areaSqm / 10000).toFixed(2)} ha</strong>
            </div>
          </div>
          <p className="bbox-hint">
            {isTooLarge
              ? '영역이 매우 넓습니다 (권장: 1,500m 이하). 로딩이 오래 걸릴 수 있습니다.'
              : 'Shift + 드래그 또는 상단 버튼으로 원하는 사각형 영역을 자유롭게 지정하세요.'}
          </p>
          <button
            type="button"
            className="primary-generate-btn"
            onClick={onGenerate}
            disabled={isLoading}
          >
            <Sparkles size={16} />
            <span>{isLoading ? '3D 대지 생성 중...' : '이 영역으로 3D 모델 생성'}</span>
          </button>
        </div>
      </div>
    </div>
  );
};
