// Lettrine — l'aperçu 3D (three.js). Les maillages arrivent du serveur en base64 (sommets float32, triangles
// uint32), dans le repère de marque_places.py : millimètres, z vers le haut.
import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";

function decoder(b64, Type) {
  const bin = atob(b64);
  const octets = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) octets[i] = bin.charCodeAt(i);
  return new Type(octets.buffer);
}

const BRILLANTS = new Set(["lisere", "plaquette_cadre"]);   // pièces dorées : un peu de reflet

export class Apercu {
  constructor(conteneur) {
    this.conteneur = conteneur;
    this.rendu = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.rendu.setPixelRatio(window.devicePixelRatio);
    conteneur.prepend(this.rendu.domElement);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(28, 1, 1, 6000);
    this.camera.up.set(0, 0, 1);
    this.controles = new OrbitControls(this.camera, this.rendu.domElement);
    this.controles.addEventListener("change", () => this.dessiner());

    const ciel = new THREE.HemisphereLight(0xffffff, 0x9c9282, 1.5);
    ciel.position.set(0, 0, 1);
    const soleil = new THREE.DirectionalLight(0xffffff, 2.0);
    soleil.position.set(-80, -160, 200);
    const appoint = new THREE.DirectionalLight(0xffffff, 0.7);
    appoint.position.set(160, 60, 80);
    this.scene.add(ciel, soleil, appoint);
    this.objets = new THREE.Group();
    this.decor = new THREE.Group();
    this.scene.add(this.objets, this.decor);
    this.vueCourante = null;

    new ResizeObserver(() => this.redimensionner()).observe(conteneur);
    this.redimensionner();
  }

  redimensionner() {
    const l = this.conteneur.clientWidth, h = this.conteneur.clientHeight;
    if (!l || !h) return;
    this.rendu.setSize(l, h, false);
    this.camera.aspect = l / h;
    this.camera.updateProjectionMatrix();
    this.dessiner();
  }

  dessiner() { this.rendu.render(this.scene, this.camera); }

  vider() {
    for (const g of [this.objets, this.decor]) {
      for (const o of [...g.children]) {
        o.traverse((x) => { x.geometry?.dispose(); x.material?.dispose?.(); });
        g.remove(o);
      }
    }
  }

  /** pieces = [{nom, couleur, vue, maillage}] ; vue = "assemble" ou "plat". */
  afficher(pieces, vue, plateau = [256, 256], nouveau = false) {
    const recadrer = nouveau || vue !== this.vueCourante || !this.objets.children.length;
    this.vider();
    for (const p of pieces.filter((x) => x.vue === vue)) {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(decoder(p.maillage.sommets, Float32Array), 3));
      g.setIndex(new THREE.BufferAttribute(decoder(p.maillage.triangles, Uint32Array), 1));
      const brillant = BRILLANTS.has(p.nom);
      const m = new THREE.MeshStandardMaterial({ color: new THREE.Color(p.couleur), flatShading: true,
        roughness: brillant ? 0.35 : 0.62, metalness: brillant ? 0.45 : 0.0 });
      const maille = new THREE.Mesh(g, m);
      maille.name = p.nom;
      this.objets.add(maille);
    }
    if (vue === "plat") this.plateau(plateau);
    if (recadrer) this.recentrer(vue);
    this.vueCourante = vue;
    this.dessiner();
  }

  plateau([l, p]) {
    const fond = new THREE.Mesh(new THREE.PlaneGeometry(l, p),
      new THREE.MeshStandardMaterial({ color: 0x3a3a3c, roughness: 0.9 }));
    fond.position.set(l / 2, p / 2, -0.05);
    const grille = new THREE.GridHelper(l, l / 16, 0x555558, 0x48484b);
    grille.rotation.x = Math.PI / 2;
    grille.position.set(l / 2, p / 2, 0.01);
    this.decor.add(fond, grille);
  }

  recentrer(vue = this.vueCourante) {
    const boite = new THREE.Box3().setFromObject(this.objets);       // cadré sur les pièces (pas sur tout le plateau)
    if (boite.isEmpty()) return;
    const centre = boite.getCenter(new THREE.Vector3());
    const taille = boite.getSize(new THREE.Vector3()).length();
    const d = taille / (2 * Math.tan((this.camera.fov * Math.PI) / 360)) * (vue === "plat" ? 1.3 : 1.05);
    const dir = vue === "plat" ? new THREE.Vector3(0, -0.45, 1) : new THREE.Vector3(-0.32, -1, 0.42);
    this.camera.position.copy(centre).addScaledVector(dir.normalize(), d);
    this.controles.target.copy(centre);
    this.camera.near = d / 50; this.camera.far = d * 20;
    this.camera.updateProjectionMatrix();
    this.controles.update();
    this.dessiner();
  }
}
