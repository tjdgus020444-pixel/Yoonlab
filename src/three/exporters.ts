import * as THREE from 'three';
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js';
import { OBJExporter } from 'three/examples/jsm/exporters/OBJExporter.js';
import { STLExporter } from 'three/examples/jsm/exporters/STLExporter.js';

function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * Clone only mesh objects (excluding line segments) when exporting formats like STL.
 */
function buildMeshOnlyGroup(source: THREE.Object3D): THREE.Group {
  const group = new THREE.Group();
  source.updateWorldMatrix(true, true);
  source.traverse((obj) => {
    if (obj instanceof THREE.Mesh && obj.visible) {
      const clone = obj.clone();
      clone.applyMatrix4(obj.matrixWorld);
      group.add(clone);
    }
  });
  return group;
}

export async function exportGLB(
  modelGroup: THREE.Object3D,
  baseName = 'site-model'
): Promise<void> {
  const exporter = new GLTFExporter();
  const result = await exporter.parseAsync(modelGroup, { binary: true });
  const blob = new Blob([result as ArrayBuffer], {
    type: 'model/gltf-binary',
  });
  triggerDownload(blob, `${baseName}.glb`);
}

export function exportOBJ(
  modelGroup: THREE.Object3D,
  baseName = 'site-model'
): void {
  const exporter = new OBJExporter();
  const meshGroup = buildMeshOnlyGroup(modelGroup);
  const text = exporter.parse(meshGroup);
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
  triggerDownload(blob, `${baseName}.obj`);
}

export function exportSTL(
  modelGroup: THREE.Object3D,
  baseName = 'site-model'
): void {
  const exporter = new STLExporter();
  const meshGroup = buildMeshOnlyGroup(modelGroup);
  const result = exporter.parse(meshGroup, { binary: true });
  const buffer =
    result instanceof DataView ? result.buffer : new TextEncoder().encode(result).buffer;
  const blob = new Blob([buffer as ArrayBuffer], {
    type: 'application/octet-stream',
  });
  triggerDownload(blob, `${baseName}.stl`);
}

export function exportPNG(
  canvas: HTMLCanvasElement,
  baseName = 'site-model'
): void {
  canvas.toBlob((blob) => {
    if (blob) triggerDownload(blob, `${baseName}.png`);
  }, 'image/png');
}
