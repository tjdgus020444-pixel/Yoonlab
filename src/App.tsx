import React, { useCallback, useState } from 'react';
import { AlertCircle, Box, Columns2, Map as MapIcon } from 'lucide-react';
import type { BoundingBox } from './types/site';
import { createBBoxFromCenter } from './utils/geo';
import {
  analyzeSiteBackend,
  getExportUrl,
  sendToRhinoBackend,
  type RhinoSendResponse,
  type SiteAnalysisResponse,
} from './services/backendApi';
import {
  DEFAULT_VWORLD_API_KEY,
  MinimalMapSelector,
} from './components/MinimalMapSelector';
import { BackendPreview3D } from './components/BackendPreview3D';
import { QgisDiagramGallery } from './components/QgisDiagramGallery';
import { WelcomePage } from './components/WelcomePage';
import { RegionalMapPage } from './components/RegionalMapPage';
import {
  SiteSummaryPanel,
  type SiteGenParams,
} from './components/SiteSummaryPanel';

type ViewMode = 'split' | 'map' | '3d';

const INITIAL_BBOX: BoundingBox = createBBoxFromCenter(37.5445, 127.056, 450);

const INITIAL_PARAMS: SiteGenParams = {
  terrainExaggeration: 1.0,
  defaultBuildingHeight: 10,
  baseThickness: 12,
  contourInterval: 2,
  clipToBounds: true,
  highResDem: true,
  terrainMode: 'smart_flat',
  flattenSlopeDeg: 6.0,
  includeParcels: true,
  includeRoadDetails: true,
  satelliteMarkingRecovery: true,
};

export const App: React.FC = () => {
  const [page, setPage] = useState<'welcome' | 'workspace' | 'regional' | 'diagrams'>('welcome');
  const [viewMode, setViewMode] = useState<ViewMode>('split');
  const [bbox, setBBox] = useState<BoundingBox>(INITIAL_BBOX);
  const [params, setParams] = useState<SiteGenParams>(INITIAL_PARAMS);

  const [analysis, setAnalysis] = useState<SiteAnalysisResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sendingRhino, setSendingRhino] = useState(false);
  const [rhinoStatus, setRhinoStatus] = useState<RhinoSendResponse | null>(
    null
  );

  const handleAnalyze = useCallback(
    async (overrideBBox?: BoundingBox) => {
      const target = overrideBBox ?? bbox;
      setError(null);
      setRhinoStatus(null);
      setIsLoading(true);
      try {
        const result = await analyzeSiteBackend({
          bbox: target,
          terrainExaggeration: params.terrainExaggeration,
          defaultBuildingHeight: params.defaultBuildingHeight,
          gridResolution: params.highResDem ? 48 : 10,
          baseThickness: params.baseThickness,
          contourInterval: params.contourInterval,
          clipToBounds: params.clipToBounds,
          highResDem: params.highResDem,
          terrainMode: params.terrainMode,
          flattenSlopeDeg: params.flattenSlopeDeg,
          includeParcels: params.includeParcels,
          includeRoadDetails: params.includeRoadDetails,
          satelliteMarkingRecovery: params.satelliteMarkingRecovery,
          vworldKey: DEFAULT_VWORLD_API_KEY,
        });
        setAnalysis(result);
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : '백엔드 분석 중 오류가 발생했습니다.'
        );
      } finally {
        setIsLoading(false);
      }
    },
    [bbox, params]
  );

  const handleDownload = useCallback(
    (format: '3dm' | 'obj' | 'dxf') => {
      if (!analysis) return;
      const url = getExportUrl(analysis.site_id, format);
      const a = document.createElement('a');
      a.href = url;
      a.download = `site_${analysis.site_id}.${format}`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    },
    [analysis]
  );

  const handleSendToRhino = useCallback(async () => {
    if (!analysis) return;
    setSendingRhino(true);
    setError(null);
    try {
      const res = await sendToRhinoBackend(analysis.site_id, '3dm');
      setRhinoStatus(res);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Rhino 전송 중 오류가 발생했습니다.'
      );
    } finally {
      setSendingRhino(false);
    }
  }, [analysis]);

  if (page === 'welcome') {
    return (
      <WelcomePage
        onEnterSite={() => setPage('workspace')}
        onEnterRegional={() => setPage('regional')}
        onEnterDiagrams={() => setPage('diagrams')}
      />
    );
  }

  if (page === 'regional') {
    return (
      <RegionalMapPage
        onGoWelcome={() => setPage('welcome')}
        onGoSite={() => setPage('workspace')}
      />
    );
  }

  if (page === 'diagrams') {
    return (
      <QgisDiagramGallery
        initialLat={(bbox.north + bbox.south) * 0.5}
        initialLng={(bbox.east + bbox.west) * 0.5}
        onGoWelcome={() => setPage('welcome')}
        onGoSite={() => setPage('workspace')}
        onGoRegional={() => setPage('regional')}
      />
    );
  }

  return (
    <div className="mono-app">
      <header className="mono-header">
        <div
          className="mono-brand"
          style={{ cursor: 'pointer' }}
          onClick={() => setPage('welcome')}
          title="웰컴 페이지로 돌아가기"
        >
          <h1>윤성현 실험실</h1>
        </div>

        <div className="mono-view-tabs">
          <button
            type="button"
            className={viewMode === 'map' ? 'active' : ''}
            onClick={() => setViewMode('map')}
          >
            <MapIcon size={13} />
            <span>지도</span>
          </button>
          <button
            type="button"
            className={viewMode === 'split' ? 'active' : ''}
            onClick={() => setViewMode('split')}
          >
            <Columns2 size={13} />
            <span>분할</span>
          </button>
          <button
            type="button"
            className={viewMode === '3d' ? 'active' : ''}
            onClick={() => setViewMode('3d')}
          >
            <Box size={13} />
            <span>3D 프리뷰</span>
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
        <div
          className="mono-pane mono-map-pane"
          style={{ display: viewMode === '3d' ? 'none' : 'flex' }}
        >
          <MinimalMapSelector
            bbox={bbox}
            onChangeBBox={setBBox}
            onAnalyze={handleAnalyze}
            isLoading={isLoading}
          />
        </div>

        <div
          className="mono-pane mono-3d-pane"
          style={{ display: viewMode === 'map' ? 'none' : 'flex' }}
        >
          <BackendPreview3D analysis={analysis} isLoading={isLoading} />
        </div>

        <SiteSummaryPanel
          analysis={analysis}
          params={params}
          onChangeParams={setParams}
          onDownload={handleDownload}
          onSendToRhino={handleSendToRhino}
          sendingRhino={sendingRhino}
          rhinoStatus={rhinoStatus}
          isLoading={isLoading}
        />
      </main>
    </div>
  );
};

export default App;
