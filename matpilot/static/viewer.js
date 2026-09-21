import * as THREE from "three";
import { OrbitControls } from "/vendor/OrbitControls.js";

const colors = {
  Si: 0x73a6b6,
  C: 0x4c585e,
  Ge: 0x818daf,
  Cu: 0xcf8b6c,
  Al: 0xaab6bf,
  Fe: 0xad7481,
  Na: 0x9692bd,
  Cl: 0x76ab73,
  Mg: 0x87b198,
  O: 0xd3787b,
  Sr: 0x77a598,
  Ti: 0x91a3b7,
};

export function elementColor(element) {
  return "#" + (colors[element] || 0x6a9c9a).toString(16).padStart(6, "0");
}

export function renderStructure(container, summary) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color("#f5f7f8");
  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    preserveDrawingBuffer: true,
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  container.appendChild(renderer.domElement);
  const group = new THREE.Group();
  scene.add(group);
  const vectors = summary.matrix.map((v) => new THREE.Vector3(...v));
  const extent = Math.max(...vectors.map((v) => v.length()));
  const center = vectors
    .reduce((sum, v) => sum.add(v), new THREE.Vector3())
    .multiplyScalar(0.5);
  group.position.copy(center).negate();
  const corners = [];
  for (let x = 0; x <= 1; x++) {
    for (let y = 0; y <= 1; y++) {
      for (let z = 0; z <= 1; z++) {
        corners.push(
          new THREE.Vector3()
            .addScaledVector(vectors[0], x)
            .addScaledVector(vectors[1], y)
            .addScaledVector(vectors[2], z),
        );
      }
    }
  }
  const edges = [];
  for (let i = 0; i < 8; i++) {
    for (let bit = 0; bit < 3; bit++) {
      const j = i ^ (1 << bit);
      if (i < j) edges.push(corners[i], corners[j]);
    }
  }
  const lineGeometry = new THREE.BufferGeometry().setFromPoints(edges);
  group.add(
    new THREE.LineSegments(
      lineGeometry,
      new THREE.LineBasicMaterial({ color: 0xb2c6ca }),
    ),
  );
  const atomGeometry = new THREE.SphereGeometry(
    Math.min(extent * 0.037, 0.3),
    24,
    18,
  );
  const materials = new Map();
  summary.sites.forEach((site) => {
    if (!materials.has(site.element)) {
      materials.set(
        site.element,
        new THREE.MeshStandardMaterial({
          color: colors[site.element] || 0x6a9c9a,
          roughness: 0.35,
          metalness: 0.12,
        }),
      );
    }
    const atom = new THREE.Mesh(atomGeometry, materials.get(site.element));
    const fractional = site.fractional.map((n) => ((n % 1) + 1) % 1);
    atom.position.set(0, 0, 0);
    fractional.forEach((n, index) =>
      atom.position.addScaledVector(vectors[index], n),
    );
    group.add(atom);
  });
  scene.add(new THREE.HemisphereLight(0xffffff, 0xb8c8cc, 3));
  const light = new THREE.DirectionalLight(0xffffff, 3);
  light.position.set(4, 8, 9);
  scene.add(light);
  const camera = new THREE.PerspectiveCamera(38, 1, 0.01, extent * 100);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.minDistance = extent * 0.3;
  controls.maxDistance = extent * 8;
  controls.autoRotate = true;
  controls.autoRotateSpeed = 0.6;
  const reset = () => {
    controls.target.set(0, 0, 0);
    const distance = extent * (container.clientWidth < 430 ? 3.4 : 2.6);
    camera.position.set(distance * 0.8, distance * 0.6, distance);
    controls.update();
  };
  const resize = () => {
    renderer.setSize(container.clientWidth, container.clientHeight);
    camera.aspect = container.clientWidth / container.clientHeight;
    camera.updateProjectionMatrix();
  };
  const observer = new ResizeObserver(resize);
  observer.observe(container);
  reset();
  let frame;
  function animate() {
    controls.update();
    renderer.render(scene, camera);
    frame = requestAnimationFrame(animate);
  }
  animate();
  return {
    reset,
    toggle: () => {
      controls.autoRotate = !controls.autoRotate;
      return controls.autoRotate;
    },
    image: () => renderer.domElement.toDataURL("image/png"),
    dispose: () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      lineGeometry.dispose();
      atomGeometry.dispose();
      materials.forEach((material) => material.dispose());
      group.children
        .filter((item) => item.isLineSegments)
        .forEach((item) => item.material.dispose());
      renderer.dispose();
      renderer.forceContextLoss();
      renderer.domElement.remove();
    },
  };
}
