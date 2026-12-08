import React, {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
} from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { Compass, RotateCcw, Sun } from 'lucide-react';
import type { ModelSettings, SiteData } from '../types/site';
import { computeSunPosition } from '../utils/geo';
import {
  buildSiteModelGroup,
  disposeObject3D,
  THEME_PALETTES,
} from '../three/siteBuilder';
import {
  exportGLB,
  exportOBJ,
  exportPNG,
  exportSTL,
} from '../three/exporters';

export interface SiteViewerHandle {
  exportAs: (format: 'glb' | 'obj' | 'stl' | 'png') => Promise<void>;
  setCameraPreset: (preset: 'iso' | 'top' | 'front' | 'south') => void;
}

interface SiteViewer3DProps {
  siteData: SiteData | null;
  settings: ModelSettings;
  isLoading: boolean;
  loadingMessage: string;
}

export const SiteViewer3D = forwardRef<SiteViewerHandle, SiteViewer3DProps>(
  ({ siteData, settings, isLoading, loadingMessage }, ref) => {
    const containerRef = useRef<HTMLDivElement | null>(null);
    const rendererRef = useRef<THREE.WebGLRenderer | null>(null);
    const sceneRef = useRef<THREE.Scene | null>(null);
    const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
    const controlsRef = useRef<OrbitControls | null>(null);
    const modelGroupRef = useRef<THREE.Group | null>(null);

    const sunLightRef = useRef<THREE.DirectionalLight | null>(null);
    const ambientLightRef = useRef<THREE.AmbientLight | null>(null);
    const hemiLightRef = useRef<THREE.HemisphereLight | null>(null);

    const fitCameraToSite = (
      data: SiteData,
      preset: 'iso' | 'top' | 'front' | 'south' = 'iso'
    ) => {
      const camera = cameraRef.current;
      const controls = controlsRef.current;
      if (!camera || !controls) return;

      const span = Math.max(data.widthMeters, data.depthMeters, 150);
      controls.target.set(0, 10, 0);

      if (preset === 'iso') {
        camera.position.set(span * 0.72, span * 0.62, span * 0.72);
      } else if (preset === 'top') {
        camera.position.set(0, span * 1.25, 0.01);
      } else if (preset === 'front') {
        camera.position.set(0, span * 0.35, span * 1.05);
      } else if (preset === 'south') {
        camera.position.set(-span * 0.65, span * 0.48, span * 0.75);
      }
      controls.update();
    };

    useImperativeHandle(ref, () => ({
      async exportAs(format) {
        if (!modelGroupRef.current || !rendererRef.current) return;
        const baseName = siteData
          ? `site-${siteData.centerLat.toFixed(4)}-${siteData.centerLng.toFixed(4)}`
          : 'site-model';

        if (format === 'glb') {
          await exportGLB(modelGroupRef.current, baseName);
        } else if (format === 'obj') {
          exportOBJ(modelGroupRef.current, baseName);
        } else if (format === 'stl') {
          exportSTL(modelGroupRef.current, baseName);
        } else if (format === 'png') {
          if (sceneRef.current && cameraRef.current) {
            rendererRef.current.render(sceneRef.current, cameraRef.current);
          }
          exportPNG(rendererRef.current.domElement, baseName);
        }
      },
      setCameraPreset(preset) {
        if (siteData) fitCameraToSite(siteData, preset);
      },
    }));

    // Initialize Three.js scene once
    useEffect(() => {
      const container = containerRef.current;
      if (!container) return;

      const scene = new THREE.Scene();
      const palette = THEME_PALETTES[settings.theme];
      scene.background = new THREE.Color(palette.background);
      sceneRef.current = scene;

      const camera = new THREE.PerspectiveCamera(
        42,
        container.clientWidth / Math.max(1, container.clientHeight),
        1,
        15000
      );
      camera.position.set(420, 340, 420);
      cameraRef.current = camera;

      const renderer = new THREE.WebGLRenderer({
        antialias: true,
        preserveDrawingBuffer: true,
      });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
      renderer.setSize(container.clientWidth, container.clientHeight);
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.type = THREE.PCFSoftShadowMap;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.05;
      container.appendChild(renderer.domElement);
      rendererRef.current = renderer;

      const controls = new OrbitControls(camera, renderer.domElement);
      controls.enableDamping = true;
      controls.dampingFactor = 0.08;
      controls.maxPolarAngle = Math.PI * 0.495;
      controls.minDistance = 40;
      controls.maxDistance = 5000;
      controlsRef.current = controls;

      // Lights
      const ambient = new THREE.AmbientLight(0xffffff, palette.ambientIntensity);
      scene.add(ambient);
      ambientLightRef.current = ambient;

      const hemi = new THREE.HemisphereLight(
        palette.hemiSky,
        palette.hemiGround,
        0.55
      );
      scene.add(hemi);
      hemiLightRef.current = hemi;

      const sun = new THREE.DirectionalLight(palette.sunColor, palette.sunIntensity);
      sun.position.set(350, 500, 280);
      sun.castShadow = true;
      sun.shadow.mapSize.width = 2048;
      sun.shadow.mapSize.height = 2048;
      sun.shadow.bias = -0.0005;
      sun.shadow.normalBias = 0.4;
      scene.add(sun);
      sunLightRef.current = sun;

      let animId = 0;
      const animate = () => {
        animId = requestAnimationFrame(animate);
        controls.update();
        renderer.render(scene, camera);
      };
      animate();

      const ro = new ResizeObserver(() => {
        const w = container.clientWidth;
        const h = Math.max(1, container.clientHeight);
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      });
      ro.observe(container);

      return () => {
        cancelAnimationFrame(animId);
        ro.disconnect();
        controls.dispose();
        renderer.dispose();
        if (renderer.domElement.parentNode === container) {
          container.removeChild(renderer.domElement);
        }
      };
    }, []);

    // Rebuild 3D geometry whenever siteData or geometry-affecting settings change
    const prevSiteRef = useRef<SiteData | null>(null);
    useEffect(() => {
      const scene = sceneRef.current;
      if (!scene) return;

      if (modelGroupRef.current) {
        scene.remove(modelGroupRef.current);
        disposeObject3D(modelGroupRef.current);
        modelGroupRef.current = null;
      }

      if (!siteData) return;

      const group = buildSiteModelGroup(siteData, settings);
      scene.add(group);
      modelGroupRef.current = group;

      // Fit camera only when a new site is loaded
      if (prevSiteRef.current !== siteData) {
        prevSiteRef.current = siteData;
        fitCameraToSite(siteData, 'iso');
      }
    }, [
      siteData,
      settings.theme,
      settings.layers,
      settings.terrainExaggeration,
      settings.baseThickness,
      settings.contourInterval,
      settings.clipToBounds,
    ]);

    // Update theme lighting & background + solar position without rebuilding geometry
    useEffect(() => {
      const scene = sceneRef.current;
      const sun = sunLightRef.current;
      const ambient = ambientLightRef.current;
      const hemi = hemiLightRef.current;
      if (!scene || !sun || !ambient || !hemi) return;

      const palette = THEME_PALETTES[settings.theme];
      scene.background = new THREE.Color(palette.background);
      ambient.intensity = palette.ambientIntensity;
      hemi.color.setHex(palette.hemiSky);
      hemi.groundColor.setHex(palette.hemiGround);
      sun.color.setHex(palette.sunColor);
      sun.castShadow = settings.enableShadows;

      const lat = siteData?.centerLat ?? 37.55;
      const span = siteData
        ? Math.max(siteData.widthMeters, siteData.depthMeters)
        : 600;
      const { altitude, direction } = computeSunPosition(
        lat,
        settings.sunMonth,
        settings.sunHour
      );

      const dist = span * 1.4;
      sun.position.set(
        direction[0] * dist,
        Math.max(40, direction[1] * dist),
        direction[2] * dist
      );

      // Dim sunlight near sunrise/sunset
      const altFactor = Math.max(0.25, Math.min(1, altitude / 0.5));
      sun.intensity = palette.sunIntensity * altFactor;

      const shadowExtent = span * 0.85;
      sun.shadow.camera.left = -shadowExtent;
      sun.shadow.camera.right = shadowExtent;
      sun.shadow.camera.top = shadowExtent;
      sun.shadow.camera.bottom = -shadowExtent;
      sun.shadow.camera.near = 10;
      sun.shadow.camera.far = dist * 3;
      sun.shadow.camera.updateProjectionMatrix();
    }, [
      siteData,
      settings.theme,
      settings.sunMonth,
      settings.sunHour,
      settings.enableShadows,
    ]);

    const formatHour = (h: number) => {
      const hrs = Math.floor(h);
      const mins = Math.round((h - hrs) * 60);
      return `${String(hrs).padStart(2, '0')}:${String(mins).padStart(2, '0')}`;
    };

    return (
      <div className="viewer-wrapper">
        <div ref={containerRef} className="three-canvas-host" />

        {/* Camera & North HUD */}
        {siteData && (
          <div className="viewer-hud-top">
            <div className="camera-presets">
              <button
                type="button"
                onClick={() => fitCameraToSite(siteData, 'iso')}
              >
                Iso
              </button>
              <button
                type="button"
                onClick={() => fitCameraToSite(siteData, 'top')}
              >
                Top
              </button>
              <button
                type="button"
                onClick={() => fitCameraToSite(siteData, 'front')}
              >
                Front
              </button>
              <button
                type="button"
                onClick={() => fitCameraToSite(siteData, 'iso')}
                title="카메라 리셋"
              >
                <RotateCcw size={13} />
              </button>
            </div>

            <div className="viewer-badges">
              <span className="hud-badge">
                <Sun size={13} />
                {settings.sunMonth}월 · {formatHour(settings.sunHour)}
              </span>
              <span className="hud-badge">
                <Compass size={13} /> N (−Z)
              </span>
            </div>
          </div>
        )}

        {/* Empty state */}
        {!siteData && !isLoading && (
          <div className="viewer-empty-state">
            <div className="empty-card">
              <h3>아직 생성된 3D 대지 모델이 없습니다</h3>
              <p>
                지도에서 원하는 사각형 영역을 선택한 뒤{' '}
                <strong>이 영역으로 3D 모델 생성</strong> 버튼을 눌러주세요.
              </p>
            </div>
          </div>
        )}

        {/* Loading overlay */}
        {isLoading && (
          <div className="viewer-loading-overlay">
            <div className="loading-card">
              <div className="spinner" />
              <div className="loading-title">3D 대지 모델 생성 중</div>
              <div className="loading-sub">{loadingMessage}</div>
            </div>
          </div>
        )}
      </div>
    );
  }
);

SiteViewer3D.displayName = 'SiteViewer3D';
