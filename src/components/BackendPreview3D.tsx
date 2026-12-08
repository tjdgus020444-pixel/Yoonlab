import React, { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import type { SiteAnalysisResponse } from '../services/backendApi';

interface BackendPreview3DProps {
  analysis: SiteAnalysisResponse | null;
  isLoading: boolean;
}

export const BackendPreview3D: React.FC<BackendPreview3DProps> = ({
  analysis,
  isLoading,
}) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<THREE.Scene | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const groupRef = useRef<THREE.Group | null>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf5f5f5);
    sceneRef.current = scene;

    const camera = new THREE.PerspectiveCamera(
      42,
      host.clientWidth / Math.max(1, host.clientHeight),
      4,
      6000
    );
    camera.position.set(380, 310, 380);
    cameraRef.current = camera;

    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(host.clientWidth, host.clientHeight);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    host.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI * 0.49;
    controlsRef.current = controls;

    scene.add(new THREE.AmbientLight(0xffffff, 0.55));
    const dir = new THREE.DirectionalLight(0xffffff, 1.25);
    dir.position.set(320, 480, 260);
    dir.castShadow = true;
    dir.shadow.mapSize.set(2048, 2048);
    scene.add(dir);

    let raf = 0;
    const loop = () => {
      raf = requestAnimationFrame(loop);
      controls.update();
      renderer.render(scene, camera);
    };
    loop();

    const ro = new ResizeObserver(() => {
      const w = host.clientWidth;
      const h = Math.max(1, host.clientHeight);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    });
    ro.observe(host);

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement);
      }
    };
  }, []);

  useEffect(() => {
    const scene = sceneRef.current;
    const camera = cameraRef.current;
    const controls = controlsRef.current;
    if (!scene || !camera || !controls) return;

    if (groupRef.current) {
      scene.remove(groupRef.current);
      groupRef.current.traverse((obj) => {
        if (obj instanceof THREE.Mesh || obj instanceof THREE.LineSegments) {
          obj.geometry?.dispose();
          if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose());
          else obj.material?.dispose();
        }
      });
      groupRef.current = null;
    }

    const preview = analysis?.preview_mesh;
    if (!analysis || !preview) return;

    const group = new THREE.Group();

    const addMeshLayer = (
      positions: number[] | undefined,
      color: number,
      castShadow = false,
      addEdges = false,
      depthBias = 0
    ) => {
      if (!positions || positions.length === 0) return;
      const geo = new THREE.BufferGeometry();
      geo.setAttribute(
        'position',
        new THREE.Float32BufferAttribute(positions, 3)
      );
      geo.computeVertexNormals();
      const mat = new THREE.MeshStandardMaterial({
        color,
        roughness: 0.85,
        metalness: 0.04,
        side: THREE.DoubleSide,
        polygonOffset: depthBias !== 0,
        polygonOffsetFactor: depthBias,
        polygonOffsetUnits: depthBias,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.castShadow = castShadow;
      mesh.receiveShadow = true;
      group.add(mesh);

      if (addEdges) {
        const edgeGeo = new THREE.EdgesGeometry(geo, 30);
        const edgeMat = new THREE.LineBasicMaterial({
          color: 0x262626,
          transparent: true,
          opacity: 0.35,
        });
        group.add(new THREE.LineSegments(edgeGeo, edgeMat));
      }
    };

    // Strictly the 11 architectural site model layers:
    // Parcels, Roads, Sidewalks, Rivers, Sea, Greenery, Curbs, Buildings,
    // RoadMarkings_White, RoadMarkings_Yellow, Railways_Bridges
    addMeshLayer(preview.terrain.positions, 0xebebeb, false, false, 0);          // 일반 필지
    addMeshLayer(preview.greenery.positions, 0xc9d8c1, false, false, 0);         // 녹지(산)
    addMeshLayer(preview.water?.positions, 0xb6d3e8, false, false, 0);           // 하천
    addMeshLayer(preview.sea?.positions, 0xd4dde5, false, false, 0);             // 바다
    addMeshLayer(preview.roads.positions, 0x767b82, false, false, 0);            // 도로
    addMeshLayer(preview.sidewalks?.positions, 0x3e4249, false, false, 0);       // 인도
    addMeshLayer(preview.curbs?.positions, 0x9aa0a8, false, false, -1);          // 연석
    addMeshLayer(preview.centerlines?.positions, 0xf2c230, false, false, -2);    // 도로표시(노랑색)
    addMeshLayer(preview.road_markings?.positions, 0xffffff, false, false, -2);  // 도로표시(흰색)
    addMeshLayer(preview.railways_bridges?.positions, 0x5c6068, true, true, 0);  // 철도/교량
    addMeshLayer(preview.buildings.positions, 0xffffff, true, true, 0);          // 건물

    scene.add(group);
    groupRef.current = group;

    const span = Math.max(analysis.width_meters, analysis.depth_meters, 150);
    controls.target.set(0, 8, 0);
    camera.position.set(span * 0.72, span * 0.62, span * 0.72);
    controls.update();
  }, [analysis]);

  return (
    <div className="mono-preview-wrapper">
      <div ref={hostRef} className="mono-preview-host" />
      <div className="mono-preview-label">
        3D PREVIEW · ORIGIN (0, 0, 0) · METERS
      </div>
      {!analysis && !isLoading && (
        <div className="mono-preview-empty">
          지도에서 사각형 영역을 선택하고 분석을 실행하면<br />
          고해상도 지형·등고선·병합 도로·압출 건물이 여기에 표시됩니다.
        </div>
      )}
      {isLoading && (
        <div className="mono-preview-loading">
          <div className="mono-spinner" />
          <span>고해상도 DEM · OSM · 경계 클리핑 3D 생성 중...</span>
        </div>
      )}
    </div>
  );
};
