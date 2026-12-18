import * as THREE from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

export function mountOrchard(canvas: HTMLCanvasElement) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  const scene = new THREE.Scene();
  const camera = new THREE.OrthographicCamera(-5, 5, 5, -5, 0.1, 50);
  const sun = new THREE.DirectionalLight(0xfff3ce, 2.3);
  sun.position.set(-4, 9, 5);
  scene.add(sun, new THREE.HemisphereLight(0xe9fcff, 0xf4c49a, 1.8));

  function slab(y: number, height: number, color: number) {
    const tile = new THREE.Mesh(new RoundedBoxGeometry(6.6, height, 5.6, 4, 0.12),
      new THREE.MeshStandardMaterial({ color }));
    tile.position.y = y;
    scene.add(tile);
  }
  slab(-0.65, 0.4, 0xa55e3a);
  slab(-0.37, 0.34, 0xd69457);
  slab(-0.12, 0.26, 0x92bb54);

  // Batch repeated orchard details into one draw call per shape.
  const form = new THREE.Object3D();
  function batch(geometry: THREE.BufferGeometry, count: number) {
    const mesh = new THREE.InstancedMesh(geometry, new THREE.MeshStandardMaterial({ roughness: 0.85 }), count);
    scene.add(mesh);
    let index = 0;
    return (x: number, y: number, z: number, w: number, h: number, d: number, color: number) => {
      form.position.set(x, y, z);
      form.scale.set(w, h, d);
      form.updateMatrix();
      mesh.setMatrixAt(index, form.matrix);
      mesh.setColorAt(index++, new THREE.Color(color));
    };
  }
  const ball = batch(new THREE.IcosahedronGeometry(1, 1), 20 * 10);
  const box = batch(new THREE.BoxGeometry(), 30);
  for (let i = 0; i < 5; i++) {
    const x = (i - 2) * 1.26;
    box(x, 0.025, 0, 0.85, 0.04, 5.05, 0x739842);
    box(x + 0.22, 0.07, 0, 0.055, 0.05, 5.25, 0x127594);
    for (let j = 0; j < 4; j++) {
      const z = (j - 1.5) * 1.28;
      const y = 0.83 + Math.sin(i * 7 + j * 2) * 0.09;
      box(x, 0.32, z, 0.12, 0.56, 0.12, 0x764627);
      ball(x + 0.1, 0.06, z, 0.52, 0.016, 0.42, 0x4a7639);
      ball(x, y, z, 0.5, 0.52, 0.49, 0x217346);
      ball(x - 0.18, y + 0.15, z + 0.08, 0.35, 0.4, 0.35, 0x419143);
      ball(x + 0.14, y + 0.26, z, 0.32, 0.33, 0.36, 0x5d9f38);
      for (let k = 0; k < 6; k++) {
        const a = k * 2.4 + i + j;
        const lift = 0.16 + 0.22 * Math.sin(k * 4 + i);
        const r = Math.sqrt(0.26 - lift * lift);
        ball(x + r * Math.cos(a), y + lift, z + r * Math.sin(a), 0.085, 0.09, 0.085, 0xff7605);
      }
    }
  }
  const profile = Array.from({ length: 49 }, (_, i) => {
    const angle = Math.PI * i / 48;
    return new THREE.Vector2(0.66 * Math.sin(angle) * (1 + 0.43 * Math.cos(angle)), -Math.cos(angle));
  });
  const drop = new THREE.Mesh(new THREE.LatheGeometry(profile, 64),
    new THREE.MeshPhysicalMaterial({ color: 0x058bdf, clearcoat: 1, roughness: 0.16, metalness: 0.12 }));
  scene.add(drop);
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let time = 0;
  const clock = new THREE.Timer();
  function render(now: number) {
    clock.update(now);
    if (!motion.matches) time += Math.min(clock.getDelta(), 0.05);
    drop.position.y = 2.75 + 0.14 * Math.sin(time * 1.6);
    camera.position.set(7 + Math.sin(time * 0.36) * 0.8, 7, 10);
    camera.lookAt(0, 0.82, 0);
    renderer.render(scene, camera);
  }
  const resize = new ResizeObserver(() => {
    const { clientWidth: w, clientHeight: h } = canvas;
    if (!w || !h) return;
    const half = Math.max(4.75, 3.8 * w / h);
    camera.left = -half;
    camera.right = half;
    camera.top = half * h / w;
    camera.bottom = -camera.top;
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.setSize(w, h, false);
  });
  resize.observe(canvas);
  const visibility = new IntersectionObserver(([entry]) => renderer.setAnimationLoop(entry.isIntersecting ? render : null));
  visibility.observe(canvas);
  return () => {
    visibility.disconnect();
    resize.disconnect();
    renderer.setAnimationLoop(null);
    clock.dispose();
    scene.traverse(object => {
      if (object instanceof THREE.Mesh) {
        object.geometry.dispose();
        object.material.dispose();
      }
      if (object instanceof THREE.InstancedMesh) object.dispose();
    });
    renderer.dispose();
    renderer.forceContextLoss();
  };
}
