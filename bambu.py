#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pilotage de Bambu Studio en ligne de commande (sans ouvrir sa fenêtre).

  python bambu.py calibration                      -> plateau de calibration prêt à imprimer
  python bambu.py plateau fichier1.stl fichier2.stl --nom essai --trancher
  python bambu.py profils                          -> écrit les profils aplatis utilisés (pour contrôle)

Ce que la ligne de commande de Bambu Studio 2.9 sait faire, vérifié avec Bambu Studio 2.9.1
sous Windows : charger des STL, les disposer
(--arrange 1, sans les tourner avec --orient 0), trancher (--slice 0) et exporter un projet
.3mf (avec le G-code si on a tranché). Elle écrit un result.json avec le temps estimé,
les grammes et l'encombrement de chaque objet.

Piège : les profils de Bambu Studio sont en cascade (« inherits »). La ligne de commande
ne remonte PAS la cascade : avec un profil brut, il manque les vitesses, la densité du
filament et le modèle d'imprimante (temps faux, 0 g). On donne donc à Bambu Studio des
profils « aplatis » : toute la cascade fusionnée dans un seul fichier.

Rien ici n'envoie quoi que ce soit à l'imprimante : on produit des fichiers, c'est tout.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np

import marque_places as mp

EXE_CANDIDATS = [
    Path(r"C:\Program Files\Bambu Studio\bambu-studio.exe"),
    Path(r"C:\Program Files (x86)\Bambu Studio\bambu-studio.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Bambu Studio" / "bambu-studio.exe",
]
TYPES = ("machine", "process", "filament")


# -----------------------------------------------------------------------------
# Trouver Bambu Studio et ses profils
# -----------------------------------------------------------------------------
def trouver_exe(cfg: mp.Config) -> Path:
    """L'exécutable de Bambu Studio : celui de config.toml, sinon les emplacements habituels."""
    candidats = [Path(cfg.bambu_exe)] if cfg.bambu_exe else EXE_CANDIDATS
    for c in candidats:
        if c.is_file():
            return c
    raise FileNotFoundError("Bambu Studio introuvable : renseigner bambu_exe dans config.toml")


def _dossiers_profils(exe: Path, type_: str) -> list[Path]:
    """Où chercher un profil, du plus prioritaire au moins prioritaire :
    les profils de l'utilisateur (AppData), puis les profils système livrés avec Bambu Studio."""
    dossiers = []
    user = Path(os.environ.get("APPDATA", "")) / "BambuStudio" / "user"
    if user.is_dir():
        for compte in sorted(user.iterdir()):
            for sous in (compte / type_, compte / type_ / "base"):
                if sous.is_dir():
                    dossiers.append(sous)
    systeme = exe.parent / "resources" / "profiles" / "BBL" / type_
    if systeme.is_dir():
        dossiers.append(systeme)
    return dossiers


_INDEX: dict[tuple, dict[str, Path]] = {}


def _index(exe: Path, type_: str) -> dict[str, Path]:
    """Nom de profil -> fichier. Le premier trouvé gagne (donc ceux de l'utilisateur avant le système)."""
    cle = (str(exe), type_)
    if cle not in _INDEX:
        idx: dict[str, Path] = {}
        for d in _dossiers_profils(exe, type_):
            for f in d.glob("*.json"):
                try:
                    nom = json.loads(f.read_text(encoding="utf-8")).get("name") or f.stem
                except (ValueError, OSError):
                    continue
                idx.setdefault(nom, f)
        _INDEX[cle] = idx
    return _INDEX[cle]


def profil_complet(exe: Path, type_: str, nom: str) -> dict:
    """Le profil `nom` avec toute sa cascade fusionnée (le parent d'abord, l'enfant l'emporte)."""
    idx = _index(exe, type_)
    if nom not in idx:
        raise KeyError(f"profil {type_} introuvable : « {nom} »")
    donnees = json.loads(idx[nom].read_text(encoding="utf-8"))
    parent = donnees.pop("inherits", "")
    base = profil_complet(exe, type_, parent) if parent else {}
    # Les profils système récents (A1…) rangent leurs G-codes dans des « templates » listés sous "include".
    # Sans eux, on retombe sur le G-code générique de fdm_machine_common (pas de vrai nivellement A1).
    for modele in donnees.pop("include", []):
        if modele not in idx:
            raise KeyError(f"modèle {type_} introuvable : « {modele} » (inclus par « {nom} »)")
        gabarit = json.loads(idx[modele].read_text(encoding="utf-8"))
        for cle in ("name", "instantiation", "inherits", "type", "from", "setting_id"):
            gabarit.pop(cle, None)
        base.update(gabarit)
    base.update(donnees)
    base["name"] = nom
    base.setdefault("type", type_)
    base["from"] = "system" if base.get("from", "").lower() == "system" else "User"
    return base


def ecrire_profils(cfg: mp.Config, dossier: Path, process: str | None = None,
                   filament: str | None = None, retouches: dict | None = None) -> tuple[Path, Path, Path]:
    """Écrit les trois profils aplatis (imprimante, process, filament) dans `dossier`.
    `retouches` modifie quelques réglages du process (parois, remplissage...) sans toucher aux profils de l'utilisateur."""
    exe = trouver_exe(cfg)
    dossier.mkdir(parents=True, exist_ok=True)
    machine = profil_complet(exe, "machine", cfg.bambu_imprimante)
    proc = profil_complet(exe, "process", process or cfg.bambu_process)
    fil = profil_complet(exe, "filament", filament or cfg.bambu_filament)
    if retouches:
        proc.update({k: str(v) for k, v in retouches.items()})
        proc["name"] = proc["name"] + " (Lettrine)"
        proc["from"] = "User"
    chemins = []
    for nom, d in (("imprimante", machine), ("process", proc), ("filament", fil)):
        c = dossier / f"{nom}.json"
        c.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        chemins.append(c)
    return tuple(chemins)


# -----------------------------------------------------------------------------
# Faire un plateau
# -----------------------------------------------------------------------------
_STL = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("x", "<u2")])


def poser_stl(source: Path, cible: Path, x: float, y: float, rotation: float = 0.0) -> Path:
    """Copie un STL en le tournant autour de la verticale (degrés) puis en posant le coin avant gauche
    de son encombrement en (x, y) sur le plateau, le dessous à z = 0. La pièce reste à plat.
    Avec arranger=False, Bambu Studio garde cette position telle quelle (vérifié en 2.9.1.70)."""
    brut = Path(source).read_bytes()
    t = np.frombuffer(brut[84:], dtype=_STL).copy()
    v = t["v"].reshape(-1, 3).astype(np.float64)
    if rotation:
        a = np.radians(rotation)
        v[:, :2] = v[:, :2] @ np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])
    v -= [v[:, 0].min() - x, v[:, 1].min() - y, v[:, 2].min()]
    t["v"] = v.reshape(-1, 3, 3).astype(np.float32)
    cible = Path(cible)
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(brut[:80] + np.uint32(len(t)).tobytes() + t.tobytes())
    return cible


def plateau(stls: list[Path], sortie: Path, cfg: mp.Config, trancher: bool = False,
            process: str | None = None, filament: str | None = None, retouches: dict | None = None,
            arranger: bool = True, couleur: str = "") -> dict:
    """
    Dispose les STL sur un plateau de l'A1 et écrit le projet `sortie` (.3mf).
    arranger=True : c'est Bambu Studio qui range. arranger=False : les STL gardent leur position
    (préparée avec poser_stl). Avec trancher=True, le projet contient aussi le G-code (prêt à envoyer
    depuis Bambu Studio) et on récupère le temps et les grammes. Retourne un résumé (dict).
    """
    exe = trouver_exe(cfg)
    sortie = Path(sortie).resolve()
    travail = sortie.parent / f"_{sortie.stem}_bambu"
    if travail.exists():
        shutil.rmtree(travail)
    imp, proc, fil = ecrire_profils(cfg, travail / "profils", process, filament, retouches)
    cmd = [str(exe), "--orient", "0", "--arrange", "1" if arranger else "0",
           "--load-settings", f"{imp};{proc}", "--load-filaments", str(fil),
           "--outputdir", str(travail)]
    if cfg.bambu_plaque:
        cmd += ["--curr-bed-type", cfg.bambu_plaque]
    if couleur:                                   # couleur affichée dans Bambu Studio (« #FFFFFF ») ; sans effet sur le G-code
        cmd += ["--filament-colour", couleur]
    if trancher:
        cmd += ["--slice", "0"]
    cmd += ["--export-3mf", sortie.name] + [str(Path(s).resolve()) for s in stls]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    res_json = travail / "result.json"
    resultat = json.loads(res_json.read_text(encoding="utf-8")) if res_json.exists() else {}
    produit = travail / sortie.name
    if r.returncode != 0 or resultat.get("return_code", -1) != 0 or not produit.exists():
        raise RuntimeError(f"Bambu Studio a échoué (code {r.returncode}) : "
                           f"{resultat.get('error_string', r.stderr.strip() or 'aucun détail')}")
    shutil.move(str(produit), sortie)
    resume = dict(fichier=str(sortie), pieces=len(stls), reparations=_reparations(sortie))
    resume["positions"] = positions_3mf(sortie)
    for p in resultat.get("sliced_plates", []):
        resume["minutes"] = round(p.get("total_predication", 0) / 60)
        resume["grammes"] = round(sum(f.get("total_used_g", 0) for f in p.get("filaments", [])), 1)
        resume["objets"] = [dict(nom=Path(o["name"]).name, largeur=round(o["bbox"]["width"], 1),
                                 profondeur=round(o["bbox"]["depth"], 1), hauteur=round(o["bbox"]["height"], 2))
                            for o in p.get("objects", [])]
        resume["alerte"] = p.get("warning_message", "")
    return resume


def _reparations(projet: Path) -> dict:
    """Ce que Bambu Studio a dû réparer à l'import, pièce par pièce (lu dans le .3mf).
    Tout à zéro = maillages importés tels quels, sans avertissement."""
    import re
    with zipfile.ZipFile(projet) as z:
        xml = z.read("Metadata/model_settings.config").decode("utf-8")
    total = {}
    for m in re.finditer(r'<mesh_stat ([^/]*)/>', xml):
        for cle, val in re.findall(r'(\w+)="(\d+)"', m.group(1)):
            if cle != "face_count":
                total[cle] = total.get(cle, 0) + int(val)
    return total


def positions_3mf(projet: Path) -> dict[str, tuple]:
    """Encombrement réel de chaque pièce sur le plateau, relu dans le .3mf : nom -> (xmin, ymin, xmax, ymax).
    (Sans « arranger », result.json ne donne pas les positions : on les recalcule ici.)"""
    import xml.etree.ElementTree as ET

    def matrice(attr: str | None) -> np.ndarray:        # convention 3MF : point ligne × matrice 4×3
        t = np.array((attr or "1 0 0 0 1 0 0 0 1 0 0 0").split(), float)
        return np.vstack([t.reshape(4, 3).T, [0, 0, 0, 1]]).T

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    with zipfile.ZipFile(projet) as z:
        racine = ET.fromstring(z.read("3D/3dmodel.model"))
        reglages = ET.fromstring(z.read("Metadata/model_settings.config"))
        objets = {o.get("id"): o for o in racine.iter() if local(o.tag) == "object"}
        boites = {}
        for item in (e for e in racine.iter() if local(e.tag) == "item"):
            m_item = matrice(item.get("transform"))
            points = []
            for comp in (e for e in objets[item.get("objectid")].iter() if local(e.tag) == "component"):
                chemin = next((v for k, v in comp.attrib.items() if local(k) == "path"), "")
                sous = ET.fromstring(z.read(chemin.lstrip("/")))
                v = np.array([[float(e.get(c)) for c in "xyz"] for e in sous.iter() if local(e.tag) == "vertex"])
                if len(v):
                    v4 = np.hstack([v, np.ones((len(v), 1))])
                    points.append(v4 @ matrice(comp.get("transform")) @ m_item)
            if points:
                p = np.vstack(points)
                boites[item.get("objectid")] = (p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max())
    noms = {}
    for o in reglages.iter("object"):
        meta = next((m for m in o.findall("metadata") if m.get("key") == "name"), None)
        if meta is not None:
            noms[o.get("id")] = meta.get("value")
    return {noms.get(k, k): tuple(round(float(c), 2) for c in b) for k, b in boites.items()}


def extraire_vignette(projet: Path, image: Path) -> Path:
    """La vignette du plateau que Bambu Studio a rendue (Metadata/plate_1.png ; absente si on n'a pas tranché)."""
    with zipfile.ZipFile(projet) as z:
        if "Metadata/plate_1.png" in z.namelist():
            image.write_bytes(z.read("Metadata/plate_1.png"))
    return image


PLATEAU_A1 = 256.0      # zone imprimable de l'A1, relue dans son profil (printable_area 0..256, aucune zone exclue)
MARGE_BORD = 5.0        # distance au bord du plateau
ESPACE = 5.0            # entre deux pièces


def rangee_au_bord(tailles: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Positions (coin avant gauche) de pièces posées en rangée le long du bord AVANT du plateau,
    de gauche à droite, en passant à la rangée suivante quand la largeur est pleine."""
    pos, x, y, prof = [], MARGE_BORD, MARGE_BORD, 0.0
    for w, d in tailles:
        if x + w > PLATEAU_A1 - MARGE_BORD and x > MARGE_BORD:
            x, y, prof = MARGE_BORD, y + prof + ESPACE, 0.0
        pos.append((x, y))
        x, prof = x + w + ESPACE, max(prof, d)
    return pos


def essai_jeu(prenom: str, jeux: list[float], dossier: Path, cfg: mp.Config) -> dict:
    """Écrit les STL de l'essai (une lettre par jeu, gravée « 10 », « 12 »... sur le tenon, et un prénom)
    et un plateau tranché où elles sont posées en rangée le long du bord avant."""
    return plateau_essai(mp.solides_essai_jeu(prenom, cfg, jeux), dossier,
                         f"essai_jeu_{mp.nom_fichier(prenom, cfg)}", cfg)


def essai_morceau(prenom: str, dossier: Path, cfg: mp.Config, part: float = 0.42) -> dict:
    """Mini-essai : la fin du prénom et le morceau de lettre qui la porte, au bord avant, tranché."""
    return plateau_essai(mp.solides_essai_morceau(prenom, cfg, part), dossier,
                         f"essai_morceau_{mp.nom_fichier(prenom, cfg)}", cfg)


# Polices de gravure comparées par l'échantillonneur : (nom, fichier, hauteur du H,
# épaississement). Chaque ligne fait ~66 mm de large, épaissie juste assez pour un trait ≥ 0,45 mm.
POLICES_GRAVURE = [
    ("Great Vibes", "GreatVibes-Regular.ttf", 10.7, 0.20),
    ("Arizonia", "Arizonia-Regular.ttf", 8.3, 0.20),
    ("Parisienne", "Parisienne-Regular.ttf", 7.7, 0.15),
    ("Norican", "Norican-Regular.ttf", 7.9, 0.10),
    ("Playball", "Playball-Regular.ttf", 7.2, 0.10),
    ("Niconne", "Niconne-Regular.ttf", 7.5, 0.10),
]


def essai_polices(dossier: Path, cfg: mp.Config, trancher: bool = True, inclinees: bool = False) -> dict:
    """Échantillonneur à plat des polices de gravure (une seule plaque de 1,6 mm, numéros à gauche) ;
    ou, avec inclinees=True, une plaquette par police inclinée comme la pente du socle."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    if not inclinees:
        chemin = dossier / "echantillon_polices.stl"
        mp.ecrire_stl(mp.solide_echantillon_polices(cfg, [(f, h, ep) for _, f, h, ep in POLICES_GRAVURE]), chemin)
        res = plateau([chemin], dossier / "echantillon_polices.3mf", cfg, trancher=trancher, arranger=True,
                      process="0.12mm High Quality @BBL A1", couleur="#FFFFFF")
        extraire_vignette(Path(res["fichier"]), dossier / "echantillon_polices.png")
        return res
    stls = []
    for i, (nom, fichier, h, ep) in enumerate(POLICES_GRAVURE, 1):
        c = mp.replace(cfg, police_ligne1=fichier, graisse_ligne1=0, socle_hauteur_ligne1=h, epaississement_ligne1=ep)
        chemin = dossier / f"plaquette_{i}_{nom.lower().replace(' ', '')}.stl"
        mp.ecrire_stl(mp.solide_plaquette_gravure(c, i), chemin)
        stls.append(chemin)
    res = plateau(stls, dossier / "essai_polices_gravure.3mf", cfg, trancher=trancher, arranger=True,
                  process="0.12mm High Quality @BBL A1", couleur="#FFFFFF")
    extraire_vignette(Path(res["fichier"]), dossier / "essai_polices_gravure.png")
    return res


def essai_plaquettes(dossier: Path, cfg: mp.Config, premiere: float = 0.10, couche: float = 0.12) -> list[Path]:
    """Les 3 plaquettes bicolores en deux STL (blanc, couleur) déjà en place l'un par rapport à l'autre.
    Hauteurs calées sur les couches du profil (première couche, hauteur de couche) : À DONNER selon la buse.
    Pas de tranchage ici : l'attribution d'une couleur par pièce se fait dans Bambu Studio (voir le README)."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemins = []
    for nom, m in mp.solides_essai_plaquettes(cfg, premiere_couche=premiere, hauteur_couche=couche).items():
        chemin = dossier / f"plaquettes_{nom}.stl"
        mp.ecrire_stl(m, chemin)
        chemins.append(chemin)
    return chemins


def essai_poches(dossier: Path, cfg: mp.Config, jeu: float = 0.12, premiere: float = 0.20,
                 couche: float = 0.20) -> list[Path]:
    """La plaque à 4 poches et les 4 plaquettes en relief, en deux STL (blanc, couleur) déjà en place l'un par
    rapport à l'autre. Comme essai_plaquettes : les deux se chargent ensemble comme UN objet dans Bambu Studio."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    s = mp.solides_essai_poches(cfg, jeu=jeu, premiere_couche=premiere, hauteur_couche=couche)
    chemins = []
    for nom in ("blanc", "couleur"):
        chemin = dossier / f"poches_{nom}.stl"
        mp.ecrire_stl(s[nom], chemin)
        chemins.append(chemin)
    return chemins


def plaquette_seule(modele: int, dossier: Path, cfg: mp.Config, premiere: float = 0.20,
                    couche: float = 0.20) -> list[Path]:
    """Une seule plaquette en relief, à glisser dans un projet déjà ouvert : fond blanc, texte, et le cadre
    (filet, clous) dans un fichier à part pour lui donner sa propre couleur."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    fond = mp.caler_sur_couches(1.6, premiere, couche)
    relief = mp.caler_sur_couches(fond + 0.6, premiere, couche) - fond
    p = mp.solides_plaquette_relief(cfg, modele, fond=fond, relief=relief)
    chemins = []
    for nom, cle in (("blanc", "blanc"), ("texte", "texte"), ("cadre", "decor")):
        if p[cle] is not None:
            chemins.append(dossier / f"plaquette_{modele}_{nom}.stl")
            mp.ecrire_stl(p[cle], chemins[-1])
    return chemins


def _xml_maillage(m, oid: int) -> str:
    """Un maillage manifold -> <object> 3MF (coordonnées en mm)."""
    mesh = m.to_mesh()
    v, t = np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts)
    sommets = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in v)
    faces = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
    return (f'<object id="{oid}" type="model"><mesh><vertices>{sommets}</vertices>'
            f'<triangles>{faces}</triangles></mesh></object>')


def ecrire_3mf_multipieces(objets: list, chemin: Path) -> Path:
    """
    Projet 3MF « brut » où chaque objet est fait de plusieurs pièces, chacune avec son filament :
    objets = [(nom, (x, y), [(nom_pièce, Manifold, n° de filament), ...]), ...], pièces déjà en place l'une par
    rapport à l'autre, (x, y) = position de l'objet sur le plateau. Sert à ce que la ligne de commande de Bambu
    Studio ne sait pas faire (une couleur par pièce dans un même objet). À repasser par `plateau` pour avoir les
    profils et les filaments (voir projet_multicouleur).
    """
    tete = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">'
            '<metadata name="BambuStudio:3mfVersion">1</metadata>')
    # PAS de métadonnée « Application = BambuStudio » : avec elle, la CLI 2.9.1.70 cherche un projet complet et
    # plante (0xC0000005) ; sans elle, elle lit quand même pièces et filaments (model_settings.config).
    ressources, build, reglages, rels, fichiers = [], [], [], [], []
    for k, (nom, (x, y), pieces) in enumerate(objets, 1):
        oid = 100000 + k
        fichier = f"3D/Objects/object_{k}.model"
        rels.append(f'<Relationship Target="/{fichier}" Id="rel-{k}" '
                    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>')
        # numéros de pièce UNIQUES dans tout le projet : Bambu Studio les confond d'un fichier à l'autre sinon
        # (sinon les 5 plaquettes avaient toutes le texte de la première)
        ids = [k * 100 + i for i in range(1, len(pieces) + 1)]
        sous = tete + "<resources>" + "".join(_xml_maillage(m, n) for n, (_, m, _) in zip(ids, pieces)) + \
            "</resources><build/></model>"
        objets_xml = "".join(f'<component p:path="/{fichier}" objectid="{n}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
                             for n in ids)
        ressources.append(f'<object id="{oid}" type="model"><components>{objets_xml}</components></object>')
        build.append(f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 {x} {y} 0" printable="1"/>')
        parts = "".join(f'<part id="{i}" subtype="normal_part"><metadata key="name" value="{n}"/>'
                        f'<metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>'
                        f'<metadata key="extruder" value="{f}"/></part>'
                        for i, (n, _, f) in zip(ids, pieces))     # part id = objectid du maillage
        reglages.append(f'<object id="{oid}"><metadata key="name" value="{nom}"/>'
                        f'<metadata key="extruder" value="{pieces[0][2]}"/>{parts}</object>')
        fichiers.append((fichier, sous))
    principal = tete + "<resources>" + "".join(ressources) + "</resources><build>" + "".join(build) + "</build></model>"
    with zipfile.ZipFile(chemin, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                   'relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.'
                   '3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" '
                   'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/_rels/3dmodel.model.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/relationships">' + "".join(rels) + "</Relationships>")
        z.writestr("3D/3dmodel.model", principal)
        for fichier, contenu in fichiers:
            z.writestr(fichier, contenu)
        z.writestr("Metadata/model_settings.config",
                   '<?xml version="1.0" encoding="UTF-8"?><config>' + "".join(reglages) + "</config>")
    return chemin


def projet_multicouleur(objets: list, sortie: Path, cfg: mp.Config, couleurs: list[str],
                        process: str = "0.20mm Standard @BBL A1", trancher: bool = True, arranger: bool = False,
                        retouches: dict | None = None) -> dict:
    """
    Projet Bambu Studio complet à partir d'objets multi-pièces (voir ecrire_3mf_multipieces) : le 3MF brut est
    relu par la CLI avec un filament par couleur (« #RRGGBB »), positions gardées, et tranché. Retourne le résumé
    (minutes, grammes par filament) ; la vignette du plateau est écrite à côté (.png).
    """
    sortie = Path(sortie).resolve()
    travail = sortie.parent / f"_{sortie.stem}_bambu"
    shutil.rmtree(travail, ignore_errors=True)
    travail.mkdir(parents=True)
    brut = ecrire_3mf_multipieces(objets, travail / "brut.3mf")
    imp, proc, fil = ecrire_profils(cfg, travail / "profils", process, retouches=retouches)
    cmd = [str(trouver_exe(cfg)), "--orient", "0", "--arrange", "1" if arranger else "0", "--load-settings", f"{imp};{proc}",
           "--load-filaments", ";".join([str(fil)] * len(couleurs)), "--filament-colour", ";".join(couleurs),
           "--outputdir", str(travail)]
    if cfg.bambu_plaque:
        cmd += ["--curr-bed-type", cfg.bambu_plaque]
    if trancher:
        cmd += ["--slice", "0"]
    cmd += ["--export-3mf", sortie.name, str(brut)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    res_json = travail / "result.json"
    resultat = json.loads(res_json.read_text(encoding="utf-8")) if res_json.exists() else {}
    if r.returncode != 0 or resultat.get("return_code", -1) != 0 or not (travail / sortie.name).exists():
        raise RuntimeError(f"Bambu Studio a échoué (code {r.returncode}) : {resultat.get('error_string', '')}")
    shutil.move(str(travail / sortie.name), sortie)
    resume = dict(fichier=str(sortie))
    for p in resultat.get("sliced_plates", []):
        resume["minutes"] = round(p.get("total_predication", 0) / 60)
        resume["grammes"] = {f.get("id"): round(f.get("total_used_g", 0), 1) for f in p.get("filaments", [])}
    with zipfile.ZipFile(sortie) as z:
        if "Metadata/plate_1.png" in z.namelist():          # pas de vignette sans tranchage
            sortie.with_suffix(".png").write_bytes(z.read("Metadata/plate_1.png"))
    shutil.rmtree(travail)
    return resume


def ouvrir_dans_bambu(fichiers: list[Path], cfg: mp.Config) -> None:
    """Ouvre la fenêtre de Bambu Studio avec ces fichiers (rien n'est envoyé à l'imprimante)."""
    subprocess.Popen([str(trouver_exe(cfg))] + [str(Path(f).resolve()) for f in fichiers])


def plateau_essai(solides: dict, dossier: Path, nom_plateau: str, cfg: mp.Config) -> dict:
    """Écrit les STL d'un essai et un plateau tranché, en blanc, pièces en rangée le long du bord avant."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    stls, tailles = [], []
    for nom, m in solides.items():
        chemin = dossier / f"{nom}.stl"
        mp.ecrire_stl(m, chemin)
        b = m.bounding_box()
        stls.append(chemin)
        tailles.append((b[3] - b[0], b[4] - b[1]))
    poses = [poser_stl(s, dossier / "_plateau" / s.name, x, y)
             for s, (x, y) in zip(stls, rangee_au_bord(tailles))]
    res = plateau(poses, dossier / f"{nom_plateau}.3mf", cfg, trancher=True, arranger=False, couleur="#FFFFFF")
    extraire_vignette(Path(res["fichier"]), dossier / f"{nom_plateau}.png")
    shutil.rmtree(dossier / "_plateau")
    return res


# -----------------------------------------------------------------------------
# Ligne de commande
# -----------------------------------------------------------------------------
def main(argv=None) -> int:
    mp.console_utf8()
    ap = argparse.ArgumentParser(description="Prépare des plateaux Bambu Studio (sans rien envoyer à l'imprimante).")
    sous = ap.add_subparsers(dest="action", required=True)
    c = sous.add_parser("calibration", help="plateau des 4 pièces de calibration du jeu")
    c.add_argument("--stl", default="sortie/stl", help="dossier où sont les calibration_*.stl")
    c.add_argument("--sortie", default="plateaux")
    p = sous.add_parser("plateau", help="un plateau à partir de STL")
    p.add_argument("stl", nargs="+")
    p.add_argument("--nom", required=True)
    p.add_argument("--sortie", default="plateaux")
    p.add_argument("--trancher", action="store_true")
    sous.add_parser("profils", help="écrit les profils aplatis dans plateaux/profils pour contrôle")
    e = sous.add_parser("essai-jeu", help="un vrai prénom, une lettre par jeu de poche + le prénom, au bord avant")
    e.add_argument("--prenom", default="Marcellin")
    e.add_argument("--jeux", type=float, nargs="+", default=[0.10, 0.12])
    e.add_argument("--sortie", default="essai_jeu")
    m = sous.add_parser("essai-morceau", help="mini-essai : la fin du prénom et son morceau de lettre (≈ 15 min)")
    m.add_argument("--prenom", default="Marcellin")
    m.add_argument("--part", type=float, default=0.42, help="part du prénom gardée, en partant de la fin")
    m.add_argument("--sortie", default="essai_morceau")
    g = sous.add_parser("essai-polices", help="échantillonneur à plat des polices de gravure (une plaque)")
    g.add_argument("--sortie", default="essai_polices")
    g.add_argument("--inclinees", action="store_true", help="une plaquette inclinée comme la pente, par police")
    q = sous.add_parser("essai-plaquettes", help="3 plaquettes bicolores : relief, affleurant, creusé")
    q.add_argument("--sortie", default="essai_plaquettes")
    q.add_argument("--premiere-couche", type=float, default=0.10, help="buse 0,2 : 0.10 ; buse 0,4 : 0.20")
    q.add_argument("--couche", type=float, default=0.12, help="hauteur de couche du profil de tranchage")
    k = sous.add_parser("essai-poches", help="plaque à 4 poches + les 4 plaquettes en relief (formes 2 à 5)")
    k.add_argument("--sortie", default="essai_poches")
    k.add_argument("--jeu", type=float, default=0.12)
    k.add_argument("--premiere-couche", type=float, default=0.20, help="buse 0,4 / 0.20 Standard : 0.20")
    k.add_argument("--couche", type=float, default=0.20)
    k.add_argument("--ouvrir", action="store_true", help="ouvre Bambu Studio avec les deux fichiers")
    k.add_argument("--seule", type=int, help="seulement la plaquette de cette forme (ex. 7), sans plaque à poches")
    args = ap.parse_args(argv)

    cfg = mp.charger_config(mp.DOSSIER / "config.toml")
    if args.action == "essai-poches":
        if args.seule:
            chemins = plaquette_seule(args.seule, Path(args.sortie), cfg, args.premiere_couche, args.couche)
        else:
            chemins = essai_poches(Path(args.sortie), cfg, args.jeu, args.premiere_couche, args.couche)
        for chemin in chemins:
            print(chemin)
        if args.ouvrir:
            ouvrir_dans_bambu(chemins, cfg)
        return 0
    if args.action == "essai-jeu":
        res = essai_jeu(args.prenom, args.jeux, Path(args.sortie), cfg)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.action == "essai-plaquettes":
        for chemin in essai_plaquettes(Path(args.sortie), cfg, args.premiere_couche, args.couche):
            print(chemin)
        return 0
    if args.action == "essai-polices":
        res = essai_polices(Path(args.sortie), cfg, inclinees=args.inclinees)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.action == "essai-morceau":
        res = essai_morceau(args.prenom, Path(args.sortie), cfg, args.part)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.action == "profils":
        for c in ecrire_profils(cfg, mp.DOSSIER / "plateaux" / "profils"):
            print(c)
        return 0
    if args.action == "calibration":
        stls = sorted(Path(args.stl).glob("calibration_*.stl"))
        if len(stls) != 4:
            print(f"Il faut les 4 calibration_*.stl dans {args.stl} (lancer marque_places.py d'abord).")
            return 2
        nom = "calibration"
    else:
        stls, nom = [Path(s) for s in args.stl], args.nom
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    trancher = args.action == "calibration" or args.trancher
    res = plateau(stls, sortie / f"{nom}.3mf", cfg, trancher=trancher)
    extraire_vignette(Path(res["fichier"]), sortie / f"{nom}.png")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
