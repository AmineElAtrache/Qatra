import * as THREE from "three";

export function mountWater(canvas: HTMLCanvasElement) {
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setClearColor(0, 0);
  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0xe6f7f6, 0.065);
  const camera = new THREE.PerspectiveCamera(43, 1, 0.1, 100);
  scene.add(new THREE.AmbientLight(0xcdeeff, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 3.3);
  sun.position.set(-5, 9, 5);
  const rim = new THREE.PointLight(0x69daca, 75);
  rim.position.set(4, 3, 2);
  scene.add(sun, rim);

  const surface = new THREE.PlaneGeometry(64, 42, 128, 72);
  surface.rotateX(-Math.PI / 2);
  const water = new THREE.MeshStandardMaterial({
    color: 0x58bfcc, roughness: 0.32, metalness: 0.09, transparent: true, opacity: 0.42,
  });
  const waves = new THREE.Mesh(surface, water);
  waves.position.set(0, -4.8, -9);
  scene.add(waves);
  const vertices = surface.attributes.position;
  const normals = surface.attributes.normal;
  if (vertices instanceof THREE.BufferAttribute) vertices.setUsage(THREE.DynamicDrawUsage);
  if (normals instanceof THREE.BufferAttribute) normals.setUsage(THREE.DynamicDrawUsage);

  const sphere = new THREE.SphereGeometry(1, 32, 24);
  const glaze = new THREE.MeshPhysicalMaterial({
    color: 0x66bcd4, roughness: 0.14, metalness: 0.12, clearcoat: 1, clearcoatRoughness: 0.05,
    transparent: true, opacity: 0.36, depthWrite: false,
  });
  const drops = Array.from({ length: 20 }, (_, i) => {
    const mesh = new THREE.Mesh(sphere, glaze);
    const radius = 0.055 + (i * 7 % 13) * 0.009;
    mesh.scale.set(radius, radius * (1.2 + (i % 3) * 0.12), radius);
    scene.add(mesh);
    return mesh;
  });
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const pointer = new THREE.Vector2();
  function move(event: PointerEvent) {
    if (event.pointerType !== "mouse" || motion.matches) return;
    pointer.set(event.clientX / window.innerWidth * 2 - 1, 1 - event.clientY / window.innerHeight * 2);
  }
  function resize() {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(window.innerWidth, window.innerHeight, false);
  }
  let elapsed = 0;
  let last = performance.now();
  camera.position.set(0, 2, 9);
  function frame(now: number) {
    const delta = Math.min((now - last) / 1000, 0.05);
    last = now;
    elapsed += delta * (motion.matches ? 0.10 : 1);
    if (motion.matches) pointer.set(0, 0);
    const t = elapsed;
    for (let i = 0; i < vertices.count; i++) {
      const a = vertices.getX(i) * 0.74 + vertices.getZ(i) * 0.38 + t * 0.82;
      const b = vertices.getZ(i) * 1.12 - t * 0.69;
      vertices.setY(i, 0.32 * Math.sin(a) + 0.18 * Math.sin(b));
      const nx = -0.2368 * Math.cos(a);
      const nz = -0.1216 * Math.cos(a) - 0.2016 * Math.cos(b);
      const inv = 1 / Math.sqrt(nx * nx + 1 + nz * nz);
      normals.setXYZ(i, nx * inv, inv, nz * inv);
    }
    vertices.needsUpdate = normals.needsUpdate = true;
    drops.forEach((drop, i) => {
      const phase = i * 2.4;
      const z = 2.6 - (i * 7 % 20) * 0.58;
      const halfWidth = (9 - z) * 0.39 * camera.aspect;
      const side = i % 2 ? 1 : -1;
      const edge = 0.78 + (i * 7 % 11) * 0.02;
      drop.position.set(
        side * edge * halfWidth + Math.sin(t * 0.34 + phase) * 0.18,
        -2.6 + (i * 11 % 19) * 0.32 + Math.sin(t * 0.64 + phase) * 0.34, z,
      );
      drop.rotation.z = Math.sin(t * 0.47 + phase) * 0.37;
    });
    const ease = 1 - Math.exp(-3 * delta);
    camera.position.x += (Math.sin(t * 0.18) * 0.46 + pointer.x * 1.2 - camera.position.x) * ease;
    camera.position.y += (2 + Math.cos(t * 0.22) * 0.18 + pointer.y * 0.65 - camera.position.y) * ease;
    camera.lookAt(0, 0.1, -2);
    renderer.render(scene, camera);
  }
  resize();
  window.addEventListener("resize", resize);
  window.addEventListener("pointermove", move, { passive: true });
  renderer.setAnimationLoop(frame);
  return () => {
    renderer.setAnimationLoop(null);
    window.removeEventListener("resize", resize);
    window.removeEventListener("pointermove", move);
    surface.dispose();
    sphere.dispose();
    water.dispose();
    glaze.dispose();
    renderer.dispose();
    renderer.forceContextLoss();
  };
}
