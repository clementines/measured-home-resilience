import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

export type UpgradeState = {
  solar_kw: number;
  battery_kwh: number;
  water_gal: number;
  food_kcal: number;
  hydroponics_m2: number;
  bunker: boolean;
  generator_kw: number;
};

type MeshPayload = {
  positions: number[];
  indices: number[];
  groups: Record<string, [number, number]>;
};

export class HomeViewer {
  private renderer: THREE.WebGLRenderer;
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private controls: OrbitControls;
  private root = new THREE.Group();
  private upgrades = new THREE.Group();
  private raycaster = new THREE.Raycaster();
  private pointer = new THREE.Vector2();
  private roofY = 5.2;
  placeMode: "solar" | "battery" | "bunker" | "hydroponics" | null = null;
  onPlace: ((kind: string, x: number, z: number) => void) | null = null;
  private placements: { kind: string; x: number; z: number }[] = [];

  private host: HTMLElement;

  constructor(host: HTMLElement) {
    this.host = host;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color("#8aa0a8");
    this.camera = new THREE.PerspectiveCamera(50, 1, 0.1, 500);
    this.camera.position.set(28, 22, 28);
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    host.appendChild(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.scene.add(new THREE.HemisphereLight(0xf4efe4, 0x445544, 1.1));
    const sun = new THREE.DirectionalLight(0xfff2d2, 1.4);
    sun.position.set(20, 40, 10);
    this.scene.add(sun);
    this.scene.add(this.root);
    this.scene.add(this.upgrades);
    this.renderer.domElement.addEventListener("pointerdown", (ev) => this.handlePointer(ev));
    window.addEventListener("resize", () => this.resize());
    this.resize();
    this.tick();
  }

  resize() {
    const w = this.host.clientWidth || 800;
    const h = this.host.clientHeight || 600;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
  }

  loadMesh(mesh: MeshPayload) {
    this.root.clear();
    this.placements = [];
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(mesh.positions, 3));
    geometry.setIndex(mesh.indices);
    geometry.computeVertexNormals();
    const colors: Record<string, number> = {
      parcel: 0x6f7d62,
      yard: 0x8b9a74,
      front_yard: 0x93a56f,
      side_yard: 0x7f9168,
      back_yard: 0x6f845c,
      driveway: 0x6d6a64,
      sidewalk: 0xc8c2b4,
      deck: 0xb08968,
      fence: 0x5c5346,
      walls: 0xd8c3a0,
      roof: 0x6b3a2a,
      ridges: 0xf2efe6,
      ground: 0x8b9a74,
    };
    for (const [name, range] of Object.entries(mesh.groups)) {
      const part = geometry.clone();
      part.setIndex(mesh.indices.slice(range[0], range[0] + range[1]));
      part.computeVertexNormals();
      this.root.add(
        new THREE.Mesh(
          part,
          new THREE.MeshStandardMaterial({
            color: colors[name] ?? 0xcccccc,
            roughness: 0.82,
            metalness: 0.02,
            side: THREE.DoubleSide,
          }),
        ),
      );
    }
    const box = new THREE.Box3().setFromObject(this.root);
    const size = box.getSize(new THREE.Vector3()).length();
    this.roofY = Math.max(3.2, box.max.y + 0.08);
    this.camera.position.set(size * 0.7, size * 0.55, size * 0.7);
    this.controls.target.set(0, 2, 0);
  }

  renderUpgrades(state: UpgradeState) {
    this.upgrades.clear();
    const solarSpots = this.placements.filter((p) => p.kind === "solar");
    if (state.solar_kw > 0) {
      const panels = Math.max(1, Math.round(state.solar_kw / 0.4));
      for (let i = 0; i < panels; i++) {
        const panel = new THREE.Mesh(
          new THREE.BoxGeometry(1.6, 0.06, 1.0),
          new THREE.MeshStandardMaterial({ color: 0x1b2a4a, metalness: 0.4, roughness: 0.3 }),
        );
        const spot = solarSpots[Math.min(i, Math.max(0, solarSpots.length - 1))];
        if (spot) {
          panel.position.set(spot.x + (i % 3) * 1.7, this.roofY, spot.z + Math.floor(i / 3) * 1.15);
        } else {
          panel.position.set(-3 + (i % 4) * 1.7, this.roofY, -1.5 + Math.floor(i / 4) * 1.15);
        }
        panel.rotation.x = -0.35;
        this.upgrades.add(panel);
      }
    }
    this.placeMarker("battery", state.battery_kwh > 0, new THREE.BoxGeometry(1.2, 1.6, 0.5), 0x2f4f3a, 6.5, 0.8, 2);
    this.placeMarker("bunker", state.bunker, new THREE.BoxGeometry(4, 1.2, 3), 0x5a564c, -7, -0.4, 4);
    if (state.hydroponics_m2 > 0) {
      this.placeMarker(
        "hydroponics",
        true,
        new THREE.BoxGeometry(Math.max(2, state.hydroponics_m2), 1.4, 2),
        0x7ea36a,
        7,
        0.7,
        -3,
      );
    }
  }

  private placeMarker(
    kind: string,
    enabled: boolean,
    geometry: THREE.BufferGeometry,
    color: number,
    fallbackX: number,
    y: number,
    fallbackZ: number,
  ) {
    if (!enabled) return;
    const mesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color, transparent: kind === "hydroponics", opacity: 0.9 }));
    const spot = [...this.placements].reverse().find((p) => p.kind === kind);
    mesh.position.set(spot ? spot.x : fallbackX, y, spot ? spot.z : fallbackZ);
    this.upgrades.add(mesh);
  }

  private handlePointer(ev: PointerEvent) {
    if (!this.placeMode || !this.onPlace) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointer, this.camera);
    const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    const hit = new THREE.Vector3();
    if (this.raycaster.ray.intersectPlane(plane, hit)) {
      this.placements.push({ kind: this.placeMode, x: hit.x, z: hit.z });
      this.onPlace(this.placeMode, hit.x, hit.z);
    }
  }

  private tick = () => {
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    requestAnimationFrame(this.tick);
  };
}
