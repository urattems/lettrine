#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lettrine — l'interface visuelle
===============================

Une fenêtre pour tout faire sans ouvrir config.toml : glisser la liste des invités, voir chaque marque-place en 3D,
changer les réglages (polices, tailles, socle, plaquette, jeux, couleurs...) avec l'aperçu mis à jour en direct,
puis tout générer dans un dossier.

    python lettrine_app.py                    -> ouvre la fenêtre (c'est ce que fait « Lancer Lettrine.bat »)
    python lettrine_app.py mes_invites.csv    -> idem, avec cette liste déjà chargée
    python lettrine_app.py --sans-fenetre     -> le serveur seul (pour les tests ou un autre navigateur)

Comment c'est fait (pour qui voudra le modifier) :
  * un petit serveur web local (bibliothèque standard de Python), qui n'écoute QUE sur cet ordinateur
    (127.0.0.1) : rien ne sort de la machine, aucun accès à internet ;
  * la page (dossier interface/ : HTML, CSS, JavaScript simples) est affichée dans une fenêtre Edge en mode
    application (à défaut, le navigateur par défaut) ; l'aperçu 3D utilise three.js, rangé dans interface/vendor ;
  * la page envoie les réglages à chaque modification ; le serveur reconstruit le prénom avec marque_places.py
    (les mêmes fonctions que la ligne de commande) et renvoie les maillages ;
  * le serveur s'arrête tout seul deux minutes après la fermeture de la fenêtre (sauf génération en cours).
"""
from __future__ import annotations

import atexit
import base64
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections import OrderedDict
from dataclasses import asdict, fields, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import numpy as np

import marque_places as mp

PORT = 8766                               # le tableau de bord de production utilise 8765
INTERFACE = mp.DOSSIER / "interface"
CONFIG = mp.DOSSIER / "config.toml"
POLICES = mp.DOSSIER / "fonts"
TYPES_MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
              ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
              ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon",
              ".ttf": "font/ttf", ".otf": "font/otf"}
_DERNIER_SIGNE = [time.time()]
_SIGNE_PAGE = [0.0]                                  # dernier signe de la page elle-même (une fenêtre est ouverte)


# =============================================================================
# 1. LES RÉGLAGES : schéma (d'après Config et les commentaires de config.toml), lecture, écriture
# =============================================================================
_LIGNE_TOML = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)(.*)$")


def _decouper_valeur(reste: str) -> tuple[str, str]:
    """« 65.0     # hauteur » -> ("65.0", "     # hauteur"). Respecte les # écrits DANS une chaîne
    (« "blanc #FFFFFF" ») et les listes / tables sur une ligne."""
    profondeur, guillemet, i = 0, None, 0
    while i < len(reste):
        c = reste[i]
        if guillemet:
            if c == "\\" and guillemet == '"':
                i += 2
                continue
            if c == guillemet:
                guillemet = None
        elif c in "\"'":
            guillemet = c
        elif c in "[{":
            profondeur += 1
        elif c in "]}":
            profondeur -= 1
        elif c == "#" and profondeur == 0:
            fin = len(reste[:i].rstrip())
            return reste[:fin], reste[fin:]
        i += 1
    return reste.rstrip(), ""


def lire_commentaires(chemin: Path = CONFIG) -> dict[str, dict]:
    """Pour chaque réglage de config.toml : sa section et son commentaire (servent d'aide dans l'interface)."""
    res, section, titre = {}, "", ""
    if not chemin.exists():
        return res
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        s = ligne.strip()
        if s.startswith("["):
            section = s[1:s.index("]")]
            titre = ""
            continue
        if s.startswith("# ---"):
            titre = s.strip("# -:")
            continue
        m = _LIGNE_TOML.match(ligne)
        if m:
            _, commentaire = _decouper_valeur(m.group(4))
            res[m.group(2)] = dict(section=section, aide=commentaire.strip().lstrip("#").strip(), titre=titre)
    return res


def type_reglage(nom: str) -> str:
    """bool, int, float, str, list ou dict, d'après la valeur par défaut de Config."""
    return type(getattr(mp.Config(), nom)).__name__


def schema() -> list[dict]:
    """Tous les réglages, dans l'ordre de Config : nom, type, défaut, section et aide de config.toml."""
    com = lire_commentaires()
    defaut = mp.Config()
    return [dict(cle=f.name, type=type_reglage(f.name), defaut=getattr(defaut, f.name),
                 section=com.get(f.name, {}).get("section", "autres"), aide=com.get(f.name, {}).get("aide", ""))
            for f in fields(mp.Config)]


def valeurs(cfg: mp.Config) -> dict:
    return asdict(cfg)


def config_depuis(donnees: dict, verifier: bool = True) -> mp.Config:
    """Les réglages envoyés par la page -> Config vérifiée. Les valeurs sont converties dans le type attendu
    (65 -> 65.0) ; une valeur illisible ou un réglage inconnu lève ValueError avec un message clair."""
    cfg = mp.Config()
    connus = {f.name for f in fields(mp.Config)}
    erreurs = []
    for cle, val in donnees.items():
        if cle not in connus:
            erreurs.append(f"réglage inconnu : {cle}")
            continue
        t = type_reglage(cle)
        try:
            if t == "bool":
                val = val if isinstance(val, bool) else str(val).strip().lower() in ("1", "true", "vrai", "oui")
            elif t == "int":
                val = int(round(float(str(val).replace(",", "."))))
            elif t == "float":
                val = float(str(val).replace(",", "."))
                if not math.isfinite(val):
                    raise ValueError
            elif t == "str":
                val = str(val)
            elif t == "list":
                if isinstance(val, str):
                    val = json.loads(val) if val.strip().startswith("[") else \
                        [float(x) for x in val.replace(";", ",").split(",") if x.strip()]
                if not isinstance(val, list):
                    raise ValueError
            elif t == "dict":
                if not isinstance(val, dict):
                    raise ValueError
                val = {**mp.Config().couleurs, **{str(k): str(v) for k, v in val.items()}}
        except (TypeError, ValueError, json.JSONDecodeError):
            erreurs.append(f"{cle} : valeur illisible ({val!r})")
            continue
        setattr(cfg, cle, val)
    if not verifier:                                           # (bornes des curseurs : valeurs illisibles ignorées)
        return cfg
    if erreurs:
        raise ValueError("Configuration invalide :\n  - " + "\n  - ".join(erreurs))
    cfg.verifier()
    return cfg


def bornes(donnees: dict, curseurs: list) -> dict:
    """Pour chaque curseur [clé, min, max, pas] de la page : la plage que Config.verifier accepte, les autres
    réglages restant ce qu'ils sont (ex. « Hauteur à l'arrière » ne descend plus sous ce que la plaquette exige).
    Renvoie {clé: [min, max]} : l'intervalle continu autour de la valeur actuelle."""
    from dataclasses import replace
    base = config_depuis(donnees, verifier=False)               # même refusés, on part des réglages actuels

    def valable(c) -> bool:
        try:
            c.verifier()
            return True
        except ValueError:
            return False

    res = {}
    for cle, mn, mx, pas in curseurs:
        if cle not in base.__dataclass_fields__ or type_reglage(cle) != "float" or pas <= 0:
            continue
        n = int(round((mx - mn) / pas))
        valeurs_ = [round(mn + i * pas, 6) for i in range(n + 1)]
        # l'arrondi entraîne le chanfrein du dessous (qui ne peut pas le dépasser) : la page fait pareil
        lies = (lambda v: {"socle_chanfrein_dessous": min(base.socle_chanfrein_dessous, v)}) \
            if cle == "socle_arrondi" else (lambda v: {})
        ok = [valable(replace(base, **{cle: v}, **lies(v))) for v in valeurs_]
        if not any(ok):
            continue
        actuel = getattr(base, cle)
        i = min(range(len(valeurs_)), key=lambda k: abs(valeurs_[k] - actuel))
        if not ok[i]:                                          # valeur actuelle refusée : toute la plage valable
            res[cle] = [valeurs_[ok.index(True)], valeurs_[len(ok) - 1 - ok[::-1].index(True)]]
            continue
        a = b = i
        while a > 0 and ok[a - 1]:
            a -= 1
        while b < len(ok) - 1 and ok[b + 1]:
            b += 1
        res[cle] = [valeurs_[a], valeurs_[b]]
    return res


def valeur_toml(v) -> str:
    """Une valeur Python écrite en TOML."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)         # mêmes échappements que les chaînes TOML (\n, \", \\)
    if isinstance(v, list):
        return "[" + ", ".join(valeur_toml(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {valeur_toml(x)}" for k, x in v.items()) + " }"
    raise TypeError(type(v))


def texte_toml(cfg: mp.Config, modele: Path = CONFIG) -> str:
    """Le fichier de réglages : config.toml (ou `modele`) recopié ligne à ligne, commentaires gardés, seules les
    valeurs changent. Un réglage absent du modèle est ajouté à la fin."""
    v = valeurs(cfg)
    lignes, vus = [], set()
    source = modele.read_text(encoding="utf-8").splitlines() if modele.exists() else []
    for ligne in source:
        m = _LIGNE_TOML.match(ligne)
        if m and m.group(2) in v and not ligne.lstrip().startswith("#"):
            indent, cle, egal, reste = m.groups()
            ancienne, commentaire = _decouper_valeur(reste)
            nouvelle = valeur_toml(v[cle])
            try:                                              # valeur inchangée : on garde son écriture (0.30)
                if tomllib.loads(f"x = {ancienne}")["x"] == v[cle]:
                    lignes.append(ligne)
                    vus.add(cle)
                    continue
            except tomllib.TOMLDecodeError:
                pass
            if commentaire:                                   # le commentaire reste dans sa colonne si possible
                colonne = len(indent + cle + egal + ancienne) + len(commentaire) - len(commentaire.lstrip())
                debut = indent + cle + egal + nouvelle
                commentaire = " " * max(1, colonne - len(debut)) + commentaire.lstrip()
            lignes.append(indent + cle + egal + nouvelle + commentaire)
            vus.add(cle)
        else:
            lignes.append(ligne)
    reste = [k for k in v if k not in vus]
    if reste:
        lignes += ["", "[autres]                              # réglages ajoutés par l'interface"]
        lignes += [f"{k} = {valeur_toml(v[k])}" for k in reste]
    return "\n".join(lignes) + "\n"


def enregistrer_toml(cfg: mp.Config, cible: Path, modele: Path = CONFIG) -> Path:
    """Écrit les réglages (fichier temporaire puis remplacement : jamais de fichier à moitié écrit)."""
    texte = texte_toml(cfg, modele if modele.exists() else CONFIG)
    tomllib.loads(texte)                                      # garde-fou : le fichier écrit doit se relire
    tmp = cible.with_name(cible.name + ".tmp")
    tmp.write_text(texte, encoding="utf-8", newline="\n")     # \n partout, même sous Windows (relu tel quel)
    tmp.replace(cible)
    return cible


def config_texte(texte: str) -> mp.Config:
    """Des réglages .toml reçus de la page (« Ouvrir des réglages »). Le texte peut venir d'un fichier retouché au
    Bloc-notes (fins de ligne \\r\\n, BOM) : il est normalisé, puis écrit octet pour octet (pas de conversion des
    fins de ligne au passage, qui donnait \\r\\r\\n et « Found invalid character '\\r' »)."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "reglages.toml"
        f.write_bytes(mp.texte_toml_lisible(texte).encode("utf-8"))
        try:
            return mp.charger_config(f)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"fichier de réglages illisible : {e}") from None


# =============================================================================
# 2. LES LISTES ET LES POLICES
# =============================================================================
def lire_liste_texte(nom: str, donnees: bytes) -> list[dict]:
    """Une liste reçue de la page (CSV, TXT, JSON ou Excel .xlsx) -> [{prenom, categorie, quantite}]
    (voir mp.lire_liste)."""
    suffixe = Path(nom).suffix.lower()
    if suffixe not in mp.FORMATS_LISTE:
        raise ValueError(f"{nom} : ce type de fichier n'est pas une liste que Lettrine sait lire (CSV, TXT, JSON ou "
                         f"Excel .xlsx). {mp.CONVERTIR_EN_CSV}")
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / (re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(nom).name) or "liste" + suffixe)
        f.write_bytes(donnees)
        return mp.lire_liste(f)


def diagnostic_liste(liste: list[dict]) -> list[str]:
    """Ce qui fait penser qu'une liste a été mal lue (codes, et non phrases : la page les traduit) :
    caractères de contrôle, une colonne de chiffres, des « prénoms » de plus de 40 caractères."""
    if not liste:
        return ["vide"]
    noms = [l["prenom"] for l in liste]
    res = []
    if sum(1 for n in noms if "\ufffd" in n or any(ord(c) < 32 for c in n)) > len(noms) / 5:
        res.append("illisible")
    if sum(1 for n in noms if re.fullmatch(r"[\d\s.,;:/+\-]+", n)) > len(noms) / 2:
        res.append("chiffres")
    if sum(1 for n in noms if len(n) > 40) > len(noms) / 5:
        res.append("longs")
    return res


# catégories reconnues (comparées sans accents ni majuscules, au singulier) ; tout le reste = « tous »
_HOMMES = {"homme", "garcon", "h", "m", "masculin", "man", "men", "boy", "male", "monsieur", "mr"}
_FEMMES = {"femme", "fille", "f", "feminin", "woman", "women", "girl", "female", "madame", "mme", "mrs", "ms"}


def groupe(categorie: str) -> str:
    """« femme », « Filles », « F », « woman » -> femmes ; « homme », « garçon », « H », « boy » -> hommes ;
    rien ou autre chose -> tous (une seule couleur pour tout le monde)."""
    c = mp.sans_accents(str(categorie)).strip().lower().rstrip(".")
    c = c[:-1] if len(c) > 3 and c.endswith("s") else c
    return "hommes" if c in _HOMMES else "femmes" if c in _FEMMES else "tous"


def polices() -> list[dict]:
    res = []
    for f in sorted(POLICES.iterdir(), key=lambda p: p.name.lower()):
        if f.suffix.lower() in (".ttf", ".otf"):
            nom = re.sub(r"\[.*?\]", "", f.stem).replace("-Regular", "").replace("-", " ")
            res.append(dict(fichier=f.name, nom=re.sub(r"(?<=[a-z])(?=[A-Z])", " ", nom).strip(),
                            variable="[" in f.stem))
    return res


def ajouter_police(nom: str, donnees: bytes) -> str:
    """Copie une police déposée dans fonts/ après avoir vérifié qu'elle se lit et a des lettres. Renvoie le nom
    du fichier (jamais d'écrasement : « -2 » ajouté si le nom existe déjà avec un autre contenu)."""
    nom = Path(nom).name
    if Path(nom).suffix.lower() not in (".ttf", ".otf"):
        raise ValueError("une police est un fichier .ttf ou .otf")
    import uharfbuzz as hb
    try:
        font = hb.Font(hb.Face(hb.Blob(donnees)))
        lisible = bool(font.get_nominal_glyph(ord("H")) and font.get_nominal_glyph(ord("a")))
    except Exception:                                          # noqa: BLE001
        lisible = False
    if not lisible:
        raise ValueError(f"{nom} : police illisible ou sans les lettres latines de base")
    cible = POLICES / re.sub(r'[<>:"/\\|?*]', "_", nom)
    k = 2
    while cible.exists() and cible.read_bytes() != donnees:
        cible = POLICES / f"{Path(nom).stem}-{k}{Path(nom).suffix}"
        k += 1
    cible.write_bytes(donnees)
    return cible.name


def chemin_svg(geom, decimales: int = 2) -> str:
    """Une forme shapely -> chemin SVG (y vers le bas, comme à l'écran)."""
    d = []
    for p in mp.composantes(geom):
        for anneau in [p.exterior, *p.interiors]:
            d.append("M" + " L".join(f"{x:.{decimales}f},{-y:.{decimales}f}" for x, y in anneau.coords) + " Z")
    return " ".join(d)


def face(p: mp.Piece) -> dict:
    """Le marque-place vu de face, en SVG léger (vue « Toute la liste ») : la lettre au-dessus du socle, le prénom."""
    from shapely.geometry import box
    lettre = p.lettre.intersection(box(-1e4, 0, 1e4, 1e4)).simplify(0.25)
    nom = p.nom.simplify(0.25)
    b = [min(lettre.bounds[0], nom.bounds[0]), max(lettre.bounds[2], nom.bounds[2])]
    return dict(lettre=chemin_svg(lettre, 1), nom=chemin_svg(nom, 1), demi=round(max(abs(b[0]), abs(b[1])) + 3, 1),
                haut=round(max(lettre.bounds[3], nom.bounds[3]) + 3, 1))


def vignettes_plaquettes() -> dict:
    """Le contour et le décor de chaque modèle de plaquette, en chemins SVG (pour les vignettes)."""
    chemin = chemin_svg
    res = {}
    for n, nom in mp.MODELES_PLAQUETTE.items():
        contour, decor, _ = mp.forme_plaquette(n, 64.0, 23.0)
        res[str(n)] = dict(nom=nom, contour=chemin(contour), decor=chemin(decor))
    return res


# =============================================================================
# 3. L'APERÇU : les maillages d'un prénom, assemblé et à plat
# =============================================================================
# réglages qui ne changent rien au socle ni à la plaquette : on ne les refait pas quand ceux-là bougent
_SANS_EFFET_SUR_SOCLE = ("prenom_", "ilot", "pont_", "production_", "bambu_", "calibration_", "couleurs", "lisere_",
                         "recouvrement_", "tiret_", "plinthe_", "initiale", "police_lettre", "police_prenom",
                         "graisse_lettre", "graisse_prenom", "hauteur_lettre", "ratio_poche", "largeur_lettre_max", "lettre_",
                         "descente_max_ratio", "jeu_poche", "jeu_trous", "jeu_ilots", "pied_elephant")
_CACHE: OrderedDict = OrderedDict()
_VERROU_CACHE = threading.Lock()
atexit.register(_CACHE.clear)                     # libère les solides avant la fin de Python (sinon nanobind râle)


def _en_cache(cle, fabriquer, taille: int = 12):
    with _VERROU_CACHE:
        if cle in _CACHE:
            _CACHE.move_to_end(cle)
            return _CACHE[cle]
    val = fabriquer()
    with _VERROU_CACHE:
        _CACHE[cle] = val
        while len(_CACHE) > taille:
            _CACHE.popitem(last=False)
    return val


def _cle_socle(cfg: mp.Config) -> str:
    v = {k: x for k, x in valeurs(cfg).items() if not k.startswith(_SANS_EFFET_SUR_SOCLE)}
    return "socle:" + json.dumps(v, sort_keys=True, ensure_ascii=False)


def maillage(m) -> dict:
    """Un solide manifold -> sommets (float32) et triangles (uint32) en base64, pour three.js."""
    mesh = m.to_mesh()
    v = np.ascontiguousarray(np.asarray(mesh.vert_properties)[:, :3], dtype="<f4")
    t = np.ascontiguousarray(np.asarray(mesh.tri_verts), dtype="<u4")
    return dict(sommets=base64.b64encode(v.tobytes()).decode("ascii"),
                triangles=base64.b64encode(t.tobytes()).decode("ascii"), nb=int(len(t)))


def cle_couleur(sorte: str, g: str) -> str:
    """("lettre", "femmes") -> lettre_femmes ; ("lettre", "tous") -> lettre (invités sans catégorie)."""
    return sorte if g == "tous" else f"{sorte}_{g}"


def couleur(cfg: mp.Config, cle: str) -> str:
    return str(cfg.couleurs.get(cle, "gris #CCCCCC")).rsplit(" ", 1)[-1]


def socle_et_plaquette(cfg: mp.Config) -> dict:
    """Le socle (et ses alertes) et, en mode plaquette, ses trois pièces (fond, texte, cadre), à plat."""
    def fabriquer():
        socle, alertes = mp.solide_socle(cfg)
        alertes = list(alertes) + alertes_socle(cfg)
        plaquette = None
        if cfg.socle_decor == "plaquette":
            fond = mp.caler_sur_couches(cfg.plaquette_fond, 0.20, 0.20)
            relief = mp.caler_sur_couches(fond + cfg.plaquette_relief, 0.20, 0.20) - fond
            plaquette = mp.solides_plaquette_relief(cfg, cfg.plaquette_modele, cfg.plaquette_largeur,
                                                    cfg.plaquette_hauteur, fond, relief)
            plaquette["fond_reel"] = fond
        return dict(socle=socle, alertes=alertes, plaquette=plaquette)
    return _en_cache(_cle_socle(cfg), fabriquer)


def _poser(m, x: float, y: float):
    """Pose un solide à plat avec le coin avant gauche de sa boîte en (x, y)."""
    b = m.bounding_box()
    return m.translate((x - b[0], y - b[1], -b[2]))


def apercu(prenom: str, categorie: str, cfg: mp.Config) -> dict:
    """Tout ce que la page affiche pour un prénom : pièces assemblées, pièces à plat sur un plateau de 256 mm,
    mesures, alertes, caractères absents des polices."""
    absents = mp.caracteres_absents(prenom, cfg)
    if absents:
        return dict(prenom=prenom, absents=absents, erreur="police", alertes=[], problemes=[], pieces=[])
    sp = socle_et_plaquette(cfg)
    socle, plaquette = sp["socle"], sp["plaquette"]
    p = mp.construire(prenom, cfg)
    problemes = mp.controler(p, cfg, socle)
    g = groupe(categorie)
    c_lettre = couleur(cfg, cle_couleur("lettre", g))
    c_prenom = couleur(cfg, cle_couleur("prenom", g)) if cfg.production_prenoms == "groupes" else couleur(cfg, "prenom")
    lisere = mp.solide_lisere(p, cfg) if cfg.production_prenoms == "lisere" else None

    # --- assemblé (repère du socle, z vers le haut) ---------------------------
    a_lettre, a_nom = mp.assembler(p, cfg)
    pieces = [dict(nom="socle", couleur=couleur(cfg, "socle"), vue="assemble", maillage=maillage(socle)),
              dict(nom="lettre", couleur=c_lettre, vue="assemble", maillage=maillage(a_lettre)),
              dict(nom="prenom", couleur=c_prenom, vue="assemble", maillage=maillage(a_nom))]
    if lisere is not None:
        a_lisere = mp.debout(lisere.translate((0, 0, cfg.epaisseur_lettre - cfg.profondeur_poche)), cfg)
        pieces.append(dict(nom="lisere", couleur=couleur(cfg, "lisere"), vue="assemble", maillage=maillage(a_lisere)))
    morceaux_plaquette = []
    if plaquette is not None:
        for cle, nom in (("blanc", "plaquette_fond"), ("texte", "plaquette_texte"), ("decor", "plaquette_cadre")):
            if plaquette.get(cle) is not None:
                morceaux_plaquette.append((nom, plaquette[cle]))
                posee = mp.sur_la_pente(plaquette[cle].translate((0, 0, -plaquette["fond_reel"])), cfg)
                pieces.append(dict(nom=nom, couleur=couleur(cfg, nom), vue="assemble", maillage=maillage(posee)))

    # --- à plat, comme sur le plateau (256 x 256) -----------------------------
    s_lettre, s_nom = mp.solide_lettre(p, cfg), mp.solide_prenom(p, cfg)
    bl = s_lettre.bounding_box()
    x0, y0 = 10.0, 10.0
    plat_lettre = _poser(s_lettre, x0, y0 + 75)
    b = plat_lettre.bounding_box()
    plat_nom = _poser(s_nom, x0, b[4] + 8)
    decal_nom = np.array(plat_nom.bounding_box()[:3]) - np.array(s_nom.bounding_box()[:3])
    plat_socle = _poser(socle, x0, y0)
    pieces += [dict(nom="lettre", couleur=c_lettre, vue="plat", maillage=maillage(plat_lettre)),
               dict(nom="prenom", couleur=c_prenom, vue="plat", maillage=maillage(plat_nom)),
               dict(nom="socle", couleur=couleur(cfg, "socle"), vue="plat", maillage=maillage(plat_socle))]
    if lisere is not None:
        pieces.append(dict(nom="lisere", couleur=couleur(cfg, "lisere"), vue="plat",
                           maillage=maillage(lisere.translate(tuple(decal_nom)))))
    if morceaux_plaquette:
        ref = morceaux_plaquette[0][1].bounding_box()
        dx, dy = x0 + cfg.socle_largeur + 10 - ref[0], y0 - ref[1]
        for nom, m in morceaux_plaquette:
            pieces.append(dict(nom=nom, couleur=couleur(cfg, nom), vue="plat", maillage=maillage(m.translate((dx, dy, 0)))))
    infos = {k: v for k, v in p.infos.items() if isinstance(v, (int, float, str))}
    infos["largeur_lettre_brute"] = round(bl[3] - bl[0], 1)
    alertes = alertes_humaines(prenom, p, cfg) + list(sp["alertes"])
    alertes += alerte_lettres_detachees(prenom, cfg, p.infos.get("nb_ilots", 0))
    return dict(prenom=prenom, initiales=p.initiales, fichier=p.fichier, infos=infos, alertes=alertes,
                problemes=problemes, absents={}, pieces=pieces, plateau=[256, 256])


def ilots_attendus(texte: str) -> int:
    """Combien de petits morceaux détachés un prénom a normalement : points des i et j, accents (deux pour un
    tréma), tirets, plus une majuscule qui peut ne pas toucher la suite (T de Timothée)."""
    import unicodedata
    n = 1
    for c in texte:
        if c in "ij-":
            n += 1
        for m in unicodedata.normalize("NFD", c)[1:]:
            n += 2 if m == "\u0308" else 1
    return n


def alerte_lettres_detachees(prenom: str, cfg: mp.Config, nb_ilots: int) -> list[str]:
    """Une police dont les lettres ne se touchent pas (Poppins pour un prénom...) : le code rapproche chaque lettre
    jusqu'au contact, ce qui déforme le mot. On le signale quand il y a nettement plus de morceaux que prévu."""
    if nb_ilots > ilots_attendus(mp.texte_prenom(prenom, cfg)) + 1:
        return [f"police aux lettres détachées : {nb_ilots} morceaux rapprochés pour se toucher, vérifier l'aperçu"]
    return []


def _vers_le_haut(x: float, pas: float = 0.5) -> float:
    return math.ceil(x / pas - 1e-9) * pas


def alertes_humaines(prenom: str, p: mp.Piece, cfg: mp.Config) -> list:
    """Les remarques sur un prénom, dites pour un humain : ce qui se passe et quoi faire, avec si possible une
    correction en un clic. Une remarque est un texte, ou {texte, actions: [{reglage, valeur} | {prenom}]}.
    (La page traduit les textes en anglais et remplace les noms de réglages par leur libellé.)"""
    res: list = []
    for a in p.alertes:
        if a.startswith("initiales larges"):
            continue                                         # dit autrement plus bas, avec la taille en mm
        if a.startswith("le prénom descend jusqu'à la plinthe"):
            res.append(dict(texte="le prénom descend jusqu'au pied de la lettre : monte le réglage prenom_position_y",
                            actions=[dict(reglage="prenom_position_y",
                                          valeur=round(min(0.8, cfg.prenom_position_y + 0.05), 2))]))
            continue
        res.append(a)
    red = float(p.infos.get("reduction_lettre", 1) or 1)
    if red < 0.85:
        h = cfg.hauteur_lettre
        actions = []
        if "-" in prenom and cfg.initiales_tiret == "toutes":
            actions.append(dict(reglage="initiales_tiret", valeur="premiere"))
        elif " " in prenom.strip() and cfg.initiales_espace == "toutes":
            actions.append(dict(reglage="initiales_espace", valeur="premiere"))
        if cfg.lettre_tient_sur_socle:
            actions.append(dict(reglage="lettre_tient_sur_socle", valeur=False))
        res.append(dict(texte=f"ce marque-place sera nettement plus petit que les autres : initiales de {h * red:.0f} mm "
                              f"de haut au lieu de {h:.0f} (« {p.initiales} » est trop large pour le socle)",
                        actions=actions))
    mots = prenom.split()
    if len(mots) > 1:
        actions = [dict(prenom="-".join(mots)), dict(prenom=mots[0])]
        res.append(dict(texte=f"2 mots : « {prenom} » sera écrit d'un seul tenant, les mots collés l'un à l'autre",
                        actions=actions))
    return res


def alertes_socle(cfg: mp.Config) -> list:
    """Les remarques sur le texte du socle (communes à tous les prénoms)."""
    res = []
    for ligne in mp.tailles_texte_socle(cfg):
        if ligne["reel"] < 3.5:
            res.append(dict(texte=f"texte du socle trop petit : « {ligne['texte']} » réduit à {ligne['reel']:.1f} mm "
                                  "de haut, illisible une fois imprimé (3,5 mm au moins) : raccourcis-le ou passe-le "
                                  "sur deux lignes",
                            actions=[dict(couper=ligne["texte"])] if couper_aide(cfg, ligne["texte"]) else []))
    return res


def couper_en_deux(texte: str) -> str:
    """Coupe une ligne au blanc le plus proche du milieu (même règle que la page)."""
    blancs = [i for i, c in enumerate(texte) if c == " "]
    if not blancs:
        return texte
    i = min(blancs, key=lambda b: abs(b - len(texte) / 2))
    return texte[:i].rstrip() + "\n" + texte[i + 1:].lstrip()


def couper_aide(cfg: mp.Config, texte: str) -> bool:
    """Le bouton « Passer sur deux lignes » n'est proposé que s'il rend vraiment le texte lisible."""
    lignes = cfg.socle_ligne1.split("\n")
    if " " not in texte or texte not in lignes:
        return False
    essai = replace(cfg, socle_ligne1="\n".join(couper_en_deux(l) if l == texte else l for l in lignes))
    try:
        return all(l["reel"] >= 3.5 for l in mp.tailles_texte_socle(essai))
    except Exception:                                          # noqa: BLE001
        return False


def analyser_prenom(prenom: str, cfg: mp.Config) -> dict:
    """Pour la pastille de la liste (rapide : sans les contrôles 3D) : ok / remarques / erreur."""
    absents = mp.caracteres_absents(prenom, cfg)
    if absents:
        return dict(etat="erreur", absents=absents, alertes=[], erreur="police")
    try:
        p = mp.construire(prenom, cfg)
    except Exception as e:                                     # noqa: BLE001
        return dict(etat="erreur", absents={}, alertes=[], erreur=str(e))
    alertes = alertes_humaines(prenom, p, cfg)
    alertes += alerte_lettres_detachees(prenom, cfg, p.infos.get("nb_ilots", 0))
    return dict(etat="remarques" if alertes else "ok", absents={}, alertes=alertes, initiales=p.initiales,
                ilots=p.infos.get("nb_ilots", 0), face=face(p))


class Analyse:
    """Analyse de toute la liste en tâche de fond ; une nouvelle demande annule la précédente."""

    def __init__(self):
        self.version, self.resultats, self.total, self.fait = 0, {}, 0, 0
        self.verrou = threading.Lock()

    def lancer(self, prenoms: list[str], cfg: mp.Config) -> int:
        with self.verrou:
            self.version += 1
            version = self.version
            uniques = list(dict.fromkeys(prenoms))          # un doublon n'est vérifié qu'une fois...
            self.resultats, self.total, self.fait = {}, len(uniques), 0   # ... et compté une fois (sinon 39/40 à vie)
        threading.Thread(target=self._tourner, args=(version, uniques, cfg), daemon=True).start()
        return version

    def _tourner(self, version: int, prenoms: list[str], cfg: mp.Config) -> None:
        for prenom in prenoms:
            if version != self.version:
                return
            r = analyser_prenom(prenom, cfg)
            with self.verrou:
                if version != self.version:
                    return
                self.resultats[prenom] = r
                self.fait += 1

    def etat(self, faces: bool = True) -> dict:
        """faces=False : sans les dessins de face (la page ne les demande que pour la vue « Toute la liste »)."""
        with self.verrou:
            res = dict(self.resultats)
        if not faces:
            res = {k: {c: v for c, v in r.items() if c != "face"} for k, r in res.items()}
        return dict(version=self.version, total=self.total, fait=self.fait, resultats=res)


# =============================================================================
# 4. « TOUT GÉNÉRER » : les STL de toute la liste (+ plateaux Bambu Studio si demandé)
# =============================================================================
def bambu_present(cfg: mp.Config) -> bool:
    try:
        import bambu
        bambu.trouver_exe(cfg)
        return True
    except (FileNotFoundError, ImportError):
        return False


def ouvrir_dossier(chemin: Path) -> None:
    if sys.platform == "win32":
        os.startfile(chemin)                                   # noqa: S606 (l'explorateur Windows)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(chemin)])
    else:
        subprocess.Popen(["xdg-open", str(chemin)])


class Generation:
    """La génération de toute la liste, dans un fil à part (la page suit la progression et peut l'arrêter)."""

    def __init__(self):
        self.etat = dict(en_cours=False, fait=0, total=0, prenom="", etape="", messages=[], dossier="", fini=False,
                         erreur="")
        self.arreter = False
        self.processus = None

    def lancer(self, invites: list[dict], cfg: mp.Config, dossier: Path, plateaux: bool, ouvrir: bool = True,
               langue: str = "fr") -> None:
        if self.etat["en_cours"]:
            raise RuntimeError("une génération est déjà en cours")
        self.arreter = False
        self.etat = dict(en_cours=True, fait=0, total=len(invites), prenom="", etape="pieces", messages=[],
                         dossier=str(dossier), fini=False, erreur="", notice="", plans=[])
        if os.environ.get("LETTRINE_NE_PAS_OUVRIR"):           # tests : ni navigateur ni Explorateur
            ouvrir = False
        threading.Thread(target=self._tourner, args=(invites, cfg, dossier, plateaux, ouvrir, langue),
                         daemon=True).start()

    def _progression(self, i: int, n: int, prenom: str) -> bool:
        self.etat.update(fait=i, total=n, prenom=prenom)
        return not self.arreter

    def _tourner(self, invites: list[dict], cfg: mp.Config, dossier: Path, plateaux: bool, ouvrir: bool,
                 langue: str = "fr") -> None:
        import notice
        try:
            dossier.mkdir(parents=True, exist_ok=True)
            compte: dict[str, int] = {}
            for l in invites:
                compte[l["prenom"]] = compte.get(l["prenom"], 0) + int(l.get("quantite") or 1)
            rapport = mp.generer(list(compte.items()), cfg, dossier, apercus=True, calibration=True, silencieux=True,
                                 lisere=cfg.production_prenoms == "lisere", progression=self._progression)
            self.etat["fait"] = len(rapport)
            erreurs = [r["prenom"] for r in rapport if "ERREUR" in str(r.get("alertes", ""))]
            if erreurs:
                self.etat["messages"].append(dict(cle="gen_erreurs", n=len(erreurs), noms=", ".join(erreurs[:8])))
            # ce qui a servi, pour pouvoir refaire pareil plus tard
            enregistrer_toml(cfg, dossier / "reglages_utilises.toml")
            with open(dossier / "liste.csv", "w", encoding="utf-8-sig", newline="") as f:
                f.write("prenom;categorie;quantite\n")
                for l in invites:
                    f.write(f"{l['prenom']};{l.get('categorie') or ''};{int(l.get('quantite') or 1)}\n")
            cible = None
            if plateaux and not self.arreter:
                cible = self._plateaux(invites, cfg, dossier)
            self.etat.update(etape="notice", prenom="")
            arrete = self.arreter
            self.etat["notice"] = str(notice.preparer_dossier(dossier, rapport, invites, cfg, langue, cible, arrete))
            if cible is not None:
                self.etat["plans"] = plans_dans(cible, "/generation/")
        except Exception as e:                                 # noqa: BLE001
            self.etat["erreur"] = str(e)
        finally:
            self.etat.update(en_cours=False, fini=True, arrete=self.arreter)
            if ouvrir and not self.etat["erreur"]:
                try:                                           # la notice (navigateur), à défaut le dossier
                    ouvrir_dossier(Path(self.etat["notice"]) if self.etat["notice"] else dossier)
                except OSError:
                    pass

    def _plateaux(self, invites: list[dict], cfg: mp.Config, dossier: Path) -> Path:
        """production.py dans un processus à part (il utilise tous les cœurs et peut durer plusieurs minutes).
        Renvoie le dossier des plateaux."""
        self.etat["etape"] = "plateaux"
        cible = dossier / "plateaux_bambu"
        liste = dossier / "_liste_production.csv"
        with open(liste, "w", encoding="utf-8-sig", newline="") as f:
            f.write("prenom;categorie;quantite\n")
            for l in invites:
                cat = {"hommes": "homme", "femmes": "femme"}.get(groupe(l.get("categorie", "")), "")
                f.write(f"{l['prenom']};{cat};{int(l.get('quantite') or 1)}\n")
        cfg_prod = mp.Config(**{**valeurs(cfg), "production_dossier": str(cible), "production_liste": str(liste)})
        reglages = enregistrer_toml(cfg_prod, dossier / "_reglages_production.toml")
        commande = [sys.executable, str(mp.DOSSIER / "production.py"), "--config", str(reglages)]
        self.processus = subprocess.Popen(commande, cwd=mp.DOSSIER, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                          text=True, encoding="utf-8", errors="replace",
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        derniere = ""
        for ligne in self.processus.stdout:
            ligne = ligne.strip()
            if ligne:
                derniere = ligne[:300]
                # la page montre une étape lisible, pas la ligne brute de production.py
                m = re.match(r"(\d+_[A-ZÉ_]+)\S* : (\d+) pièces -> (\d+) plateaux", ligne)
                if m:
                    self.etat["prenom"] = dict(cle="gen_plateaux_famille", famille=m.group(1).split("_", 1)[1]
                                               .replace("_", " ").strip().lower(), n=m.group(3))
                elif ligne.startswith("0_TEST_FINAL"):
                    self.etat["prenom"] = dict(cle="gen_plateaux_test")
                elif ligne.startswith("pièces générées"):
                    self.etat["prenom"] = dict(cle="gen_plateaux_rangement")
            if self.arreter:
                break
        if self.arreter:
            self.stopper_processus()
        code = self.processus.wait()
        if code and not self.arreter:
            raise RuntimeError(f"la préparation des plateaux Bambu Studio s'est arrêtée en erreur : {derniere}")
        return cible

    def stopper_processus(self) -> None:
        if self.processus and self.processus.poll() is None:
            if sys.platform == "win32":                        # production.py lance des processus enfants
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.processus.pid)], capture_output=True)
            else:
                self.processus.terminate()

    def stopper(self) -> None:
        self.arreter = True
        self.stopper_processus()


# =============================================================================
# 5. BOÎTES DE DIALOGUE (choisir un dossier, enregistrer sous) : tkinter dans un petit processus à part
# =============================================================================
_DIALOGUE = r"""
import sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True)
genre, titre, initial = sys.argv[1], sys.argv[2], sys.argv[3]
if genre == "dossier":
    c = filedialog.askdirectory(title=titre, initialdir=initial, mustexist=False)
else:
    c = filedialog.asksaveasfilename(title=titre, initialdir=initial, defaultextension=".toml",
                                     initialfile="mes_reglages.toml", filetypes=[("Réglages Lettrine", "*.toml")])
sys.stdout.buffer.write((c or "").encode("utf-8"))
"""


def dialogue(genre: str, titre: str, initial: Path) -> str | None:
    """Chemin choisi ("" = annulé), ou None si tkinter n'est pas disponible (la page propose alors un champ)."""
    try:
        r = subprocess.run([sys.executable, "-c", _DIALOGUE, genre, titre, str(initial)], capture_output=True,
                           timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode:
        return None
    return r.stdout.decode("utf-8", errors="replace").strip()


# =============================================================================
# 6. LE PETIT SERVEUR
# =============================================================================
def dossier_documents() -> Path:
    """Le dossier Documents de l'utilisateur (même déplacé dans OneDrive), à défaut le dossier personnel."""
    if sys.platform == "win32":
        try:
            import ctypes
            tampon = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, tampon) == 0 and tampon.value:   # CSIDL_PERSONAL
                return Path(tampon.value)
        except (OSError, AttributeError):
            pass
    d = Path.home() / "Documents"
    return d if d.is_dir() else Path.home()


def etat_dossier(chemin: Path) -> dict:
    """Pour la fenêtre « Tout générer » : le dossier contient-il déjà des pièces (on mélangerait deux fêtes) ?
    Renvoie aussi un nom libre à côté (« ... (2) »)."""
    n = sum(1 for _ in chemin.rglob("*.stl")) if chemin.is_dir() else 0
    libre = chemin
    k = 2
    while libre.exists() and (not libre.is_dir() or any(libre.iterdir())):
        libre = chemin.with_name(f"{chemin.name} ({k})")
        k += 1
    return dict(existe=chemin.exists(), stl=n, libre=str(libre))


def plans_dans(base: Path, url: str) -> list[dict]:
    """Les plans des plateaux d'un dossier de production (0_TEST_FINAL, 1_SOCLES..., un PNG par plateau)."""
    if not base.is_dir():
        return []
    return [dict(nom=f.stem.replace("_plan", ""), dossier=f.parent.name, url=url + f.relative_to(base).as_posix())
            for f in sorted(base.glob("[0-9]_*/*_plan.png"))]


class Application:
    """L'état partagé du serveur : réglages courants, fichier de réglages, liste de départ, tâches de fond."""

    def __init__(self, liste: Path | None = None, config: Path = CONFIG, donnees: Path | None = None):
        # donnees : où garder la liste en cours entre deux lancements (%APPDATA%\Lettrine ; les tests en donnent un autre)
        self.donnees = donnees or Path(os.environ.get("LETTRINE_DONNEES") or
                                       Path(os.environ.get("APPDATA") or Path.home()) / "Lettrine")
        self.liste_externe = None                 # une liste glissée sur le .bat pendant que Lettrine est ouvert
        self.fichier_reglages = config
        self.erreur_depart = ""
        try:
            self.cfg = mp.charger_config(config) if config.exists() else mp.Config()
        except (ValueError, tomllib.TOMLDecodeError) as e:
            self.cfg, self.erreur_depart = mp.Config(), str(e)
        self.liste_depart = []
        self.nom_liste = ""
        if liste:
            self.liste_depart = mp.lire_liste(liste)
            self.nom_liste = liste.name
        self.analyse = Analyse()
        self.generation = Generation()

    def demarrage(self) -> dict:
        return dict(schema=schema(), reglages=valeurs(self.cfg), origine=valeurs(mp.Config()), polices=polices(),
                    plaquettes=vignettes_plaquettes(), liste=self.liste_depart, nom_liste=self.nom_liste,
                    fichier_reglages=str(self.fichier_reglages), erreur_depart=self.erreur_depart,
                    bambu=bambu_present(self.cfg), plans=self.generation.etat.get("plans", []),
                    dossier_base=str(dossier_documents() / "Lettrine"), version_python=sys.version.split()[0],
                    liste_sauvee=self.lire_liste_en_cours())

    # --- la liste en cours, gardée d'un lancement à l'autre (corrections comprises) ---------------------------
    def lire_liste_en_cours(self) -> dict | None:
        f = self.donnees / "liste_en_cours.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) and isinstance(d.get("invites"), list) else None
        except (OSError, ValueError):
            return None

    def garder_liste(self, invites: list, nom: str) -> None:
        self.donnees.mkdir(parents=True, exist_ok=True)
        f = self.donnees / "liste_en_cours.json"
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_text(json.dumps(dict(invites=invites, nom=nom, le=time.strftime("%Y-%m-%d %H:%M")),
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)


def serveur(app: Application, port: int = PORT) -> ThreadingHTTPServer:
    hotes = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Requetes(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _envoyer(self, code: int, corps: bytes, type_: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)

        def _json(self, code: int, donnees) -> None:
            self._envoyer(code, json.dumps(donnees, ensure_ascii=False).encode("utf-8"), TYPES_MIME[".json"])

        def _fichier(self, base: Path, relatif: str) -> None:
            f = (base / relatif).resolve()
            if (base.resolve() in f.parents) and f.is_file() and f.suffix.lower() in TYPES_MIME:
                return self._envoyer(200, f.read_bytes(), TYPES_MIME[f.suffix.lower()])
            self._envoyer(404, b"introuvable", "text/plain")

        def do_GET(self):
            _DERNIER_SIGNE[0] = time.time()
            if self.headers.get("Host") not in hotes:         # protège contre les pages web qui viseraient ce port
                return self._envoyer(403, b"refuse", "text/plain")
            chemin = unquote(urlparse(self.path).path)
            if chemin in ("/", "/index.html"):
                return self._fichier(INTERFACE, "index.html")
            if chemin == "/api/demarrage":
                return self._json(200, app.demarrage())
            if chemin == "/api/signe":                         # la page fait signe ; elle reçoit une liste en attente
                if "page=1" in urlparse(self.path).query:
                    _SIGNE_PAGE[0] = time.time()
                    externe, app.liste_externe = app.liste_externe, None
                    return self._json(200, {"ok": True, "liste": externe})
                return self._json(200, {"ok": True, "page_active": time.time() - _SIGNE_PAGE[0] < 10})
            if chemin == "/api/analyse":
                return self._json(200, app.analyse.etat("faces=1" in urlparse(self.path).query))
            if chemin == "/api/generation":
                return self._json(200, app.generation.etat)
            if chemin == "/api/polices":
                return self._json(200, polices())
            if chemin.startswith("/fonts/"):
                return self._fichier(POLICES, chemin[len("/fonts/"):])
            if chemin.startswith("/generation/") and app.generation.etat.get("dossier"):   # plans de CETTE session
                return self._fichier(Path(app.generation.etat["dossier"]) / "plateaux_bambu",
                                     chemin[len("/generation/"):])
            return self._fichier(INTERFACE, chemin.lstrip("/"))

        def do_POST(self):
            _DERNIER_SIGNE[0] = time.time()
            if self.headers.get("Host") not in hotes or self.headers.get("Origin") not in (
                    None, f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                return self._json(403, {"erreur": "refusé"})
            try:
                taille = int(self.headers.get("Content-Length", 0))
                if taille > 40_000_000:
                    return self._json(413, {"erreur": "fichier trop gros"})
                d = json.loads(self.rfile.read(taille) or b"{}")
                route = urlparse(self.path).path
                rep = self.traiter(route, d)
                if rep is None:
                    return self._json(404, {"erreur": "introuvable"})
                self._json(200, rep)
            except ValueError as e:                            # réglage refusé, liste illisible... : message clair
                self._json(400, {"erreur": str(e)})
            except PermissionError as e:
                self._json(409, {"erreur": f"fichier ouvert dans un autre programme ? {e}"})
            except Exception as e:                             # noqa: BLE001
                self._json(500, {"erreur": f"{type(e).__name__} : {e}"})

        def traiter(self, route: str, d: dict):
            if route == "/api/bornes":                         # plages valables des curseurs
                return dict(bornes=bornes(d["reglages"], d["curseurs"]))
            if route == "/api/verifier":                       # juste valider les réglages
                cfg = config_depuis(d["reglages"])
                return dict(ok=True, absents_socle=mp.caracteres_absents_socle(cfg))
            if route == "/api/apercu":
                cfg = config_depuis(d["reglages"])
                rep = apercu(d["prenom"], d.get("categorie", ""), cfg)
                rep["absents_socle"] = mp.caracteres_absents_socle(cfg)
                return rep
            if route == "/api/analyser":
                return dict(version=app.analyse.lancer(d["prenoms"], config_depuis(d["reglages"])))
            if route == "/api/liste":
                liste = lire_liste_texte(d["nom"], base64.b64decode(d["donnees"]))
                return dict(liste=liste, nom=d["nom"], avertissements=diagnostic_liste(liste))
            if route == "/api/liste_externe":                  # 2e lancement avec une liste : on la passe à la page
                liste = lire_liste_texte(d["nom"], base64.b64decode(d["donnees"]))
                app.liste_externe = dict(liste=liste, nom=d["nom"], avertissements=diagnostic_liste(liste))
                return dict(ok=True)
            if route == "/api/liste_en_cours":                 # la page garde sa liste à chaque changement
                app.garder_liste(d.get("invites") or [], str(d.get("nom") or ""))
                return dict(ok=True)
            if route == "/api/dossier_etat":
                return etat_dossier(Path(d["chemin"]))
            if route == "/api/exemple":                        # « Essayer avec la liste d'exemple »
                f = mp.DOSSIER / "prenoms_exemple.csv"
                return dict(liste=mp.lire_liste(f), nom=f.name)
            if route == "/api/police":
                return dict(fichier=ajouter_police(d["nom"], base64.b64decode(d["donnees"])), polices=polices())
            if route == "/api/reglages/enregistrer":           # dans le fichier courant (config.toml) ou un autre
                cfg = config_depuis(d["reglages"])
                cible = Path(d.get("chemin") or app.fichier_reglages)
                if cible.suffix.lower() != ".toml":
                    raise ValueError("le fichier de réglages doit finir par .toml")
                enregistrer_toml(cfg, cible, app.fichier_reglages)
                app.cfg, app.fichier_reglages = cfg, cible
                return dict(chemin=str(cible))
            if route == "/api/reglages/toml":                  # le texte, pour un téléchargement
                return dict(texte=texte_toml(config_depuis(d["reglages"]), app.fichier_reglages))
            if route == "/api/reglages/lire":
                cfg = config_texte(d["texte"])
                return dict(reglages=valeurs(cfg))
            if route == "/api/choisir":
                initial = Path(d.get("initial") or mp.DOSSIER)
                return dict(chemin=dialogue(d["genre"], d.get("titre", "Lettrine"),
                                            initial if initial.exists() else mp.DOSSIER))
            if route == "/api/generer":
                cfg = config_depuis(d["reglages"])
                invites = [l for l in d["invites"] if str(l.get("prenom", "")).strip()]
                if not invites:
                    raise ValueError("la liste est vide")
                dossier = Path(d.get("dossier") or (dossier_documents() / "Lettrine" / time.strftime("%Y-%m-%d")))
                if not dossier.is_absolute():
                    dossier = dossier_documents() / "Lettrine" / dossier
                app.generation.lancer(invites, cfg, dossier, bool(d.get("plateaux")), bool(d.get("ouvrir", True)),
                                      str(d.get("langue") or "fr"))
                return dict(ok=True)
            if route == "/api/arreter":
                app.generation.stopper()
                return dict(ok=True)
            if route == "/api/ouvrir_dossier":                 # un dossier, ou la notice (.html) : rien d'autre
                c = Path(d["chemin"])
                if not (c.is_dir() or (c.is_file() and c.suffix.lower() == ".html")):
                    raise ValueError(f"introuvable : {c}")
                ouvrir_dossier(c)
                return dict(ok=True)
            return None

    return ThreadingHTTPServer(("127.0.0.1", port), Requetes)


def ouvrir_fenetre(port: int = PORT) -> None:
    """Une fenêtre Edge sans barre d'adresse (mode application) ; à défaut, le navigateur par défaut."""
    url = f"http://127.0.0.1:{port}/"
    for edge in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                 Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")):
        if edge.exists():
            subprocess.Popen([str(edge), f"--app={url}", "--window-size=1600,1000"])
            return
    import webbrowser
    webbrowser.open(url)


def deja_lance(port: int = PORT) -> dict | None:
    """None si Lettrine ne tourne pas ; sinon {page_active: une fenêtre Lettrine est ouverte en ce moment}."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/signe", timeout=1) as r:
            return json.loads(r.read() or b"{}")
    except (OSError, ValueError):
        return None


def transmettre_liste(liste: Path, port: int = PORT) -> str:
    """Une liste glissée sur le .bat alors que Lettrine est déjà ouvert : envoyée à la fenêtre ouverte.
    Renvoie "" si c'est fait, sinon le message d'erreur."""
    import urllib.error
    import urllib.request
    corps = json.dumps(dict(nom=liste.name, donnees=base64.b64encode(liste.read_bytes()).decode("ascii"))).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/liste_externe", data=corps,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            return ""
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}").get("erreur", str(e))
    except OSError as e:
        return str(e)


def prevenir(message: str) -> None:
    """Une petite fenêtre Windows (la console du .bat se ferme tout de suite, un print ne se verrait pas)."""
    print(message)
    if sys.platform == "win32" and not os.environ.get("LETTRINE_SANS_FENETRE"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "Lettrine", 0x40 | 0x40000)   # info, au premier plan
        except (OSError, AttributeError):
            pass


def main(argv=None) -> int:
    mp.console_utf8()
    argv = sys.argv[1:] if argv is None else argv
    sans_fenetre = "--sans-fenetre" in argv or bool(os.environ.get("LETTRINE_SANS_FENETRE"))   # (tests du lanceur)
    fichiers = [a for a in argv if not a.startswith("--")]
    deja = deja_lance()
    if deja is not None:
        message = ""
        if fichiers and Path(fichiers[0]).is_file():
            erreur = transmettre_liste(Path(fichiers[0]))
            message = (f"La liste « {Path(fichiers[0]).name} » n'a pas pu être chargée : {erreur}" if erreur
                       else f"La liste « {Path(fichiers[0]).name} » a été chargée dans la fenêtre Lettrine déjà ouverte.")
        if deja.get("page_active"):
            prevenir((message + "\n\n" if message else "") + "Lettrine est déjà ouvert : sa fenêtre est peut-être "
                     "derrière les autres (regarde dans la barre des tâches).")
        else:                                           # serveur encore là mais fenêtre fermée : on la rouvre
            if message:
                print(message)
            if not sans_fenetre:
                ouvrir_fenetre()
        return 0
    liste = Path(fichiers[0]) if fichiers else None
    if liste and not liste.exists():
        print(f"Liste introuvable : {liste}")
        liste = None
    try:
        app = Application(liste)
    except ValueError as e:
        print(e)
        app = Application(None)
    srv = serveur(app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Lettrine est ouvert sur http://127.0.0.1:{PORT}/ (rien ne sort de cet ordinateur).")
    print("Fermer la fenêtre Lettrine suffit : ce programme s'arrête tout seul deux minutes après.")
    if not sans_fenetre:
        ouvrir_fenetre()
    try:
        while time.time() - _DERNIER_SIGNE[0] < 120 or app.generation.etat["en_cours"]:
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    app.generation.stopper()
    srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
