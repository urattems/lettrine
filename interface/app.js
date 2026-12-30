// Lettrine — l'interface. JavaScript simple, sans bibliothèque (à part three.js pour l'aperçu 3D).
// Tout passe par le petit serveur local (lettrine_app.py) : /api/...
import { Apercu } from "/apercu3d.js";

// ---------------------------------------------------------------------------
// État de la page
// ---------------------------------------------------------------------------
const S = {
  textes: null, langue: localStorage.getItem("lettrine.langue") || "fr",
  schema: {}, ordre: [], reglages: {}, origine: {}, enregistres: "", fichierReglages: "",
  polices: [], plaquettes: {}, plans: [], bambu: false, dossierBase: "",
  invites: [], choisi: -1, nomListe: "", listeNonSauvee: false, bornes: {},
  analyse: { version: 0, resultats: {}, total: 0, fait: 0 },
  apercu: null, vue: "assemble", erreurApercu: "",
};
const $ = (s, el = document) => el.querySelector(s);
const el = (tag, attrs = {}, ...enfants) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const x of enfants.flat()) if (x != null) e.append(x instanceof Node ? x : document.createTextNode(x));
  return e;
};

// ---------------------------------------------------------------------------
// Textes (français / anglais) : interface/textes.json
// ---------------------------------------------------------------------------
function t(cle, vars = {}) {
  let s = S.textes[S.langue]?.[cle] ?? S.textes.fr[cle] ?? cle;
  for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, v);
  return s;
}
const aT = (cle) => (S.textes[S.langue]?.[cle] ?? S.textes.fr[cle]) !== undefined;

/** Les alertes du générateur sont écrites en français : traduites ligne à ligne si l'interface est en anglais.
 *  Les noms de réglages (prenom_position_y...) sont remplacés par leur libellé (« Hauteur du prénom sur la lettre »). */
function traduire(message) {
  if (!message) return message;
  let texte = String(message);
  if (S.langue === "en") texte = texte.split("\n").map((ligne) => {
    const m = ligne.match(/^(\s*-\s*)?(.*)$/);
    let corps = m[2];
    for (const [motif, remplacement] of S.textes.alertes_en) {
      const re = new RegExp(motif);
      if (re.test(corps)) { corps = corps.replace(re, remplacement); break; }
    }
    return (m[1] || "") + corps;
  }).join("\n");
  return texte.replace(/\b[a-z]+(?:_[a-z0-9]+)+\b/g, (cle) => (aT(`champ.${cle}`) ? `« ${t(`champ.${cle}`)} »` : cle));
}

function appliquerTextes() {
  document.documentElement.lang = S.langue;
  document.querySelectorAll("[data-t]").forEach((e) => { e.textContent = t(e.dataset.t); });
  document.querySelectorAll("[data-t-placeholder]").forEach((e) => { e.placeholder = t(e.dataset.tPlaceholder); });
  $("#langue").value = S.langue;
}

// ---------------------------------------------------------------------------
// Appels au serveur
// ---------------------------------------------------------------------------
async function api(route, donnees) {
  const r = await fetch(route, donnees === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(donnees) });
  const rep = await r.json().catch(() => ({ erreur: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(rep.erreur || `HTTP ${r.status}`);
  return rep;
}
function toast(message, erreur = false) {
  const e = el("div", { class: "toast" + (erreur ? " erreur" : "") }, message);
  $("#toasts").append(e);
  setTimeout(() => e.remove(), erreur ? 7000 : 3500);
}
const lireFichier = (f, texte = false) => new Promise((ok, ko) => {
  const r = new FileReader();
  r.onload = () => ok(texte ? r.result : r.result.split(",")[1]);
  r.onerror = ko;
  texte ? r.readAsText(f, "utf-8") : r.readAsDataURL(f);
});
function telecharger(nom, contenu, type) {
  const a = el("a", { href: URL.createObjectURL(new Blob([contenu], { type })), download: nom });
  document.body.append(a); a.click(); a.remove();
}

// ---------------------------------------------------------------------------
// Les réglages : les plus utiles en clair, le reste dans « Réglages avancés »
// ---------------------------------------------------------------------------
const mm = (min, max, pas, extra = {}) => ({ min, max, pas, unite: "mm", ...extra });
const pc = (min, max, pas) => ({ min, max, pas, unite: "%", echelle: 100 });
const avecPlaquette = (r) => r.socle_decor === "plaquette";
const GROUPES = [
  { id: "imprimante", ouvert: true, genre: "imprimante" },
  { id: "texte", ouvert: true, champs: [
    { cle: "socle_ligne1", genre: "multiligne" },
    { cle: "socle_ligne2", genre: "coeur" },
    { cle: "socle_decor", genre: "choix", options: ["plaquette", "gravure"] },
    { cle: "plaquette_modele", genre: "plaquettes", si: avecPlaquette },
    { cle: "police_ligne1", genre: "police" },
    { cle: "socle_hauteur_ligne1", ...mm(4, 12, 0.1) },
    { cle: "police_ligne2", genre: "police" },
    { cle: "socle_hauteur_ligne2", ...mm(3, 9, 0.1) } ] },
  { id: "lettre", champs: [
    { cle: "police_lettre", genre: "police" },
    { cle: "hauteur_lettre", ...mm(40, 100, 1) },
    { cle: "lettre_tient_sur_socle", genre: "case" },
    { cle: "lettre_queue_entiere", genre: "case" },
    { cle: "epaisseur_lettre", ...mm(3, 10, 0.5) },
    { cle: "ratio_poche", ...pc(0.1, 0.6, 0.05) },
    { cle: "initiales_espace", genre: "choix", options: ["premiere", "toutes"] },
    { cle: "initiales_tiret", genre: "choix", options: ["toutes", "premiere"] },
    { cle: "initiale_sans_accent", genre: "case" },
    { cle: "tiret_initiales", genre: "case" } ] },
  { id: "prenom", champs: [
    { cle: "police_prenom", genre: "police" },
    { cle: "prenom_casse", genre: "choix", options: ["tel_quel", "majuscule_initiale", "minuscule"] },
    { cle: "prenom_taille_ratio", ...pc(0.25, 0.6, 0.01) },
    { cle: "prenom_epaisseur", ...mm(2, 5, 0.1) },
    { cle: "prenom_position_y", ...pc(0.2, 0.8, 0.01) },
    { cle: "prenom_debord_max", ...mm(0, 30, 0.1) },
    { cle: "production_prenoms", genre: "choix", options: ["lisere", "uni", "groupes"] },
    { cle: "lisere_largeur", ...mm(0.4, 2, 0.1), si: (r) => r.production_prenoms === "lisere" } ] },
  { id: "socle", champs: [
    { cle: "socle_largeur", ...mm(50, 110, 1) },
    { cle: "socle_profondeur", ...mm(25, 60, 0.5) },
    { cle: "socle_hauteur_arriere", ...mm(17, 40, 0.5) },
    { cle: "socle_hauteur_avant", ...mm(3, 15, 0.5) },
    { cle: "socle_plat", ...mm(11, 25, 0.5) },
    { cle: "socle_arrondi", ...mm(0, 3, 0.1) },
    { cle: "socle_conge", ...mm(0, 5, 0.1) },
    { cle: "socle_chanfrein_dessous", ...mm(0, 3, 0.1) } ] },
  { id: "emboitement", champs: [
    { cle: "jeu_poche", ...mm(0, 0.3, 0.01) },
    { cle: "jeu_mortaise", ...mm(0, 0.3, 0.01) },
    { cle: "jeu_plaquette", ...mm(0, 0.3, 0.01), si: avecPlaquette },
    { cle: "tenon_epaule", genre: "case" },
    { cle: "tenon_largeur", ...mm(8, 30, 0.5) },
    { cle: "tenon_longueur", ...mm(6, 20, 0.5) } ] },
  { id: "couleurs", genre: "couleurs" },
  { id: "avances", genre: "avances" },
];
const EN_CLAIR = new Set(GROUPES.flatMap((g) => (g.champs || []).map((c) => c.cle)).concat(["couleurs"]));
const CURSEURS = GROUPES.flatMap((g) => (g.champs || []).filter((c) => c.min !== undefined));

// --- « Mon imprimante » : une couleur à la fois, ou plusieurs (AMS) ---------------------------------------
// Une seule couleur = aucune pièce en deux couleurs : prénom sans liseré, texte gravé dans le socle (pas de plaquette).
const imprimanteMono = (r) => r.production_prenoms !== "lisere" && r.socle_decor !== "plaquette";
function choisirImprimante(mono) {
  localStorage.setItem("lettrine.imprimante", mono ? "mono" : "ams");
  if (mono) {
    if (S.reglages.production_prenoms === "lisere") S.reglages.production_prenoms = "uni";
    S.reglages.socle_decor = "gravure";
  } else {
    S.reglages.production_prenoms = "lisere";
    S.reglages.socle_decor = "plaquette";
  }
  changer("socle_decor", S.reglages.socle_decor, { refaire: true });
}
function blocImprimante() {
  const mono = imprimanteMono(S.reglages);
  const demande = !localStorage.getItem("lettrine.imprimante");
  const bouton = (estMono, titre, detail) => el("button", { type: "button",
    class: "choix-imprimante" + (mono === estMono ? " choisi" : ""), onclick: () => choisirImprimante(estMono) },
    el("strong", {}, t(titre)), el("small", {}, t(detail)));
  return [demande ? el("p", { class: "question" }, t("imprimante_question")) : null,
    el("div", { class: "deux-choix" }, bouton(false, "imprimante_ams", "imprimante_ams_detail"),
      bouton(true, "imprimante_mono", "imprimante_mono_detail"))];
}
const CHOIX = { plinthe_mode: ["si_besoin", "lettre", "pleine"], ilot_mode: ["deplacer", "pont"],
  production_rangeur_lettres: ["sparrow", "grille"], production_rangeur_prenoms: ["sparrow", "grille"],
  ...Object.fromEntries(GROUPES.flatMap((g) => (g.champs || []).filter((c) => c.options).map((c) => [c.cle, c.options]))) };
const estPolice = (cle) => /^(police_|autre_police)/.test(cle);

function libelle(cle) { return aT(`champ.${cle}`) ? t(`champ.${cle}`) : cle; }
function aide(cle) {
  if (aT(`aide.${cle}`)) return t(`aide.${cle}`);
  return EN_CLAIR.has(cle) ? "" : S.schema[cle]?.aide || "";   // réglages avancés : le commentaire de config.toml
}
const memeValeur = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function changer(cle, valeur, { refaire = false } = {}) {
  S.reglages[cle] = valeur;
  if (cle === "socle_arrondi" && S.reglages.socle_chanfrein_dessous > valeur) {   // le chanfrein suit l'arrondi
    S.reglages.socle_chanfrein_dessous = valeur; refaire = true;
  }
  marquerModifie();
  const bloc = document.querySelector(`.reglage[data-cle="${cle}"]`);
  bloc?.classList.toggle("change", !memeValeur(valeur, S.origine[cle]));
  if (refaire || ["socle_decor", "production_prenoms"].includes(cle)) dessinerReglages();
  else if (bloc && (cle === "socle_ligne1" || cle === "socle_ligne2")) {
    const exemple = !!valeur && valeur === S.origine[cle];
    bloc.classList.toggle("exemple", exemple);
    bloc.querySelector(".note-exemple")?.toggleAttribute("hidden", !exemple);
  }
  planifierApercu();
  planifierAnalyse();
  planifierBornes();
}

// Les curseurs ne vont pas au-delà de ce que les autres réglages permettent (le serveur essaie les valeurs).
let minuterieBornes;
function planifierBornes(delai = 500) {
  clearTimeout(minuterieBornes);
  minuterieBornes = setTimeout(async () => {
    try {
      const { bornes } = await api("/api/bornes", { reglages: S.reglages,
        curseurs: CURSEURS.map((c) => [c.cle, c.min, c.max, c.pas]) });
      S.bornes = bornes;
      document.querySelectorAll("[data-borne]").forEach((e) => {
        const def = CURSEURS.find((c) => c.cle === e.dataset.borne), b = bornes[e.dataset.borne];
        if (!def || !b) return;
        const ech = def.echelle || 1, aff = (x) => Math.round(x * ech * 1000) / 1000;
        e.min = aff(b[0]); e.max = aff(b[1]);
      });
    } catch { /* réglage illisible : rien à resserrer */ }
  }, delai);
}

function marquerModifie() {
  $("#modifie").hidden = JSON.stringify(S.reglages) === S.enregistres;
  $("#modifie").title = t("reglages_modifies");
}

function blocReglage(def) {
  const { cle } = def;
  const v = S.reglages[cle];
  const tete = el("div", { class: "tete" },
    el("span", { class: "etiquette" }, libelle(cle), libelle(cle) === cle ? null : null),
    el("button", { class: "remettre", title: `${t("remettre")} (${t("par_defaut", { v: JSON.stringify(S.origine[cle]) })})`,
      onclick: () => changer(cle, structuredClone(S.origine[cle]), { refaire: true }) }, "↺"));
  if (libelle(cle) === cle) tete.firstChild.classList.add("cle");
  const bloc = el("div", { class: "reglage" + (memeValeur(v, S.origine[cle]) ? "" : " change"), "data-cle": cle,
    "data-cherche": `${cle} ${libelle(cle)} ${aide(cle)}`.toLowerCase() });
  const genre = def.genre || genreAuto(cle);
  if (genre !== "case") bloc.append(tete);
  bloc.append(controle(def, genre));
  if (cle === "socle_ligne1" || cle === "socle_ligne2") {             // texte d'exemple : on pense à le changer
    const exemple = !!v && v === S.origine[cle];
    bloc.classList.toggle("exemple", exemple);
    bloc.append(el("div", { class: "note-exemple", hidden: !exemple }, t("texte_exemple")));
  }
  const a = aide(cle);
  if (a) bloc.append(el("div", { class: "aide" }, a));
  if (aT(`survol.${cle}`)) bloc.title = t(`survol.${cle}`);
  return bloc;
}

function genreAuto(cle) {
  const type = S.schema[cle]?.type;
  if (type === "bool") return "case";
  if (CHOIX[cle]) return "choix";
  if (estPolice(cle)) return "police";
  if (type === "int" || type === "float") return "nombre";
  if (type === "list") return "liste";
  return "texte";
}

function controle(def, genre) {
  const { cle } = def;
  const v = S.reglages[cle];
  switch (genre) {
    case "case":
      return el("label", { class: "case" },
        el("input", { type: "checkbox", checked: !!v, onchange: (e) => changer(cle, e.target.checked) }),
        el("span", {}, libelle(cle)));
    case "choix": {
      const s = el("select", { onchange: (e) => changer(cle, e.target.value) },
        ...CHOIX[cle].map((o) => el("option", { value: o, selected: o === v },
          aT(`opt.${cle}.${o}`) ? t(`opt.${cle}.${o}`) : o)));
      return s;
    }
    case "multiligne":
      return el("textarea", { rows: 2, title: t("deux_lignes"), oninput: (e) => changer(cle, e.target.value) }, v);
    case "coeur": {
      const champ = el("input", { type: "text", value: v, oninput: (e) => changer(cle, e.target.value) });
      return el("div", { class: "avec-bouton" }, champ, el("button", { title: t("coeur"), type: "button", onclick: () => {
        const p = champ.selectionStart ?? champ.value.length;
        champ.value = champ.value.slice(0, p) + "♥" + champ.value.slice(p);
        changer(cle, champ.value); champ.focus();
      } }, "♥"));
    }
    case "plaquettes":
      return el("div", { class: "vignettes" }, ...Object.entries(S.plaquettes).map(([n, p]) =>
        el("button", { type: "button", class: "vignette" + (Number(n) === v ? " choisi" : ""),
          onclick: () => changer(cle, Number(n), { refaire: true }) },
          svgPlaquette(p), aT(`opt.plaquette_modele.${n}`) ? t(`opt.plaquette_modele.${n}`) : p.nom)));
    case "police":
      return choixPolice(cle);
    case "liste":
      return el("input", { type: "text", value: JSON.stringify(v), onchange: (e) => {
        try { changer(cle, JSON.parse(e.target.value)); } catch { e.target.closest(".reglage").classList.add("invalide"); }
      } });
    case "texte":
      return el("input", { type: "text", value: v, oninput: (e) => changer(cle, e.target.value) });
    default:
      return curseur(def);
  }
}

function curseur(def) {
  const { cle } = def;
  const type = S.schema[cle]?.type;
  const ech = def.echelle || 1;
  const versAffiche = (x) => Math.round(x * ech * 1000) / 1000;
  const depuisAffiche = (x) => {
    const n = Number(String(x).replace(",", ".")) / ech;
    return type === "int" ? Math.round(n) : Math.round(n * 10000) / 10000;
  };
  const nombre = el("input", { type: "number", step: def.pas ? def.pas * ech : "any", value: versAffiche(S.reglages[cle]) });
  if (def.min === undefined) {                                       // réglage avancé : juste la case
    nombre.addEventListener("change", () => changer(cle, depuisAffiche(nombre.value)));
    return el("div", { class: "curseur" }, el("span"), el("div", { class: "nombre" }, nombre));
  }
  // bornes : celles du réglage, resserrées sur ce que les autres réglages permettent (voir /api/bornes)
  const [bmin, bmax] = S.bornes[cle] || [def.min, def.max];
  const glisse = el("input", { type: "range", min: versAffiche(bmin), max: versAffiche(bmax), step: def.pas * ech,
    value: versAffiche(S.reglages[cle]), "data-borne": cle });
  nombre.min = versAffiche(bmin); nombre.max = versAffiche(bmax); nombre.dataset.borne = cle;
  glisse.addEventListener("input", () => { nombre.value = glisse.value; changer(cle, depuisAffiche(glisse.value)); });
  nombre.addEventListener("change", () => {
    if (nombre.value === "") return;
    const n = Math.min(Number(nombre.max), Math.max(Number(nombre.min), Number(String(nombre.value).replace(",", "."))));
    if (Number.isFinite(n)) nombre.value = n;
    glisse.value = nombre.value; changer(cle, depuisAffiche(nombre.value));
  });
  return el("div", { class: "curseur" }, glisse,
    el("div", { class: "nombre" }, nombre, el("span", { class: "unite" }, def.unite || "")));
}

function svgPlaquette(p) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "-34 -13.5 68 27");
  const forme = (d, couleur, contour) => {
    const c = document.createElementNS(ns, "path");
    c.setAttribute("d", d); c.setAttribute("fill", couleur); c.setAttribute("fill-rule", "evenodd");
    if (contour) { c.setAttribute("stroke", "#8a847a"); c.setAttribute("stroke-width", "0.5"); }
    svg.append(c);
  };
  forme(p.contour, "#ffffff", true);
  if (p.decor) forme(p.decor, couleurHex("plaquette_cadre"), false);
  return svg;
}

// --- le choix d'une police : chaque nom écrit dans sa propre police ---------------------------------------
const familleCss = (fichier) => "LP-" + fichier.replace(/[^A-Za-z0-9]/g, "_");
function chargerPolicesCss() {
  let style = $("#polices-css");
  if (!style) { style = el("style", { id: "polices-css" }); document.head.append(style); }
  style.textContent = S.polices.map((p) =>
    `@font-face{font-family:"${familleCss(p.fichier)}";src:url("/fonts/${encodeURIComponent(p.fichier)}");font-display:swap}`).join("\n");
}
function choixPolice(cle) {
  const v = S.reglages[cle];
  const info = S.polices.find((p) => p.fichier === v);
  const bouton = el("button", { type: "button", style: `font-family:"${familleCss(v || "")}", serif` },
    info ? info.nom : (v || "—"), el("small", {}, "▾"));
  const boite = el("div", { class: "choix-police" }, bouton);
  bouton.addEventListener("click", (e) => {
    e.stopPropagation();
    document.querySelectorAll(".menu-polices").forEach((m) => m.remove());
    const exemple = cle.startsWith("police_ligne") || cle.startsWith("autre") ? (S.reglages.socle_ligne1.split("\n")[0] || "Camille")
      : cle === "police_lettre" ? "A B J Q" : (S.invites[S.choisi]?.prenom || t("police_exemple"));
    const menu = el("div", { class: "menu-polices" },
      cle === "autre_police_ligne1" ? el("button", { type: "button", onclick: () => changer(cle, "", { refaire: true }) }, "—") : null,
      ...S.polices.map((p) => el("button", { type: "button", class: p.fichier === v ? "choisi" : "",
        onclick: () => changer(cle, p.fichier, { refaire: true }) },
        el("span", { class: "exemple", style: `font-family:"${familleCss(p.fichier)}"` }, exemple),
        el("small", {}, p.nom + (p.variable ? ` · ${t("police_variable")}` : "")))),
      el("button", { type: "button", class: "ajouter", onclick: () => { S.policePour = cle; $("#f-police").click(); } },
        t("police_ajouter")));
    boite.append(menu);
  });
  return boite;
}
document.addEventListener("click", () => document.querySelectorAll(".menu-polices").forEach((m) => m.remove()));

async function ajouterPolice(fichier) {
  try {
    const rep = await api("/api/police", { nom: fichier.name, donnees: await lireFichier(fichier) });
    S.polices = rep.polices;
    chargerPolicesCss();
    toast(t("police_ajoutee", { nom: rep.fichier }));
    if (S.policePour) changer(S.policePour, rep.fichier, { refaire: true });
    else dessinerReglages();
  } catch (e) { toast(traduire(e.message), true); }
  S.policePour = null;
}

// --- les couleurs ---------------------------------------------------------------------------------------
const couleurHex = (cle) => (S.reglages.couleurs?.[cle] || "gris #CCCCCC").split(" ").pop();
function blocCouleurs() {
  const c = S.reglages.couleurs;
  const lignes = Object.keys(c).map((k) => {
    const [nom, hex] = [c[k].slice(0, c[k].lastIndexOf(" ")), c[k].split(" ").pop()];
    const maj = (n, h) => changer("couleurs", { ...S.reglages.couleurs, [k]: `${n.trim() || "couleur"} ${h.toUpperCase()}` });
    const champNom = el("input", { type: "text", value: nom, title: t("nom_couleur") });
    const choix = el("input", { type: "color", value: hex });
    choix.addEventListener("input", () => maj(champNom.value, choix.value));
    champNom.addEventListener("change", () => maj(champNom.value, choix.value));
    return el("div", { class: "couleur reglage", "data-cherche": `${k} ${t("coul." + k)} couleur color`.toLowerCase() },
      el("span", {}, aT(`coul.${k}`) ? t(`coul.${k}`) : k), choix, champNom);
  });
  return [el("p", { class: "aide-groupe" }, t("couleurs_aide")), ...lignes];
}

// --- « Réglages avancés » : tout le reste, rangé comme dans config.toml ----------------------------------
function blocAvances() {
  const sections = {};
  for (const cle of S.ordre) {
    if (EN_CLAIR.has(cle)) continue;
    (sections[S.schema[cle].section] ||= []).push(cle);
  }
  return [el("p", { class: "aide-groupe" }, t("avances_aide")),
    ...Object.entries(sections).map(([sec, cles]) => el("details", { class: "sous-groupe" },
      el("summary", {}, aT(`sec.${sec}`) ? t(`sec.${sec}`) : sec),
      el("div", { class: "contenu" }, ...cles.map((cle) => blocReglage({ cle })))))];
}

function dessinerReglages() {
  const zone = $("#reglages");
  const ouverts = new Set([...zone.querySelectorAll("details[open]")].map((d) => d.dataset.id));
  const defile = zone.scrollTop;
  zone.replaceChildren(...GROUPES.map((g) => {
    const contenu = g.genre === "couleurs" ? blocCouleurs() : g.genre === "avances" ? blocAvances()
      : g.genre === "imprimante" ? blocImprimante()
      : g.champs.filter((c) => !c.si || c.si(S.reglages)).map(blocReglage);
    const d = el("details", { class: "groupe", "data-id": g.id, open: ouverts.size ? ouverts.has(g.id) : !!g.ouvert },
      el("summary", {}, t(`g_${g.id}`)), el("div", { class: "contenu" }, ...contenu));
    return d;
  }));
  zone.querySelectorAll(".sous-groupe").forEach((d, i) => { d.dataset.id = "av" + i; if (ouverts.has(d.dataset.id)) d.open = true; });
  zone.scrollTop = defile;
  filtrerReglages();
  $("#fichier-reglages").textContent = t("fichier_reglages", { chemin: S.fichierReglages });
}

function filtrerReglages() {
  const q = $("#chercher").value.trim().toLowerCase();
  document.querySelectorAll("#reglages .reglage").forEach((b) => { b.hidden = q && !b.dataset.cherche.includes(q); });
  if (q) document.querySelectorAll("#reglages details").forEach((d) => {
    d.open = [...d.querySelectorAll(".reglage")].some((b) => !b.hidden);
  });
}

// ---------------------------------------------------------------------------
// La liste des invités
// ---------------------------------------------------------------------------
function normaliser(l) {
  return { prenom: String(l.prenom || "").trim().replace(/\s+/g, " "), categorie: l.categorie || "",
    quantite: Math.max(1, parseInt(l.quantite, 10) || 1) };
}
// même règle que lettrine_app.groupe : F, Femmes, woman... = femmes ; H, garçon, boy... = hommes ; le reste = tous
const HOMMES = new Set(["homme", "garcon", "h", "m", "masculin", "man", "men", "boy", "male", "monsieur", "mr"]);
const FEMMES = new Set(["femme", "fille", "f", "feminin", "woman", "women", "girl", "female", "madame", "mme", "mrs", "ms"]);
function groupe(cat) {
  let c = String(cat || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim().toLowerCase().replace(/\.$/, "");
  if (c.length > 3 && c.endsWith("s")) c = c.slice(0, -1);
  return HOMMES.has(c) ? "hommes" : FEMMES.has(c) ? "femmes" : "tous";
}
const cleCouleur = (sorte, g) => (g === "tous" ? sorte : `${sorte}_${g}`);

function definirListe(liste, nom, { garder = true } = {}) {
  S.invites = liste.map(normaliser).filter((l) => l.prenom);
  S.nomListe = nom || "";
  S.choisi = S.invites.length ? 0 : -1;
  dessinerListe(); planifierAnalyse(0); planifierApercu(0);
  if (garder) garderListe();
}

// La liste en cours (corrections comprises) est gardée par le serveur à chaque changement : on la retrouve au
// prochain lancement, et fermer la fenêtre par erreur ne fait rien perdre.
let minuterieGarde;
function garderListe() {
  S.listeNonSauvee = true;
  clearTimeout(minuterieGarde);
  minuterieGarde = setTimeout(async () => {
    try {
      await api("/api/liste_en_cours", { invites: S.invites, nom: S.nomListe });
      S.listeNonSauvee = false;
    } catch { /* le serveur ne répond plus : l'alerte de fermeture le signalera */ }
  }, 600);
}

function dessinerListe() {
  const ul = $("#liste");
  $("#liste-vide").hidden = S.invites.length > 0;
  $("#nom-liste").textContent = S.invites.length
    ? t("liste_chargee", { nom: S.nomListe || "—", n: S.invites.reduce((a, l) => a + l.quantite, 0) }) : t("aucune_liste");
  ul.replaceChildren(...S.invites.map((l, i) => {
    const r = S.analyse.resultats[l.prenom];
    let pastille;
    if (!r) pastille = el("span", { class: "pastille attente" }, "…");
    else if (r.etat === "erreur") pastille = el("span", { class: "pastille erreur", title: t("pastille_erreur") }, "!");
    else if (r.etat === "remarques") pastille = el("span", { class: "pastille remarques",
      title: t("pastille_remarques", { n: r.alertes.length }) }, String(r.alertes.length));
    else pastille = el("span", { class: "pastille ok", title: t("pastille_ok") }, "✓");
    return el("li", { class: i === S.choisi ? "choisi" : "", onclick: () => choisir(i) },
      el("span", { class: "cat", style: `background:${couleurHex(cleCouleur("lettre", groupe(l.categorie)))}`,
        title: l.categorie || t("cat_tous") }),
      el("span", { class: "ini" }, r?.initiales || ""),
      el("span", { class: "nom" }, l.prenom),
      l.quantite > 1 ? el("span", { class: "qte" }, `×${l.quantite}`) : null,
      pastille,
      el("button", { class: "retirer", title: t("retirer"), onclick: (e) => { e.stopPropagation(); retirer(i); } }, "×"));
  }));
  const e = S.analyse;
  const res = Object.values(e.resultats);
  $("#analyse").textContent = !S.invites.length ? "" : e.fait < e.total ? t("analyse_en_cours", e)
    : t("analyse_finie", { ok: res.filter((r) => r.etat === "ok").length, rem: res.filter((r) => r.etat === "remarques").length,
      err: res.filter((r) => r.etat === "erreur").length });
  $("#b-meme-couleur").hidden = !S.invites.some((l) => groupe(l.categorie) !== "tous");
  if (S.vue === "liste") dessinerTouteLaListe();
}

function choisir(i) {
  S.choisi = i; dessinerListe(); planifierApercu(0);
  if (S.vue === "liste") changerVue("assemble");
}
function retirer(i) {
  S.invites.splice(i, 1);
  if (S.choisi >= S.invites.length) S.choisi = S.invites.length - 1;
  dessinerListe(); planifierApercu(0); garderListe();
}

/** Une liste lue par le serveur : chargée, avec un avertissement si elle semble mal lue. */
function recevoirListe(rep) {
  definirListe(rep.liste, rep.nom);
  for (const a of rep.avertissements || []) toast(t(`liste_${a}`), true);
}
async function ouvrirListe(fichier) {
  try {
    recevoirListe(await api("/api/liste", { nom: fichier.name, donnees: await lireFichier(fichier) }));
  } catch (e) { toast(t("liste_illisible", { msg: traduire(e.message) }), true); }
}

// ---------------------------------------------------------------------------
// L'aperçu (avec un petit délai anti-rafale) et l'analyse de toute la liste
// ---------------------------------------------------------------------------
let minuterieApercu, numeroApercu = 0, minuterieAnalyse, suiviAnalyse;
function planifierApercu(delai = 350) {
  clearTimeout(minuterieApercu);
  minuterieApercu = setTimeout(rafraichirApercu, delai);
}
async function rafraichirApercu() {
  const invite = S.invites[S.choisi];
  $("#scene-vide").hidden = !!invite;
  if (!invite) { S.apercu = null; vue3d.vider(); vue3d.dessiner(); dessinerDetails(); return; }
  const n = ++numeroApercu;
  $("#calcul").hidden = false;
  try {
    const rep = await api("/api/apercu", { prenom: invite.prenom, categorie: invite.categorie, reglages: S.reglages });
    if (n !== numeroApercu) return;
    const nouveau = S.apercu?.prenom !== rep.prenom;            // autre prénom : on recadre la vue
    S.apercu = rep; S.erreurApercu = "";
    document.querySelectorAll(".reglage.invalide").forEach((b) => b.classList.remove("invalide"));
    if (rep.pieces.length) vue3d.afficher(rep.pieces, S.vue === "plat" ? "plat" : "assemble", rep.plateau, nouveau);
    else { vue3d.vider(); vue3d.dessiner(); }
  } catch (e) {
    if (n !== numeroApercu) return;
    S.erreurApercu = e.message;
    document.querySelectorAll(".reglage").forEach((b) => b.classList.toggle("invalide",
      !!b.dataset.cle && new RegExp(`\\b${b.dataset.cle}\\b`).test(e.message)));
  } finally {
    if (n === numeroApercu) $("#calcul").hidden = true;
  }
  dessinerErreur(); dessinerDetails();
}

function dessinerErreur() {
  const b = $("#bandeau-erreur");
  const msg = S.erreurApercu;
  const reglage = /^Configuration invalide/.test(msg);
  b.hidden = !msg;
  b.textContent = msg ? (reglage ? t("erreur_reglages") + "\n" : t("erreur_prenom", { msg: "" })) + traduire(msg) : "";
}

function planifierAnalyse(delai = 1200) {
  clearTimeout(minuterieAnalyse);
  minuterieAnalyse = setTimeout(async () => {
    if (!S.invites.length) { dessinerListe(); return; }
    try {
      const prenoms = S.invites.map((l) => l.prenom);
      const { version } = await api("/api/analyser", { prenoms, reglages: S.reglages });
      S.analyse = { version, resultats: {}, total: new Set(prenoms).size, fait: 0 };   // un doublon compte une fois
      dessinerListe();
      clearInterval(suiviAnalyse);
      suiviAnalyse = setInterval(async () => {
        const e = await api(S.vue === "liste" ? "/api/analyse?faces=1" : "/api/analyse").catch(() => null);
        if (!e || e.version !== version) { clearInterval(suiviAnalyse); return; }
        S.analyse = e; dessinerListe();
        if (e.fait >= e.total) clearInterval(suiviAnalyse);
      }, 600);
    } catch { /* réglage invalide : le bandeau de l'aperçu le dit déjà */ }
  }, delai);
}

function dessinerDetails() {
  const zone = $("#details");
  const i = S.choisi, invite = S.invites[i];
  if (!invite) { zone.replaceChildren(); return; }
  const maj = (champ, valeur) => {
    invite[champ] = valeur;
    dessinerListe(); garderListe();
    if (champ !== "quantite") { planifierApercu(150); planifierAnalyse(); }
    if (champ === "prenom") dessinerDetails();
  };
  const nom = el("input", { class: "nom", type: "text", value: invite.prenom });
  nom.addEventListener("change", () => { if (nom.value.trim()) maj("prenom", nom.value.trim().replace(/\s+/g, " ")); });
  const cat = el("select", { onchange: (e) => maj("categorie", e.target.value) },
    ...[["", "cat_tous"], ["femme", "cat_femme"], ["homme", "cat_homme"]].map(([v, k]) =>
      el("option", { value: v, selected: groupeCat(invite.categorie) === v }, t(k))));
  const qte = el("input", { class: "qte", type: "number", min: 1, value: invite.quantite,
    onchange: (e) => maj("quantite", Math.max(1, parseInt(e.target.value, 10) || 1)) });
  const ligne = el("div", { class: "ligne-detail" },
    el("label", {}, t("detail_prenom"), nom), el("label", {}, t("categorie"), cat), el("label", {}, t("detail_quantite"), qte));

  const a = S.apercu && S.apercu.prenom === invite.prenom ? S.apercu : null;
  const mesures = el("div", { class: "mesures" });
  const alertes = el("ul", { class: "alertes" });
  if (a && a.infos) {
    const inf = a.infos;
    const m = (k, v) => mesures.append(el("div", {}, el("span", {}, t(k) + " : "), el("b", {}, v)));
    m("detail_initiales", a.initiales);
    m("detail_largeur", `${inf.largeur_prenom} mm`);
    m("detail_reduction", `${Math.round(inf.reduction * 100)} %`);
    m("detail_accroche", `${Math.round(inf.recouvrement)} mm²`);
  }
  if (a) {
    for (const [police, cars] of Object.entries(a.absents || {}))
      for (const c of cars) alertes.append(el("li", { class: "erreur" }, t("absent", { police: nomPolice(police), car: c })));
    for (const p of a.problemes || []) alertes.append(el("li", { class: "erreur" }, traduire(p)));
    for (const x of a.alertes || []) alertes.append(ligneAlerte(x, invite));
    for (const [police, cars] of Object.entries(a.absents_socle || {}))
      for (const c of cars) alertes.append(el("li", { class: "erreur" }, t("absent_socle", { police: nomPolice(police), car: c })));
    if (!alertes.children.length) alertes.append(el("li", { class: "ok" }, t("detail_rien")));
    if (a.infos?.nb_ilots) alertes.append(el("li", { class: "info" }, t("info_ilots", { n: a.infos.nb_ilots })));
  }
  zone.replaceChildren(ligne, mesures, alertes);
}
const groupeCat = (c) => ({ hommes: "homme", femmes: "femme" })[groupe(c)] || "";

/** Une remarque : un texte, ou {texte, actions} avec un bouton par correction possible. */
function ligneAlerte(x, invite) {
  const texte = typeof x === "string" ? x : x.texte;
  const li = el("li", { class: "attention" }, el("span", {}, traduire(texte)));
  for (const act of (typeof x === "string" ? [] : x.actions || [])) {
    let libelle, faire;
    if (act.reglage) {
      const opt = `opt.${act.reglage}.${act.valeur}`;
      libelle = aT(`act.${act.reglage}`) ? t(`act.${act.reglage}`) : aT(opt) ? t(opt) : t("corriger_reglage", { reglage: libelle_(act.reglage) });
      faire = () => { changer(act.reglage, act.valeur, { refaire: true }); toast(t("corrige")); };
    } else if (act.prenom) {
      libelle = t("garder_prenom", { p: act.prenom });
      faire = () => {
        const ancien = invite.prenom;
        S.invites.forEach((l) => { if (l.prenom === ancien) l.prenom = act.prenom; });
        dessinerListe(); garderListe(); planifierApercu(0); planifierAnalyse(200); dessinerDetails();
      };
    } else if (act.couper) {
      libelle = t("couper_deux_lignes");
      faire = () => changer("socle_ligne1", S.reglages.socle_ligne1.split("\n").map((l) =>
        l.trim() === act.couper ? couperAuMilieu(l) : l).join("\n"), { refaire: true });
    }
    if (libelle) li.append(el("button", { type: "button", class: "corriger", onclick: faire }, libelle));
  }
  return li;
}
const libelle_ = (cle) => libelle(cle);
/** « Mariage de Zoé & Hugo — 2026 » -> coupé à l'espace le plus proche du milieu. */
function couperAuMilieu(ligne) {
  const milieu = ligne.length / 2;
  let meilleur = -1;
  for (let i = 0; i < ligne.length; i++) if (ligne[i] === " " && (meilleur < 0 || Math.abs(i - milieu) < Math.abs(meilleur - milieu))) meilleur = i;
  return meilleur < 0 ? ligne : ligne.slice(0, meilleur).trimEnd() + "\n" + ligne.slice(meilleur + 1).trimStart();
}
const nomPolice = (f) => S.polices.find((p) => p.fichier === f)?.nom || f;

// ---------------------------------------------------------------------------
// Les vues
// ---------------------------------------------------------------------------
function changerVue(vue) {
  S.vue = vue;
  document.querySelectorAll("#onglets [data-vue]").forEach((b) => b.classList.toggle("actif", b.dataset.vue === vue));
  $("#plans").hidden = vue !== "plateau";
  $("#toute-liste").hidden = vue !== "liste";
  if (vue === "plateau") {
    $("#plans").replaceChildren(el("p", { class: "info" }, S.plans.length ? t("plateau_info", { dossier: S.dossierGenere || "" })
      : t("plateau_vide")), ...S.plans.map((p) => el("figure", {}, el("img", { src: p.url, alt: p.nom, loading: "lazy" }),
      el("figcaption", {}, `${p.dossier} / ${p.nom}`))));
  } else if (vue === "liste") {
    dessinerTouteLaListe();
    api("/api/analyse?faces=1").then((e) => {
      if (e.version === S.analyse.version) { S.analyse = e; dessinerTouteLaListe(); }
    }).catch(() => {});
  }
  else if (S.apercu?.pieces?.length) vue3d.afficher(S.apercu.pieces, vue, S.apercu.plateau);
}

// --- « Toute la liste » : tous les marque-places de face, à la même échelle, remarques visibles d'un coup ----
function dessinerTouteLaListe() {
  const zone = $("#toute-liste");
  if (zone.hidden) return;
  const res = S.analyse.resultats;
  const vus = new Set();
  const cartes = [];
  let demi = 40, haut = 80;
  for (const r of Object.values(res)) if (r.face) { demi = Math.max(demi, r.face.demi); haut = Math.max(haut, r.face.haut); }
  S.invites.forEach((l, i) => {
    if (vus.has(l.prenom)) return;
    vus.add(l.prenom);
    const r = res[l.prenom];
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `${-demi} ${-haut} ${2 * demi} ${haut + 4}`);
    if (r?.face) {
      const forme = (d, couleur) => {
        const p = document.createElementNS(ns, "path");
        p.setAttribute("d", d); p.setAttribute("fill", couleur); p.setAttribute("fill-rule", "evenodd");
        p.setAttribute("stroke", "#00000070"); p.setAttribute("stroke-width", "0.4");
        svg.append(p);
      };
      const g = groupe(l.categorie);
      const socle = document.createElementNS(ns, "rect");
      socle.setAttribute("x", -S.reglages.socle_largeur / 2); socle.setAttribute("y", 0);
      socle.setAttribute("width", S.reglages.socle_largeur); socle.setAttribute("height", 3);
      socle.setAttribute("fill", couleurHex("socle")); socle.setAttribute("stroke", "#00000033"); socle.setAttribute("stroke-width", "0.4");
      svg.append(socle);
      forme(r.face.lettre, couleurHex(cleCouleur("lettre", g)));
      forme(r.face.nom, couleurHex(S.reglages.production_prenoms === "groupes" ? cleCouleur("prenom", g) : "prenom"));
      if (S.reglages.production_prenoms === "lisere") svg.lastChild.setAttribute("stroke", couleurHex("lisere")),
        svg.lastChild.setAttribute("stroke-width", "0.8");
    }
    const etat = !r ? "attente" : r.etat;
    const remarques = r ? (r.erreur === "police" ? [t("pastille_erreur")] : r.erreur ? [r.erreur]
      : r.alertes.map((x) => traduire(typeof x === "string" ? x : x.texte))) : [];
    cartes.push(el("button", { type: "button", class: `carte ${etat}`, onclick: () => choisir(i), title: remarques.join("\n") },
      svg, el("span", { class: "nom" }, l.prenom + (l.quantite > 1 ? ` ×${l.quantite}` : "")),
      remarques.length ? el("span", { class: "remarques" }, remarques[0] + (remarques.length > 1 ? ` (+${remarques.length - 1})` : "")) : null));
  });
  zone.replaceChildren(el("p", { class: "info" }, S.invites.length ? t("toute_liste_info") : t("liste_vide")),
    el("div", { class: "cartes" }, ...cartes));
}

// ---------------------------------------------------------------------------
// Enregistrer / ouvrir des réglages
// ---------------------------------------------------------------------------
async function enregistrer(chemin) {
  try {
    const rep = await api("/api/reglages/enregistrer", { reglages: S.reglages, chemin });
    S.enregistres = JSON.stringify(S.reglages);
    S.fichierReglages = rep.chemin;
    marquerModifie(); dessinerReglages();
    toast(t("reglages_enregistres", { chemin: rep.chemin }));
  } catch (e) { toast(traduire(e.message), true); }
}
async function enregistrerSous() {
  try {
    const { chemin } = await api("/api/choisir", { genre: "enregistrer", titre: t("enregistrer_sous") });
    if (chemin === null) {                                     // pas de boîte de dialogue : on télécharge le fichier
      const { texte } = await api("/api/reglages/toml", { reglages: S.reglages });
      telecharger("mes_reglages.toml", texte, "application/toml");
    } else if (chemin) await enregistrer(chemin);
  } catch (e) { toast(traduire(e.message), true); }
}
async function ouvrirReglages(fichier) {
  try {
    const rep = await api("/api/reglages/lire", { texte: await lireFichier(fichier, true) });
    S.reglages = rep.reglages;
    marquerModifie(); dessinerReglages(); planifierApercu(0); planifierAnalyse(0);
    toast(t("reglages_charges", { nom: fichier.name }));
  } catch (e) { toast(traduire(e.message), true); }
}

// ---------------------------------------------------------------------------
// « Tout générer »
// ---------------------------------------------------------------------------
let suiviGeneration;
function ouvrirGeneration() {
  const d = $("#d-generer");
  const n = S.invites.reduce((a, l) => a + l.quantite, 0);
  $("#gen-resume").textContent = S.invites.length ? t("gen_resume", { n, p: new Set(S.invites.map((l) => l.prenom)).size })
    : t("gen_liste_vide");
  $("#gen-lancer").disabled = !S.invites.length;
  // un dossier neuf et daté pour chaque fête, dans Documents\Lettrine (ou à côté du dernier choisi)
  const base = localStorage.getItem("lettrine.base") || S.dossierBase;
  const date = new Date().toISOString().slice(0, 10);
  const nom = (S.nomListe || "").replace(/\.\w+$/, "").replace(/[<>:"/\\|?*]/g, "_").trim();
  $("#gen-dossier").value = `${base}\\${date}${nom ? " " + nom : ""}`;
  verifierDossier();
  $("#gen-bambu-ligne").hidden = !S.bambu;
  $("#gen-sans-bambu").hidden = S.bambu;
  const erreurs = Object.values(S.analyse.resultats).filter((r) => r.etat === "erreur").length;
  $("#gen-avertissement").hidden = !erreurs;
  $("#gen-avertissement").textContent = t("gen_a_corriger", { n: erreurs });
  $("#gen-progression").hidden = true; $("#gen-ouvrir").hidden = true; $("#gen-notice").hidden = true;
  $("#gen-arreter").hidden = true; $("#gen-lancer").hidden = false;
  d.showModal();
}
/** Le dossier contient déjà des pièces : on proposerait de mélanger deux fêtes. */
let minuterieDossier;
function verifierDossier() {
  clearTimeout(minuterieDossier);
  minuterieDossier = setTimeout(async () => {
    const chemin = $("#gen-dossier").value.trim();
    const zone = $("#gen-dossier-plein");
    if (!chemin) { zone.hidden = true; return; }
    try {
      const e = await api("/api/dossier_etat", { chemin });
      zone.hidden = !e.stl;
      if (e.stl) zone.replaceChildren(el("span", {}, t("gen_dossier_plein", { n: e.stl })),
        el("button", { type: "button", class: "bouton petit", onclick: () => { $("#gen-dossier").value = e.libre; verifierDossier(); } },
          t("gen_dossier_neuf")));
    } catch { zone.hidden = true; }
  }, 250);
}
async function lancerGeneration() {
  const dossier = $("#gen-dossier").value.trim();
  const parent = dossier.replace(/[\\/][^\\/]*$/, "");
  if (parent && parent !== dossier) localStorage.setItem("lettrine.base", parent);
  try {
    await api("/api/generer", { invites: S.invites, reglages: S.reglages, dossier, langue: S.langue,
      plateaux: S.bambu && $("#gen-bambu").checked });
  } catch (e) { toast(traduire(e.message), true); return; }
  $("#gen-progression").hidden = false; $("#gen-lancer").hidden = true; $("#gen-arreter").hidden = false;
  clearInterval(suiviGeneration);
  suiviGeneration = setInterval(async () => {
    const e = await api("/api/generation").catch(() => null);
    if (!e) return;
    const part = e.etape === "pieces" ? (e.total ? e.fait / e.total : 0) : 1;
    $("#gen-barre").style.width = `${Math.round(part * 100)}%`;
    let texte = e.etape === "plateaux" ? (e.prenom && e.prenom.cle ? t(e.prenom.cle, e.prenom) : t("gen_plateaux_debut"))
      : e.etape === "notice" ? t("gen_notice") : t("gen_en_cours", e);
    if (e.fini) {
      clearInterval(suiviGeneration);
      texte = e.erreur ? `${t("erreur")} : ${traduire(e.erreur)}` : t(e.arrete ? "gen_arrete" : "gen_fini", { dossier: e.dossier });
      texte += e.messages.map((m) => "\n" + t(m.cle, m)).join("");
      // terminé : plus de « Lancer » ici (il relancerait dans le même dossier) ; « Tout générer » rouvre un dossier neuf
      $("#gen-arreter").hidden = true; $("#gen-ouvrir").hidden = !!e.erreur; $("#gen-lancer").hidden = !e.erreur && !e.arrete;
      $("#gen-notice").hidden = !e.notice;
      S.dossierGenere = e.dossier; S.notice = e.notice;
      if (e.plans?.length) { S.plans = e.plans; $("#onglet-plateau").hidden = false; }
      clearTimeout(minuterieDossier); $("#gen-dossier-plein").hidden = true;
    }
    $("#gen-etat").textContent = texte;
  }, 500);
}

// ---------------------------------------------------------------------------
// Démarrage
// ---------------------------------------------------------------------------
const vue3d = new Apercu($("#scene"));

async function demarrer() {
  S.textes = await (await fetch("/textes.json")).json();
  const d = await api("/api/demarrage");
  for (const r of d.schema) S.schema[r.cle] = r;
  S.ordre = d.schema.map((r) => r.cle);
  Object.assign(S, { reglages: d.reglages, origine: d.origine, polices: d.polices, plaquettes: d.plaquettes,
    plans: d.plans, bambu: d.bambu, dossierBase: d.dossier_base, fichierReglages: d.fichier_reglages });
  S.enregistres = JSON.stringify(S.reglages);
  appliquerTextes(); chargerPolicesCss(); dessinerReglages(); marquerModifie(); planifierBornes(0);
  $("#onglet-plateau").hidden = !S.plans.length;
  if (d.erreur_depart) toast(traduire(d.erreur_depart), true);
  if (d.liste?.length) definirListe(d.liste, d.nom_liste);
  else if (d.liste_sauvee?.invites?.length) {                 // la liste de la dernière fois, corrections comprises
    definirListe(d.liste_sauvee.invites, d.liste_sauvee.nom, { garder: false });
    toast(t("liste_restauree", { nom: d.liste_sauvee.nom || "—", n: S.invites.length }));
  } else definirListe([], "", { garder: false });
  if (!S.invites.length) dessinerDetails();
}

// --- les boutons ---
$("#langue").addEventListener("change", (e) => {
  S.langue = e.target.value; localStorage.setItem("lettrine.langue", S.langue);
  appliquerTextes(); dessinerReglages(); dessinerListe(); dessinerDetails(); dessinerErreur(); marquerModifie();
  if (S.vue === "plateau") changerVue("plateau");
});
$("#b-ouvrir-liste").addEventListener("click", () => $("#f-liste").click());
$("#f-liste").addEventListener("change", (e) => { if (e.target.files[0]) ouvrirListe(e.target.files[0]); e.target.value = ""; });
$("#f-reglages").addEventListener("change", (e) => { if (e.target.files[0]) ouvrirReglages(e.target.files[0]); e.target.value = ""; });
$("#f-police").addEventListener("change", (e) => { if (e.target.files[0]) ajouterPolice(e.target.files[0]); e.target.value = ""; });
$("#b-enregistrer").addEventListener("click", () => enregistrer());
$("#b-enregistrer-sous").addEventListener("click", enregistrerSous);
$("#b-origine").addEventListener("click", () => {
  if (!confirm(t("confirmer_origine"))) return;
  S.reglages = structuredClone(S.origine);
  marquerModifie(); dessinerReglages(); planifierApercu(0); planifierAnalyse(0);
});
$("#chercher").addEventListener("input", filtrerReglages);
$("#form-ajout").addEventListener("submit", (e) => {
  e.preventDefault();
  const p = $("#i-prenom").value.trim().replace(/\s+/g, " ");
  if (!p) return;
  S.invites.push(normaliser({ prenom: p, categorie: $("#i-categorie").value }));
  S.choisi = S.invites.length - 1;
  $("#i-prenom").value = "";
  dessinerListe(); planifierApercu(0); planifierAnalyse(300); garderListe();
  $("#liste").lastElementChild?.scrollIntoView({ block: "nearest" });
});
$("#b-exemple").addEventListener("click", async () => {
  try { const rep = await api("/api/exemple", {}); definirListe(rep.liste, rep.nom); } catch (e) { toast(e.message, true); }
});
$("#b-meme-couleur").addEventListener("click", () => {            // G2 : tout le monde dans la même couleur
  S.invites.forEach((l) => { l.categorie = ""; });
  dessinerListe(); dessinerDetails(); planifierApercu(0); garderListe();
});
$("#b-csv").addEventListener("click", () => {
  const lignes = ["prenom;categorie;quantite", ...S.invites.map((l) => `${l.prenom};${l.categorie};${l.quantite}`)];
  telecharger((S.nomListe || "invites").replace(/\.\w+$/, "") + ".csv", "\uFEFF" + lignes.join("\r\n") + "\r\n", "text/csv");
});
$("#b-vider").addEventListener("click", () => { if (S.invites.length && confirm(t("confirmer_vider"))) definirListe([], ""); });
$("#onglets").addEventListener("click", (e) => { const v = e.target.dataset?.vue; if (v) changerVue(v); });
$("#b-recentrer").addEventListener("click", () => vue3d.recentrer());
$("#b-generer").addEventListener("click", ouvrirGeneration);
$("#gen-lancer").addEventListener("click", lancerGeneration);
$("#gen-arreter").addEventListener("click", () => api("/api/arreter", {}));
$("#gen-fermer").addEventListener("click", () => $("#d-generer").close());
$("#gen-ouvrir").addEventListener("click", () => api("/api/ouvrir_dossier", { chemin: S.dossierGenere }));
$("#gen-notice").addEventListener("click", () => api("/api/ouvrir_dossier", { chemin: S.notice }));
$("#gen-dossier").addEventListener("input", verifierDossier);
$("#gen-choisir").addEventListener("click", async () => {
  const { chemin } = await api("/api/choisir", { genre: "dossier", titre: t("gen_dossier"), initial: $("#gen-dossier").value });
  if (chemin) { $("#gen-dossier").value = chemin.replaceAll("/", "\\"); verifierDossier(); }
  else if (chemin === null) $("#gen-dossier").focus();
});

// --- glisser-déposer : une liste, une police (.ttf/.otf) ou des réglages (.toml), n'importe où dans la fenêtre ---
let profondeurGlisse = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); profondeurGlisse++; $("#voile-depot").hidden = false; });
window.addEventListener("dragleave", () => { if (--profondeurGlisse <= 0) { profondeurGlisse = 0; $("#voile-depot").hidden = true; } });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault(); profondeurGlisse = 0; $("#voile-depot").hidden = true;
  for (const f of e.dataTransfer.files) {
    const ext = f.name.split(".").pop().toLowerCase();
    if (ext === "ttf" || ext === "otf") ajouterPolice(f);
    else if (ext === "toml") ouvrirReglages(f);
    else ouvrirListe(f);
  }
});

// --- le serveur s'arrête tout seul quand la fenêtre est fermée : on lui fait signe ---
// (et il nous passe une liste glissée sur « Lancer Lettrine.bat » pendant que la fenêtre est ouverte)
let alerteServeur = false;
setInterval(() => fetch("/api/signe?page=1").then((r) => r.json()).then((rep) => {
  alerteServeur = false;
  if (rep.liste && (!S.invites.length || confirm(t("remplacer_liste", { nom: rep.liste.nom })))) {
    recevoirListe(rep.liste);
    toast(t("liste_recue", { nom: rep.liste.nom }));
  }
}).catch(() => {
  if (!alerteServeur) toast(t("erreur_serveur"), true);
  alerteServeur = true;
}), 3000);
window.addEventListener("beforeunload", (e) => {
  if (JSON.stringify(S.reglages) !== S.enregistres || S.listeNonSauvee) e.preventDefault();
});

demarrer().catch((e) => { document.body.prepend(el("div", { class: "bandeau-erreur" }, String(e))); });
