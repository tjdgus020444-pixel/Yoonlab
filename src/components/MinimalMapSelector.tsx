import React, { useEffect, useRef, useState } from 'react';
import L from '../utils/leafletSetup';
import 'leaflet/dist/leaflet.css';
import 'leaflet-draw/dist/leaflet.draw.css';
import { Crosshair, Layers, MapPin, Search } from 'lucide-react';
import type { BoundingBox, GeocodeResult } from '../types/site';
import { createBBoxFromCenter, getBBoxDimensions } from '../utils/geo';
import { searchLocation } from '../services/geocoder';

interface MinimalMapSelectorProps {
  bbox: BoundingBox;
  onChangeBBox: (bbox: BoundingBox) => void;
  onAnalyze: (targetBBox?: BoundingBox) => void;
  isLoading: boolean;
}

type TileProviderId = 'vworld_white' | 'vworld_base' | 'vworld_sat';

export const DEFAULT_VWORLD_API_KEY = 'BC66F4FF-12D6-4CD9-9F97-046A0BAEB7F9';

const PROVIDERS: { id: TileProviderId; label: string }[] = [
  { id: 'vworld_white', label: '백지도' },
  { id: 'vworld_base', label: '일반' },
  { id: 'vworld_sat', label: '위성' },
];

const QUICK_PLACES = [
  { name: '성수동', lat: 37.5445, lng: 127.056 },
  { name: '광화문', lat: 37.5724, lng: 126.9769 },
  { name: '남산·명동', lat: 37.5565, lng: 126.986 },
  { name: '강남역', lat: 37.4979, lng: 127.0276 },
  { name: '여의도', lat: 37.5219, lng: 126.9245 },
];

const RECT_STYLE: L.PathOptions = {
  color: '#111111',
  weight: 2,
  fillColor: '#111111',
  fillOpacity: 0.08,
  dashArray: '5 4',
};

function buildTileUrl(provider: TileProviderId): string {
  return `/api/tiles/${provider}/{z}/{x}/{y}?key=${encodeURIComponent(
    DEFAULT_VWORLD_API_KEY
  )}`;
}

export const MinimalMapSelector: React.FC<MinimalMapSelectorProps> = ({
  bbox,
  onChangeBBox,
  onAnalyze,
  isLoading,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const tileLayerRef = useRef<L.TileLayer | null>(null);
  const drawnItemsRef = useRef<L.FeatureGroup | null>(null);

  const [provider, setProvider] = useState<TileProviderId>('vworld_white');
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<GeocodeResult[]>([]);
  const [searching, setSearching] = useState(false);

  const onChangeRef = useRef(onChangeBBox);
  onChangeRef.current = onChangeBBox;

  const syncRectangleOnMap = (next: BoundingBox) => {
    const group = drawnItemsRef.current;
    if (!group) return;
    group.clearLayers();
    const rect = L.rectangle(
      [
        [next.south, next.west],
        [next.north, next.east],
      ],
      RECT_STYLE
    );
    group.addLayer(rect);
  };

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    let cancelled = false;
    const centerLat = (bbox.north + bbox.south) / 2;
    const centerLng = (bbox.east + bbox.west) / 2;

    const map = L.map(containerRef.current, {
      center: [centerLat, centerLng],
      zoom: 16,
      zoomControl: false,
      boxZoom: false,
    });

    L.control.zoom({ position: 'bottomright' }).addTo(map);

    const tile = L.tileLayer(buildTileUrl(provider), {
      attribution: '&copy; VWorld',
      maxZoom: 19,
    }).addTo(map);
    tileLayerRef.current = tile;

    const drawnItems = new L.FeatureGroup();
    map.addLayer(drawnItems);
    drawnItemsRef.current = drawnItems;

    const initialRect = L.rectangle(
      [
        [bbox.south, bbox.west],
        [bbox.north, bbox.east],
      ],
      RECT_STYLE
    );
    drawnItems.addLayer(initialRect);

    // Fallback Shift+Drag rectangle drawing
    let shiftDrawing = false;
    let shiftStart: L.LatLng | null = null;
    let tempRect: L.Rectangle | null = null;

    map.on('mousedown', (e: L.LeafletMouseEvent) => {
      if (!e.originalEvent.shiftKey) return;
      shiftDrawing = true;
      shiftStart = e.latlng;
      map.dragging.disable();
      drawnItems.clearLayers();
      tempRect = L.rectangle(L.latLngBounds(shiftStart, shiftStart), RECT_STYLE);
      drawnItems.addLayer(tempRect);
    });

    map.on('mousemove', (e: L.LeafletMouseEvent) => {
      if (!shiftDrawing || !shiftStart || !tempRect) return;
      tempRect.setBounds(L.latLngBounds(shiftStart, e.latlng));
    });

    map.on('mouseup', (e: L.LeafletMouseEvent) => {
      if (!shiftDrawing || !shiftStart) return;
      shiftDrawing = false;
      map.dragging.enable();
      const b = L.latLngBounds(shiftStart, e.latlng);
      if (
        Math.abs(b.getNorth() - b.getSouth()) > 0.0002 &&
        Math.abs(b.getEast() - b.getWest()) > 0.0002
      ) {
        onChangeRef.current({
          south: b.getSouth(),
          west: b.getWest(),
          north: b.getNorth(),
          east: b.getEast(),
        });
      }
      shiftStart = null;
      tempRect = null;
    });

    // Dynamically load leaflet-draw after window.L is guaranteed ready
    (async () => {
      try {
        (window as unknown as { L: typeof L }).L = L;
        await import('leaflet-draw');
        if (cancelled) return;
        const LAny = L as unknown as {
          Control: { Draw?: new (opts: unknown) => L.Control };
          Draw?: { Event: { CREATED: string; EDITED: string } };
        };
        if (LAny.Control?.Draw && LAny.Draw?.Event) {
          const drawControl = new LAny.Control.Draw({
            position: 'topright',
            draw: {
              rectangle: {
                shapeOptions: RECT_STYLE,
                showArea: false,
              },
              polygon: false,
              polyline: false,
              circle: false,
              circlemarker: false,
              marker: false,
            },
            edit: {
              featureGroup: drawnItems,
              remove: true,
            },
          });
          map.addControl(drawControl);

          map.on(LAny.Draw.Event.CREATED, (event: L.LeafletEvent) => {
            const layer = (event as unknown as { layer: L.Rectangle }).layer;
            drawnItems.clearLayers();
            drawnItems.addLayer(layer);
            const b = layer.getBounds();
            onChangeRef.current({
              south: b.getSouth(),
              west: b.getWest(),
              north: b.getNorth(),
              east: b.getEast(),
            });
          });

          map.on(LAny.Draw.Event.EDITED, (event: L.LeafletEvent) => {
            const layers = (event as unknown as { layers: L.LayerGroup }).layers;
            layers.eachLayer((layer) => {
              if ('getBounds' in layer) {
                const b = (layer as L.Rectangle).getBounds();
                onChangeRef.current({
                  south: b.getSouth(),
                  west: b.getWest(),
                  north: b.getNorth(),
                  east: b.getEast(),
                });
              }
            });
          });
        }
      } catch (err) {
        console.warn('Leaflet.draw 초기화 건너뜀 (Shift+드래그 사용 가능):', err);
      }
    })();

    mapRef.current = map;

    const timer = window.setTimeout(() => map.invalidateSize(), 150);
    const ro = new ResizeObserver(() => map.invalidateSize());
    ro.observe(containerRef.current);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Update tile layer when VWorld map style changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (tileLayerRef.current) {
      map.removeLayer(tileLayerRef.current);
    }
    const nextTile = L.tileLayer(buildTileUrl(provider), {
      attribution: '&copy; VWorld',
      maxZoom: 19,
    }).addTo(map);
    tileLayerRef.current = nextTile;
  }, [provider]);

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

  const flyTo = (lat: number, lng: number, sizeMeters = 450) => {
    const next = createBBoxFromCenter(lat, lng, sizeMeters);
    onChangeBBox(next);
    syncRectangleOnMap(next);
    mapRef.current?.flyTo([lat, lng], 16, { duration: 0.6 });
    setResults([]);
  };

  const applyCenterPreset = (sizeMeters: number) => {
    const center = mapRef.current
      ? mapRef.current.getCenter()
      : {
          lat: (bbox.north + bbox.south) / 2,
          lng: (bbox.east + bbox.west) / 2,
        };
    const next = createBBoxFromCenter(center.lat, center.lng, sizeMeters);
    onChangeBBox(next);
    syncRectangleOnMap(next);
  };

  const dims = getBBoxDimensions(bbox);
  const keepColorTiles = provider !== 'vworld_white';

  return (
    <div className={`mono-map-wrapper ${keepColorTiles ? 'color-tiles' : ''}`}>
      <div ref={containerRef} className="mono-leaflet-host" />

      {/* Top-left search, quick jump & VWorld layer switcher */}
      <div className="mono-overlay-tl">
        <form onSubmit={handleSearch} className="mono-search-box">
          <Search size={14} className="mono-search-icon" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="주소·장소 검색 (예: 성수동, 강남역, 광화문)"
          />
          <button type="submit" disabled={searching}>
            {searching ? '...' : '이동'}
          </button>
        </form>

        {results.length > 0 && (
          <div className="mono-search-results">
            {results.map((r, i) => (
              <button
                key={i}
                type="button"
                onClick={() => flyTo(r.lat, r.lng, 450)}
              >
                <MapPin size={12} />
                <span>{r.displayName}</span>
              </button>
            ))}
          </div>
        )}

        <div className="mono-quick-bar">
          {QUICK_PLACES.map((p) => (
            <button
              key={p.name}
              type="button"
              onClick={() => flyTo(p.lat, p.lng, 450)}
            >
              {p.name}
            </button>
          ))}
        </div>

        {/* VWorld Basemap Switcher (백지도 / 일반 / 위성) */}
        <div className="mono-provider-bar">
          <Layers size={12} className="mono-search-icon" />
          {PROVIDERS.map((p) => (
            <button
              key={p.id}
              type="button"
              className={provider === p.id ? 'active' : ''}
              onClick={() => setProvider(p.id)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      {/* Bottom-left Bounding Box status & presets */}
      <div className="mono-overlay-bl">
        <div className="mono-bbox-card">
          <div className="mono-bbox-head">
            <span className="mono-tag">BOUNDING BOX</span>
            <span className="mono-coords">
              {Math.round(dims.widthMeters)}m × {Math.round(dims.depthMeters)}m (
              {(dims.areaSqm / 10000).toFixed(2)} ha)
            </span>
          </div>

          <div className="mono-preset-row">
            <span className="mono-preset-label">
              <Crosshair size={12} /> 중심 기준
            </span>
            {[250, 450, 700, 1000].map((sz) => (
              <button
                key={sz}
                type="button"
                onClick={() => applyCenterPreset(sz)}
              >
                {sz}m
              </button>
            ))}
          </div>

          <p className="mono-hint">
            우측 상단 <strong>Leaflet.draw □ 툴</strong> 또는{' '}
            <strong>Shift + 드래그</strong>로 영역을 지정하세요.
          </p>

          <button
            type="button"
            className="mono-primary-btn"
            onClick={() => onAnalyze()}
            disabled={isLoading}
          >
            {isLoading
              ? 'FastAPI 서버에서 3D 대지 생성 중...'
              : '선택 영역 분석 및 3D 모델 생성'}
          </button>
        </div>
      </div>
    </div>
  );
};
