#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Les plateaux définitifs, prêts à imprimer, dans un seul dossier (IMPRESSION_FINALE par défaut).

  python production.py                  -> tout : pièces, rangement, tranchage, plans, suivi
  python production.py --sans-trancher  -> plus rapide : projets non tranchés (pour vérifier le rangement)

Ce que ça fait, dans l'ordre :
  1. génère les pièces de la liste (production_liste, colonnes prenom + categorie) ;
  2. range chaque famille sur le MOINS de plateaux possible (la règle du projet) : rangement sur le vrai
     contour des pièces (pas leur rectangle), quatre orientations, plusieurs ordres essayés, on garde le meilleur ;
  3. un plateau = une famille + un groupe = une couleur : lettres hommes, prénoms femmes... (homme + garçon =
     « hommes », femme + fille = « femmes »), socles, plaquettes (3 couleurs, AMS) ;
  4. chaque plateau est tranché par la ligne de commande de Bambu Studio (positions gardées), avec son plan
     (vue de dessus, prénom écrit sur chaque pièce) ;
  5. un LISEZ-MOI.html (ordre d'impression, couleurs, temps, grammes) et deux fichiers de suivi (plateaux,
     invités) ; les colonnes remplies à la main dans le suivi sont gardées quand on relance.
  6. le test final (0_TEST_FINAL) : un marque-place complet par groupe, à imprimer avec les bobines définitives.

Rien n'est envoyé à l'imprimante.
"""
from __future__ import annotations

import argparse
import csv
import html
import math
import os
import random
import re
import shutil
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import bambu
import marque_places as mp

PLATEAU = bambu.PLATEAU_A1
GROUPES = {"homme": "hommes", "garçon": "hommes", "garcon": "hommes", "femme": "femmes", "fille": "femmes",
           "": "tous", "tous": "tous"}        # sans catégorie : une seule couleur pour tout le monde (couleurs.lettre)
ORDRE_GROUPES = ("hommes", "femmes", "tous")
NOTES_GROUPES = {"hommes": "hommes et garçons", "femmes": "femmes et filles", "tous": "tout le monde"}


def cle_couleur(sorte: str, groupe: str) -> str:
    """("lettre", "femmes") -> lettre_femmes ; ("lettre", "tous") -> lettre."""
    return sorte if groupe == "tous" else f"{sorte}_{groupe}"


def couleur(cfg: mp.Config, cle: str) -> tuple[str, str]:
    """« rose pâle #F2B8C6 » -> ("rose pâle", "#F2B8C6")."""
    nom, hexa = cfg.couleurs[cle].rsplit(" ", 1)
    return nom.strip(), hexa.upper()


# =============================================================================
# 1. Empreinte des pièces sur le plateau (masques sur une grille)
# =============================================================================
def triangles_stl(chemin: Path) -> np.ndarray:
    brut = Path(chemin).read_bytes()
    return np.frombuffer(brut[84:], dtype=bambu._STL)["v"].astype(np.float64)


def tourner_xy(v: np.ndarray, degres: float) -> np.ndarray:
    """Même rotation que bambu.poser_stl (sens trigonométrique, vue de dessus)."""
    if not degres:
        return v.copy()
    a = math.radians(degres)
    c, s = math.cos(a), math.sin(a)
    r = v.copy()
    r[..., 0] = v[..., 0] * c - v[..., 1] * s
    r[..., 1] = v[..., 0] * s + v[..., 1] * c
    return r


def masque(tri: np.ndarray, degres: float, grille: float, dilatation: int) -> tuple[np.ndarray, tuple[int, int]]:
    """
    Empreinte vue de dessus de la pièce tournée, sur une grille de pas `grille` (ligne = y, colonne = x),
    grossie de `dilatation` cases. Retourne (masque, décalage) : si la case [0, 0] du masque est posée en (gx, gy),
    le coin avant gauche de l'encombrement de la pièce est en (gx + décalage[0], gy + décalage[1]).
    Une case est pleine dès que le tracé la touche (à une demi-case près) : garder une grille fine.
    """
    v = tourner_xy(tri, degres)
    a, b, c = v[:, 0], v[:, 1], v[:, 2]
    nz = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    v = v[np.abs(nz) > 1e-9]                    # les parois verticales ne couvrent rien vues de dessus
    xmin, ymin = v[..., 0].min(), v[..., 1].min()
    pad = dilatation + 2
    largeur = int(math.ceil((v[..., 0].max() - xmin) / grille)) + 2 * pad + 1
    hauteur = int(math.ceil((v[..., 1].max() - ymin) / grille)) + 2 * pad + 1
    img = Image.new("L", (largeur, hauteur), 0)
    d = ImageDraw.Draw(img)
    px = (v[..., 0] - xmin) / grille + pad
    py = (v[..., 1] - ymin) / grille + pad
    for t in range(len(v)):
        d.polygon([(px[t, 0], py[t, 0]), (px[t, 1], py[t, 1]), (px[t, 2], py[t, 2])], fill=255)
    taille = 2 * max(dilatation, 0) + 1
    img = img.filter(ImageFilter.MaxFilter(taille)) if dilatation >= 0 else img
    m = np.array(img) > 0
    lignes, colonnes = np.nonzero(m)
    r0, c0 = lignes.min(), colonnes.min()
    return m[r0:lignes.max() + 1, c0:colonnes.max() + 1], (pad - c0, pad - r0)


@dataclass
class Piece:
    """Une pièce à poser : son nom (affiché sur le plan et dans Bambu Studio) et sa géométrie."""
    nom: str
    cle: str                                   # identifiant unique sur le plateau
    tri: np.ndarray                            # triangles (pour l'empreinte)
    stl: Path | None = None                    # pièce d'une seule couleur : le STL
    parties: list = field(default_factory=list)  # pièce multicolore : [(nom, Manifold, n° de filament)]
    invite: str = ""                           # le prénom de l'invité (suivi)
    masques: dict = field(default_factory=dict)  # rotation -> (masque grossi, décalage, masque exact, décalage)
    surface: float = 0.0                       # mm² d'empreinte réelle
    contour: list | None = None                # contour vu de dessus [(x, y)] : rangement sparrow, rotation libre
    forme: str = ""                            # pièces identiques = même forme (même contour)


_CACHE_MASQUES: dict = {}


def preparer(piece: Piece, cfg: mp.Config, source: str, espace: float | None = None) -> Piece:
    """Calcule les masques de chaque orientation (une seule fois par géométrie identique). `espace` : écart voulu
    autour de cette pièce (par défaut production_espace)."""
    g = cfg.production_grille
    dil = int(math.ceil((cfg.production_espace if espace is None else espace) / 2 / g))
    cle = (source, g, dil, tuple(cfg.production_rotations))
    if cle not in _CACHE_MASQUES:
        res = {}
        for r in cfg.production_rotations:
            mg, dg = masque(piece.tri, r, g, dil)
            m0, d0 = masque(piece.tri, r, g, -1)
            res[r] = (mg, dg, m0, d0)
        _CACHE_MASQUES[cle] = res
    piece.masques = _CACHE_MASQUES[cle]
    m0 = piece.masques[cfg.production_rotations[0]][2]
    piece.surface = float(m0.sum()) * g * g
    return piece


# =============================================================================
# 2. Rangement : le moins de plateaux possible
# =============================================================================
@dataclass
class Plateau:
    occupe: np.ndarray
    poses: list = field(default_factory=list)      # (pièce, rotation, x_mm, y_mm) : coin avant gauche de la pièce
    _fft: dict = field(default_factory=dict)
    tour: tuple | None = None                      # (x0, y0, x1, y1) de la place gardée pour la tour de purge, si placée


def plateau_vide(cfg: mp.Config, tour: bool) -> Plateau:
    """La grille du plateau, avec le bord, le coin arrière droit et (multicolore) la place de la tour de purge."""
    g = cfg.production_grille
    n = int(round(PLATEAU / g))
    occ = np.zeros((n, n), bool)
    dil = int(math.ceil(cfg.production_espace / 2 / g))
    bord = max(0, int(math.ceil(cfg.production_marge / g)) - dil)
    if bord:
        occ[:bord, :] = occ[-bord:, :] = occ[:, :bord] = occ[:, -bord:] = True
    zones = [cfg.production_zone_libre] + ([cfg.production_zone_tour] if tour else [])
    for x0, y0, x1, y1 in (z for z in zones if z):
        occ[int(y0 / g):int(math.ceil(y1 / g)), int(x0 / g):int(math.ceil(x1 / g))] = True
    return Plateau(occ)


_FFT_MASQUES: dict = {}


def _places_libres(p: Plateau, m: np.ndarray) -> np.ndarray | None:
    """Pour chaque position (gy, gx) du coin du masque : True si le masque n'y touche rien (corrélation par FFT)."""
    n0, n1 = p.occupe.shape
    h, w = m.shape
    if h > n0 or w > n1:
        return None
    s = (n0 + h, n1 + w)
    if s not in p._fft:
        p._fft[s] = np.fft.rfft2(p.occupe.astype(np.float32), s)
    cle = (id(m), s)
    if cle not in _FFT_MASQUES:
        _FFT_MASQUES[cle] = (m, np.conj(np.fft.rfft2(m.astype(np.float32), s)))   # m gardé : id() reste unique
    c = np.fft.irfft2(p._fft[s] * _FFT_MASQUES[cle][1], s)
    return c[:n0 - h + 1, :n1 - w + 1] < 0.5


def poser(p: Plateau, piece: Piece, cfg: mp.Config, critere: str = "bas") -> bool:
    """Pose la pièce au plus près de l'avant gauche du plateau : critere "bas" = l'orientation et la place qui montent
    le moins (on remplit par rangées), "gauche" = qui débordent le moins à droite (par colonnes).
    False si elle ne tient nulle part sur ce plateau."""
    g = cfg.production_grille
    meilleur = None
    for r, (mg, dg, _, _) in piece.masques.items():
        libres = _places_libres(p, mg)
        if libres is None or not libres.any():
            continue
        ys, xs = np.nonzero(libres)
        if critere == "bas":
            bord = ys + mg.shape[0]
            i = np.lexsort((xs, bord))[0]
            cle = (bord[i], xs[i])
        else:
            bord = xs + mg.shape[1]
            i = np.lexsort((ys, bord))[0]
            cle = (bord[i], ys[i])
        if meilleur is None or cle < meilleur[0]:
            meilleur = (cle, r, ys[i], xs[i])
    if meilleur is None:
        return False
    _, r, gy, gx = meilleur
    mg, dg = piece.masques[r][:2]
    p.occupe[gy:gy + mg.shape[0], gx:gx + mg.shape[1]] |= mg
    p._fft.clear()
    p.poses.append((piece, r, round((gx + dg[0]) * g, 3), round((gy + dg[1]) * g, 3)))
    return True


def ranger_ordre(pieces: list[Piece], cfg: mp.Config, tour: bool, critere: str = "bas") -> list[Plateau]:
    """Premier plateau où ça rentre, dans l'ordre donné ; un nouveau plateau seulement si aucun ne convient."""
    plateaux: list[Plateau] = []
    for piece in pieces:
        if not any(poser(p, piece, cfg, critere) for p in plateaux):
            plateaux.append(plateau_vide(cfg, tour))
            if not poser(plateaux[-1], piece, cfg, critere):
                raise ValueError(f"{piece.nom} ne tient pas sur un plateau vide")
    return plateaux


def ranger(pieces: list[Piece], cfg: mp.Config, tour: bool = False) -> list[Plateau]:
    """Essaie plusieurs ordres (les plus grandes d'abord, les plus longues d'abord, puis au hasard autour), chacun
    rangé par rangées puis par colonnes, et garde ce qui fait le moins de plateaux ; à égalité, celui dont le dernier
    plateau est le plus vide (place pour le rab). S'arrête dès que le minimum théorique est atteint.
    Pièces toutes identiques (socles, plaquettes) : l'ordre ne change rien, un seul ordre essayé."""
    def dims(pc):
        m = pc.masques[cfg.production_rotations[0]][0]
        return m.shape
    ordres = [sorted(pieces, key=lambda pc: -pc.surface),
              sorted(pieces, key=lambda pc: -max(dims(pc))),
              sorted(pieces, key=lambda pc: (-dims(pc)[0], -pc.surface)),
              sorted(pieces, key=lambda pc: (-dims(pc)[1], -pc.surface))]
    hasard = random.Random(20250614)
    while len(ordres) < max(1, cfg.production_essais):
        ordres.append(sorted(pieces, key=lambda pc: -pc.surface * hasard.uniform(0.6, 1.4)))
    if len({id(pc.masques) for pc in pieces}) == 1:
        ordres = ordres[:1]
    essais = [(ordre, critere) for ordre in ordres for critere in ("bas", "gauche")]
    if len(essais) <= 2:                       # pièces identiques : deux essais, sur place (le rab en a besoin)
        resultats = [ranger_ordre(o, cfg, tour, c) for o, c in essais]
    else:                                      # un essai par cœur du processeur
        index = {id(pc): i for i, pc in enumerate(pieces)}
        legeres = [Piece(pc.nom, pc.cle, None, masques=pc.masques, surface=pc.surface) for pc in pieces]
        taches = [([index[id(pc)] for pc in o], c) for o, c in essais]
        with ProcessPoolExecutor(max_workers=os.cpu_count(), initializer=_init_essai,
                                 initargs=(legeres, cfg, tour)) as pool:
            brut = list(pool.map(_essai, taches))
        resultats = []
        for plateaux in brut:
            res = []
            for poses in plateaux:
                pl = Plateau(None)
                pl.poses = [(pieces[i], r, x, y) for i, r, x, y in poses]
                res.append(pl)
            resultats.append(res)
    return min(resultats, key=lambda res: (len(res), sum(pc.surface for pc, *_ in res[-1].poses)))


_ESSAI: tuple = ()


def _init_essai(pieces, cfg, tour) -> None:
    global _ESSAI
    _ESSAI = (pieces, cfg, tour)


def _essai(tache) -> list:
    """Un essai de rangement dans un processus à part : renvoie [(n° de pièce, rotation, x, y)] par plateau."""
    pieces, cfg, tour = _ESSAI
    ordre, critere = tache
    index = {id(pieces[i]): i for i in ordre}
    res = ranger_ordre([pieces[i] for i in ordre], cfg, tour, critere)
    return [[(index[id(pc)], r, x, y) for pc, r, x, y in p.poses] for p in res]


def _tourner_contour(contour: list, degres: float) -> np.ndarray:
    v = np.array([(x, y, 0.0) for x, y in contour])
    return tourner_xy(v, degres)[:, :2]


def _sparrow(groupes: dict, cfg: mp.Config, tour: bool, secondes: int, graine: int, espace: float):
    """Une bande de la profondeur utile du plateau, la plus courte possible (sparrow, KU Leuven 2025). `groupes` :
    forme -> pièces identiques. Renvoie (longueur de la bande, [(pièce ou "tour", rotation, x, y)]) : x, y = coin avant
    gauche de l'encombrement de la pièce tournée, sans la marge du plateau."""
    import spyrrow
    utile = PLATEAU - 2 * cfg.production_marge
    formes = list(groupes)
    items = [spyrrow.Item(f"f{i}", groupes[f][0].contour, len(groupes[f]), None) for i, f in enumerate(formes)]
    if tour:
        c = cfg.production_tour_taille
        items.append(spyrrow.Item("tour", [(0, 0), (c, 0), (c, c), (0, c)], 1, [0.0]))
    inst = spyrrow.StripPackingInstance("plateau", utile, items)
    sol = inst.solve(spyrrow.StripPackingConfig(min_items_separation=espace,
                                                total_computation_time=max(1, int(secondes)), seed=graine))
    restants = {f: list(groupes[f]) for f in formes}
    poses = []
    for pl in sol.placed_items:
        if pl.id == "tour":
            c = cfg.production_tour_taille
            poses.append(("tour", 0.0, pl.translation[0], pl.translation[1]))
            continue
        piece = restants[formes[int(pl.id[1:])]].pop()
        v = _tourner_contour(piece.contour, pl.rotation)
        poses.append((piece, pl.rotation, v[:, 0].min() + pl.translation[0], v[:, 1].min() + pl.translation[1]))
    return sol.width, poses


def ranger_sparrow(pieces: list[Piece], cfg: mp.Config, tour: bool = False, espace: float | None = None) -> list[Plateau]:
    """
    Rangement « nesting » des prénoms (« un vrai Tetris »). Aucune formule ne donne le rangement optimal
    (problème NP-complet) ; sparrow est la meilleure méthode publiée (open source) : il serre des contours exacts,
    rotation libre, écart production_espace_prenoms, en résorbant peu à peu les chevauchements.
    1. Tout dans une seule bande de la profondeur du plateau : sa longueur dit combien de plateaux il faut au moins.
    2. La bande est coupée en K paquets d'aire égale (de gauche à droite), chaque paquet est rangé sur son plateau
       avec la tour de purge comme une pièce de plus. Un paquet qui déborde cède sa pièce la plus à droite au suivant.
    """
    utile = PLATEAU - 2 * cfg.production_marge
    m = cfg.production_marge
    secondes = cfg.production_sparrow_secondes
    groupes: dict = {}
    for pc in pieces:
        groupes.setdefault(pc.forme, []).append(pc)
    espace = cfg.production_espace_prenoms if espace is None else espace
    longueur, poses = _sparrow(groupes, cfg, False, secondes, 20250614, espace)
    aire_tour = (cfg.production_tour_taille + espace) ** 2 if tour else 0
    k = max(1, math.ceil(longueur / utile))
    while (longueur * utile + k * aire_tour) / (utile * utile) > k * 0.97:
        k += 1
    centre = []
    for piece, r, x, y in poses:
        v = _tourner_contour(piece.contour, r)
        centre.append((x + (v[:, 0].max() - v[:, 0].min()) / 2, piece))
    centre.sort(key=lambda c: c[0])
    total = sum(pc.surface for _, pc in centre)
    paquets = [[] for _ in range(k)]
    cumul = 0.0
    for _, pc in centre:
        paquets[min(k - 1, int(cumul / total * k))].append(pc)
        cumul += pc.surface
    plateaux = []
    i = 0
    while i < len(paquets):
        paquet = paquets[i]
        g: dict = {}
        for pc in paquet:
            g.setdefault(pc.forme, []).append(pc)
        for essai in range(2):
            longueur, poses = _sparrow(g, cfg, tour, secondes // 2 * (essai + 1), 20250614 + i + 100 * essai, espace)
            if longueur <= utile + 1e-6:
                break
        if longueur > utile + 1e-6:              # ne tient pas : la pièce la plus à droite passe au paquet suivant
            droite = max((p for p in poses if p[0] != "tour"),
                         key=lambda p: p[2] + np.ptp(_tourner_contour(p[0].contour, p[1])[:, 0]))
            paquet.remove(droite[0])
            if i + 1 == len(paquets):
                paquets.append([])
            paquets[i + 1].insert(0, droite[0])
            continue
        p = Plateau(None)
        for piece, r, x, y in poses:
            if piece == "tour":
                c = cfg.production_tour_taille
                p.tour = (x + m, y + m, x + m + c, y + m + c)
            else:
                p.poses.append((piece, round(r, 4), round(x + m, 3), round(y + m, 3)))
        plateaux.append(p)
        i += 1
    return plateaux


def minimum_theorique(pieces: list[Piece], cfg: mp.Config, tour: bool) -> int:
    """Surface des pièces / surface utile du plateau (bords et zones vides retirés), arrondi au-dessus."""
    utile = (PLATEAU - 2 * cfg.production_marge) ** 2
    for x0, y0, x1, y1 in [z for z in [cfg.production_zone_libre] if z] + ([cfg.production_zone_tour] if tour else []):
        utile -= (x1 - x0) * (y1 - y0)
    return max(1, math.ceil(sum(pc.surface for pc in pieces) / utile))


# =============================================================================
# 3. Les familles de pièces
# =============================================================================
def lire_liste(chemin: Path) -> list[tuple[str, str]]:
    """[(prénom, groupe)] dans l'ordre du fichier, un par invité (les doublons restent deux invités ; une quantité
    de 2 compte pour deux). CSV ou JSON, voir marque_places.lire_liste : la catégorie est obligatoire ici."""
    invites = []
    for l in mp.lire_liste(chemin):
        cat = l["categorie"].strip().lower()
        groupe = GROUPES.get(mp.sans_accents(cat)) or GROUPES.get(cat)
        if not groupe:
            raise ValueError(f"{chemin.name} : catégorie inconnue pour {l['prenom']} : « {l['categorie']} » "
                             f"(attendu : {', '.join(sorted(GROUPES))})")
        invites += [(l["prenom"], groupe)] * l["quantite"]
    return invites


def numeroter(noms: list[str]) -> list[str]:
    """Lucas, Lucas -> Lucas (1), Lucas (2) : un nom unique par pièce dans Bambu Studio."""
    total = {n: noms.count(n) for n in noms}
    vus: dict[str, int] = {}
    res = []
    for n in noms:
        vus[n] = vus.get(n, 0) + 1
        res.append(f"{n} ({vus[n]})" if total[n] > 1 else n)
    return res


def plaquette_parties(cfg: mp.Config) -> list:
    """La plaquette définitive en trois pièces (fond 1, texte 2, cadre 3), hauteurs calées sur les couches de 0,20."""
    fond = mp.caler_sur_couches(cfg.plaquette_fond, 0.20, 0.20)
    relief = mp.caler_sur_couches(fond + cfg.plaquette_relief, 0.20, 0.20) - fond
    p = mp.solides_plaquette_relief(cfg, cfg.plaquette_modele, cfg.plaquette_largeur, cfg.plaquette_hauteur,
                                    fond=fond, relief=relief)
    parties = [("fond", p["blanc"], 1), ("texte", p["texte"], 2)]
    if p["decor"] is not None:
        parties.append(("cadre", p["decor"], 3))
    return parties


def triangles_parties(parties: list) -> np.ndarray:
    return np.vstack([mp.triangles_propres(m).astype(np.float64) for _, m, _ in parties])


def tourner_poser(m, degres: float, x: float, y: float, reference) -> object:
    """Tourne un solide comme tourner_xy, puis le déplace pour que l'encombrement de `reference` (tournée de même)
    ait son coin avant gauche en (x, y), le dessous à z = 0."""
    a = math.radians(degres)
    c, s = math.cos(a), math.sin(a)
    mat = np.array([[c, -s, 0, 0], [s, c, 0, 0], [0, 0, 1, 0]], float)
    b = reference.transform(mat).bounding_box()
    return m.transform(mat).translate((x - b[0], y - b[1], -b[2]))


# =============================================================================
# 4. Écrire les plateaux
# =============================================================================
def retouches(cfg: mp.Config) -> dict:
    """Ce qu'on change au profil de tranchage pour les socles, lettres et prénoms : le remplissage (motif gardé)."""
    return {"sparse_infill_density": f"{cfg.production_remplissage}%"}


def ecrire_plateau_mono(p: Plateau, chemin: Path, hexa: str, cfg: mp.Config, trancher: bool) -> dict:
    """Un plateau d'une seule couleur : les STL posés à leur place, repassés par Bambu Studio (sans « arranger »)."""
    travail = chemin.parent / f"_{chemin.stem}_pieces"
    shutil.rmtree(travail, ignore_errors=True)
    poses = []
    for piece, r, x, y in p.poses:
        nom = re.sub(r'[<>:"/\\|?*]', "-", piece.cle)
        poses.append(bambu.poser_stl(piece.stl, travail / f"{nom}.stl", x, y, r))
    res = bambu.plateau(poses, chemin, cfg, trancher=trancher, arranger=False, couleur=hexa, retouches=retouches(cfg))
    bambu.extraire_vignette(chemin, chemin.with_name(chemin.stem + "_vue_bambu.png"))
    shutil.rmtree(travail, ignore_errors=True)
    shutil.rmtree(chemin.parent / f"_{chemin.stem}_bambu", ignore_errors=True)
    verifier_positions(res.get("positions", {}), chemin)
    return res


def ecrire_plateau_multi(p: Plateau, chemin: Path, couleurs: list[str], cfg: mp.Config, trancher: bool,
                         remplissage: bool = True, tour_avancee: bool = False, tour_xy: tuple | None = None) -> dict:
    """Un plateau multicolore (AMS) : chaque pièce garde son filament (voir bambu.ecrire_3mf_multipieces)."""
    objets = []
    for piece, r, x, y in p.poses:
        ref = piece.parties[0][1]
        for _, m, _ in piece.parties[1:]:
            ref = ref + m
        objets.append((piece.cle, (0, 0), [(n, tourner_poser(m, r, x, y, ref), f) for n, m, f in piece.parties]))
    ret = dict(retouches(cfg)) if remplissage else {}
    if tour_avancee:                       # valeurs en texte simple (pas en liste), sinon Bambu Studio les ignore
        ret.update(wipe_tower_x="15", wipe_tower_y="150")
    if tour_xy:                            # place gardée par le rangement ; la tour (35 mm) au milieu, bordure autour
        bord = (cfg.production_tour_taille - 35.0) / 2
        ret.update(wipe_tower_x=f"{tour_xy[0] + bord:.2f}", wipe_tower_y=f"{tour_xy[1] + bord:.2f}")
    res = bambu.projet_multicouleur(objets, chemin, cfg, couleurs, process=cfg.bambu_process, trancher=trancher,
                                    retouches=ret or None)
    if chemin.with_suffix(".png").exists():
        chemin.with_suffix(".png").replace(chemin.with_name(chemin.stem + "_vue_bambu.png"))
    verifier_positions(bambu.positions_3mf(chemin), chemin)
    return res


def verifier_positions(positions: dict, chemin: Path) -> None:
    """Toutes les pièces doivent être dans la zone imprimable : sinon Bambu Studio a bougé quelque chose."""
    for nom, (x0, y0, x1, y1) in positions.items():
        if x0 < -0.01 or y0 < -0.01 or x1 > PLATEAU + 0.01 or y1 > PLATEAU + 0.01:
            raise RuntimeError(f"{chemin.name} : {nom} sort du plateau ({x0:.1f}, {y0:.1f}, {x1:.1f}, {y1:.1f})")


def dessiner_plan(p: Plateau, chemin: Path, titre: str, sous_titre: str, couleurs_pieces: list[str],
                  cfg: mp.Config, tour: bool) -> None:
    """Vue de dessus du plateau : chaque pièce à sa place, dans sa couleur, avec le prénom écrit dessus ;
    la liste des prénoms à droite."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    g = cfg.production_grille
    fig = plt.figure(figsize=(13, 8.6), dpi=110)
    ax = fig.add_axes([0.03, 0.04, 0.62, 0.84])
    ax.add_patch(Rectangle((0, 0), PLATEAU, PLATEAU, fc="#E9E9EC", ec="#555", lw=1.2))
    zones = ([("coin libre", cfg.production_zone_libre)] if cfg.production_zone_libre else []) \
        + ([("tour de purge", p.tour or cfg.production_zone_tour)] if tour else [])
    for nom, (x0, y0, x1, y1) in zones:
        ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc="none", ec="#999", hatch="///", lw=0.6))
        ax.text((x0 + x1) / 2, (y0 + y1) / 2, nom, ha="center", va="center", fontsize=7, color="#777", rotation=90
                if (y1 - y0) > (x1 - x0) * 1.5 else 0)
    from matplotlib.patches import Polygon as Poly
    for k, (piece, r, x, y) in enumerate(p.poses):
        coul = couleurs_pieces[k] if k < len(couleurs_pieces) else "#CCCCCC"
        if r not in piece.masques:             # rotation libre (sparrow) : on dessine le contour
            v = _tourner_contour(piece.contour, r)
            v = v - v.min(axis=0) + (x, y)
            ax.add_patch(Poly(v, closed=True, fc=coul, ec="#333", lw=0.5, zorder=2))
            cx, cy = v.mean(axis=0)
            ang = (-(r % 180) if (r % 180) <= 90 else 180 - (r % 180))
            ax.text(cx, cy, piece.nom, ha="center", va="center", fontsize=7.5, weight="bold", color="#111",
                    rotation=-ang if abs(ang) < 60 else 0, zorder=4,
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))
            continue
        _, _, m0, d0 = piece.masques[r]
        rgb = np.array([int(coul[i:i + 2], 16) for i in (1, 3, 5)]) / 255
        img = np.zeros(m0.shape + (4,))
        img[m0] = list(rgb) + [1.0]
        x0, y0 = x - d0[0] * g, y - d0[1] * g
        ax.imshow(img, origin="lower", extent=(x0, x0 + m0.shape[1] * g, y0, y0 + m0.shape[0] * g),
                  interpolation="nearest", zorder=2)
        ax.contour(np.pad(m0, 1).astype(float), levels=[0.5], colors="#333", linewidths=0.5, zorder=3,
                   extent=(x0 - g, x0 + (m0.shape[1] + 1) * g, y0 - g, y0 + (m0.shape[0] + 1) * g))
        ys, xs = np.nonzero(m0)
        cx, cy = x0 + (xs.mean() + 0.5) * g, y0 + (ys.mean() + 0.5) * g
        haut = m0.shape[0] > m0.shape[1] * 1.6
        ax.text(cx, cy, piece.nom, ha="center", va="center", fontsize=7.5, weight="bold", color="#111",
                rotation=90 if haut else 0, zorder=4,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))
    ax.set_xlim(-4, PLATEAU + 4)
    ax.set_ylim(-14, PLATEAU + 4)
    ax.text(PLATEAU / 2, -9, "▼ AVANT du plateau (côté porte)  ▼", ha="center", fontsize=9, color="#444")
    ax.set_aspect("equal")
    ax.axis("off")
    fig.text(0.03, 0.95, titre, fontsize=17, weight="bold")
    fig.text(0.03, 0.91, sous_titre, fontsize=11, color="#333")
    noms = sorted((pc.nom for pc, *_ in p.poses), key=mp.sans_accents)
    col = 26
    for i in range(0, len(noms), col):
        fig.text(0.68 + 0.105 * (i // col), 0.86, "\n".join(noms[i:i + col]), fontsize=9.5, va="top",
                 family="DejaVu Sans")
    fig.text(0.68, 0.89, f"{len(noms)} pièces :", fontsize=10.5, weight="bold")
    fig.savefig(chemin)
    plt.close(fig)


# =============================================================================
# 5. Le tout
# =============================================================================
@dataclass
class Famille:
    cle: str                 # ex. "lettres_hommes"
    titre: str               # ex. "LETTRES HOMMES"
    pieces: list
    couleurs: list           # [(nom, hexa)] : 1 pour un plateau mono, plusieurs pour l'AMS
    rab: bool = False        # socles et plaquettes : on complète le dernier plateau, sans en ajouter
    rab_modele: Piece | None = None
    note: str = ""
    gabarit: bool = False    # pièces identiques et rectangulaires : quadrillage exact (gabarit_rectangles)
    plan: int = 0            # couleur des pièces sur le plan (indice dans couleurs) : le doré se voit mieux que le blanc


def parties_prenom(prenom: str, cfg: mp.Config, n_blanc: int, n_lisere: int) -> tuple[list, list]:
    """Le prénom blanc et son liseré doré, deux pièces d'un même objet (une bobine chacune), et le contour du
    prénom vu de dessus (le liseré est dedans ; le dessous, rétréci par le pied d'éléphant, aussi)."""
    pc = mp.construire(prenom, cfg)
    return ([("Prénom", mp.solide_prenom(pc, cfg), n_blanc), ("Liseré", mp.solide_lisere(pc, cfg), n_lisere)],
            contour_prenom(pc))


def contour_maillage(tri: np.ndarray) -> list:
    """Silhouette vue de dessus d'une pièce posée à plat (union des triangles projetés), contour extérieur seul
    (sparrow ne loge rien dans les trous d'une pièce), simplifié à 0,05 mm près."""
    from shapely import union_all
    from shapely.geometry import Polygon as P
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    nz = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    tri = tri[np.abs(nz) > 1e-9]
    vue = union_all([P(t[:, :2]) for t in tri]).buffer(0.01).buffer(-0.01)
    if vue.geom_type != "Polygon":
        vue = max(vue.geoms, key=lambda g: g.area)
    return [tuple(c) for c in list(P(vue.exterior).simplify(0.05).exterior.coords)[:-1]]


def contour_prenom(pc) -> list:
    """Contour extérieur du prénom (d'un seul tenant), simplifié à 0,05 mm près."""
    return [tuple(c) for c in list(pc.nom.simplify(0.05).exterior.coords)[:-1]]


def famille_prenoms(cfg: mp.Config, invites: list[tuple[str, str]], dossier_pieces: Path) -> Famille:
    """Prénoms tous pareils : un seul lot pour tous les invités, « uni » (une bobine,
    couleurs.prenom) ou « lisere » (blanc + liseré doré posé dessus, AMS 2 bobines)."""
    prenoms = [p for p, _ in invites]
    pieces, cache = [], {}
    lisere = cfg.production_prenoms == "lisere"
    for prenom, nom in zip(prenoms, numeroter(prenoms)):
        stl = dossier_pieces / "stl" / f"{mp.nom_fichier(prenom, cfg)}_prenom.stl"
        e = cfg.production_espace_prenoms
        if lisere:
            if prenom not in cache:
                cache[prenom] = parties_prenom(prenom, cfg, 1, 2)
            parties, contour = cache[prenom]
            tri = triangles_parties(parties)
            pc = Piece(nom=nom, cle=f"{nom} - prenom", tri=tri, invite=nom, parties=parties, contour=contour,
                       forme=prenom)
            pieces.append(preparer(pc, cfg, f"lisere:{prenom}", e))
        else:
            if prenom not in cache:
                cache[prenom] = contour_prenom(mp.construire(prenom, cfg))
            pc = Piece(nom=nom, cle=f"{nom} - prenom", tri=triangles_stl(stl), stl=stl, invite=nom,
                       contour=cache[prenom], forme=prenom)
            pieces.append(preparer(pc, cfg, str(stl), e))
    if lisere:
        return Famille("prenoms", "PRÉNOMS", pieces, [couleur(cfg, "prenom"), couleur(cfg, "lisere")], plan=1,
                       note="tous pareils, blanc + liseré doré (AMS)")
    return Famille("prenoms", "PRÉNOMS", pieces, [couleur(cfg, "prenom")], note="tous pareils")


def familles(cfg: mp.Config, invites: list[tuple[str, str]], dossier_pieces: Path) -> list[Famille]:
    res = []
    sortes = (("lettres", "lettre"), ("prenoms", "prenom")) if cfg.production_prenoms == "groupes" else (("lettres", "lettre"),)
    contours: dict = {}
    for famille, suffixe in sortes:
        for groupe in ORDRE_GROUPES:
            prenoms = [p for p, gr in invites if gr == groupe]
            if not prenoms:
                continue
            noms = numeroter(prenoms)
            pieces = []
            for prenom, nom in zip(prenoms, noms):
                stl = dossier_pieces / "stl" / f"{mp.nom_fichier(prenom, cfg)}_{suffixe}.stl"
                pc = Piece(nom=nom, cle=f"{nom} - {suffixe}", tri=triangles_stl(stl), stl=stl, invite=nom)
                if suffixe == "lettre" and cfg.production_rangeur_lettres == "sparrow":
                    if prenom not in contours:
                        contours[prenom] = contour_maillage(pc.tri)
                    pc.contour, pc.forme = contours[prenom], prenom
                pieces.append(preparer(pc, cfg, str(stl)))
            c = couleur(cfg, cle_couleur(suffixe, groupe))
            titre = "LETTRES" if famille == "lettres" else "PRÉNOMS"
            res.append(Famille(f"{famille}_{groupe}", f"{titre} {groupe.upper()}", pieces, [c],
                               note=NOTES_GROUPES[groupe]))
    if cfg.production_prenoms != "groupes":
        res.append(famille_prenoms(cfg, invites, dossier_pieces))
    n = len(invites)
    socle = dossier_pieces / "stl" / "socle.stl"
    tri = triangles_stl(socle)
    modele = Piece("socle", "socle", tri, stl=socle)
    e = cfg.production_espace_identiques
    socles = [preparer(Piece(f"socle {i}", f"socle {i:02d}", tri, stl=socle), cfg, str(socle), e)
              for i in range(1, n + 1)]
    res.append(Famille("socles", "SOCLES", socles, [couleur(cfg, "socle")], rab=True, gabarit=True,
                       rab_modele=preparer(modele, cfg, str(socle), e), note="tous identiques"))
    if cfg.socle_decor != "plaquette":                     # texte gravé dans le socle : pas de plaquette
        return res
    parties = plaquette_parties(cfg)
    tri = triangles_parties(parties)
    plaq = [preparer(Piece(f"plaq. {i}", f"plaquette {i:02d}", tri, parties=parties), cfg, "plaquette", e)
            for i in range(1, n + 1)]
    res.append(Famille("plaquettes", "PLAQUETTES", plaq,
                       [couleur(cfg, "plaquette_fond"), couleur(cfg, "plaquette_texte"), couleur(cfg, "plaquette_cadre")],
                       rab=True, rab_modele=preparer(Piece("plaq.", "plaquette", tri, parties=parties), cfg,
                                                     "plaquette", e), note="3 couleurs (AMS), toutes identiques"))
    return res


def gabarit_rectangles(largeur: float, profondeur: float, espace: float, marge: float) -> list[tuple[float, float, int]]:
    """
    Pièces toutes identiques et rectangulaires (socles) : le quadrillage qui en met le plus, [(x, y, rotation)].
    Des colonnes de pièces droites, puis, dans la bande qui reste à droite, des colonnes de pièces tournées d'un
    quart de tour (et la même chose par rangées). Avec 1 mm d'écart = 24 socles au lieu de 21.
    """
    utile = PLATEAU - 2 * marge

    def combien(taille: float) -> int:
        return max(0, int((utile + espace) // (taille + espace)))

    meilleur = []
    for tourne_le_reste in (False, True):
        w, d = (largeur, profondeur) if not tourne_le_reste else (profondeur, largeur)
        for colonnes in range(combien(w) + 1):
            places = [(marge + c * (w + espace), marge + r * (d + espace), 90 if tourne_le_reste else 0)
                      for c in range(colonnes) for r in range(combien(d))]
            x0 = marge + colonnes * (w + espace)
            reste = PLATEAU - marge - x0
            n2 = max(0, int((reste + espace) // (d + espace)))
            places += [(x0 + c * (d + espace), marge + r * (w + espace), 0 if tourne_le_reste else 90)
                       for c in range(n2) for r in range(combien(w))]
            if len(places) > len(meilleur):
                meilleur = places
    return sorted(meilleur, key=lambda p: (p[1], p[0]))


def ranger_gabarit(pieces: list[Piece], places: list, rab: Piece | None, rab_max: int) -> tuple[list[Plateau], int]:
    """Remplit les plateaux place par place ; complète le dernier avec du rab (sans ouvrir de plateau)."""
    plateaux, ajout = [], 0
    liste = list(pieces)
    libres = (-len(liste)) % len(places)
    for k in range(min(libres, rab_max) if rab else 0):
        liste.append(Piece(f"{rab.nom} rab {k + 1}", f"{rab.cle} rab {k + 1}", rab.tri, stl=rab.stl,
                           masques=rab.masques, surface=rab.surface))
        ajout += 1
    for i in range(0, len(liste), len(places)):
        pl = Plateau(None)
        pl.poses = [(pc, r, x, y) for pc, (x, y, r) in zip(liste[i:i + len(places)], places)]
        plateaux.append(pl)
    return plateaux, ajout


def completer_rab(plateaux: list[Plateau], f: Famille, cfg: mp.Config) -> int:
    """Ajoute des pièces de rab là où il reste de la place, sans jamais ouvrir de plateau."""
    ajout = 0
    while ajout < cfg.production_rab_max:
        m = f.rab_modele
        pc = Piece(f"{m.nom} rab {ajout + 1}", f"{m.cle} rab {ajout + 1}", m.tri, stl=m.stl, parties=m.parties,
                   masques=m.masques, surface=m.surface)
        if not any(poser(p, pc, cfg) for p in reversed(plateaux)):
            break
        ajout += 1
    return ajout


def lire_suivi(chemin: Path, cle: str) -> dict:
    if not chemin.exists():
        return {}
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        return {l[cle]: l for l in csv.DictReader(f, delimiter=";")}


def ecrire_suivi(chemin: Path, lignes: list[dict], cle: str, a_la_main: list[str]) -> None:
    """Écrit le suivi (Excel français : « ; » et BOM) en gardant ce qui a déjà été rempli à la main."""
    ancien = lire_suivi(chemin, cle)
    for l in lignes:
        for col in a_la_main:
            l[col] = ancien.get(l[cle], {}).get(col, "")
    # une ligne remplie à la main qui n'est plus produite (plateau de test, plateau archivé) est gardée telle quelle
    nouveaux = {l[cle] for l in lignes}
    for k, l in ancien.items():
        if k not in nouveaux and any(l.get(col) for col in a_la_main):
            lignes.append({c: l.get(c, "") for c in lignes[0]})
    with open(chemin, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(lignes)


def duree(minutes: float) -> str:
    h, m = divmod(int(round(minutes)), 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


def test_final(cfg: mp.Config, invites: list[tuple[str, str]], rapport: dict, dossier: Path, trancher: bool) -> list[dict]:
    """
    Deux plateaux à imprimer AVANT la production, avec les bobines définitives (le jeu dépend du filament) :
      A. un socle + une plaquette (blanc, noir, doré) : la plaquette doit entrer dans sa poche ;
      B. pour chaque groupe, la lettre et le prénom du PLUS LONG prénom (le plus dur à emboîter), dans leurs couleurs.
    """
    dossier.mkdir(parents=True, exist_ok=True)
    resultats = []
    # A : socle + plaquette
    socle, _ = mp.solide_socle(cfg)
    plaquette = cfg.socle_decor == "plaquette"
    parties = plaquette_parties(cfg) if plaquette else []
    coul_a = [couleur(cfg, "plaquette_fond"), couleur(cfg, "plaquette_texte"), couleur(cfg, "plaquette_cadre")] \
        if plaquette else []
    hexa_a = [h for _, h in coul_a]
    if couleur(cfg, "socle")[1] not in hexa_a:
        coul_a.append(couleur(cfg, "socle"))
        hexa_a.append(couleur(cfg, "socle")[1])
    pieces_a = [Piece("socle", "socle", mp.triangles_propres(socle).astype(np.float64),
                      parties=[("socle", socle, hexa_a.index(couleur(cfg, "socle")[1]) + 1)])]
    if plaquette:
        pieces_a.append(Piece("plaquette", "plaquette", triangles_parties(parties), parties=parties))
    # B : le plus long prénom de chaque groupe
    pieces_b, coul_b = [], []
    for groupe in ORDRE_GROUPES:
        prenoms = [p for p, gr in invites if gr == groupe]
        if not prenoms:
            continue
        prenom = max(prenoms, key=lambda p: float(rapport.get(p, {}).get("largeur_prenom") or 0))
        pc = mp.construire(prenom, cfg)
        morceaux = [("lettre", [("lettre", mp.solide_lettre(pc, cfg), cle_couleur("lettre", groupe))])]
        if cfg.production_prenoms == "lisere":
            morceaux.append(("prenom", [("prénom", mp.solide_prenom(pc, cfg), "prenom"),
                                        ("liseré", mp.solide_lisere(pc, cfg), "lisere")]))
        else:
            morceaux.append(("prenom", [("prenom", mp.solide_prenom(pc, cfg),
                                         "prenom" if cfg.production_prenoms == "uni" else cle_couleur("prenom", groupe))]))
        for suffixe, liste in morceaux:
            parties = []
            for nom_partie, solide, cle in liste:
                c = couleur(cfg, cle)
                if c[1] not in [h for _, h in coul_b]:
                    coul_b.append(c)
                parties.append((nom_partie, solide, [h for _, h in coul_b].index(c[1]) + 1))
            pieces_b.append(Piece(f"{prenom} ({suffixe})", f"{prenom} - {suffixe}", triangles_parties(parties),
                                  parties=parties))
    for nom, pieces, coul in (("test_A_socle_plaquette" if plaquette else "test_A_socle", pieces_a, coul_a),
                              ("test_B_lettres_prenoms", pieces_b, coul_b)):
        for pc in pieces:
            preparer(pc, cfg, f"test:{pc.cle}")
        # 4 bobines : la tour de purge est plus profonde, on lui réserve plus de place et on l'avance
        cfg_t = replace(cfg, production_zone_tour=[5.0, 140.0, 70.0, 256.0]) if len(coul) > 3 else cfg
        plateaux = ranger(pieces, cfg_t, tour=len(coul) > 1)
        assert len(plateaux) == 1
        chemin = dossier / f"{nom}.3mf"
        res = ecrire_plateau_multi(plateaux[0], chemin, [h for _, h in coul], cfg, trancher,
                                   tour_avancee=len(coul) > 3)
        couleurs_pieces = []
        for pc, *_ in plateaux[0].poses:
            couleurs_pieces.append(coul[pc.parties[0][2] - 1][1])
        minutes = res.get("minutes", 0)
        grammes = res.get("grammes", {})
        dessiner_plan(plateaux[0], chemin.with_name(nom + "_plan.png"), f"TEST FINAL — {nom[7:].replace('_', ' + ')}",
                      f"bobines : {', '.join(n for n, _ in coul)}   ·   {duree(minutes)}"
                      if trancher else "non tranché", couleurs_pieces, cfg, len(coul) > 1)
        resultats.append(dict(fichier=chemin.name, couleurs=", ".join(n for n, _ in coul), minutes=minutes,
                              grammes=grammes, pieces=[pc.nom for pc, *_ in plateaux[0].poses]))
    return resultats


def produire(cfg: mp.Config, trancher: bool = True, seulement: list[str] | None = None) -> None:
    racine = mp.DOSSIER / cfg.production_dossier
    racine.mkdir(exist_ok=True)
    invites = lire_liste(mp.DOSSIER / cfg.production_liste)
    print(f"{len(invites)} invités : {sum(g == 'hommes' for _, g in invites)} hommes et garçons, "
          f"{sum(g == 'femmes' for _, g in invites)} femmes et filles, {sum(g == 'tous' for _, g in invites)} sans catégorie")

    # 1. les pièces
    dossier_pieces = racine / "_pieces"
    distincts = {}
    for p, _ in invites:
        distincts[p] = distincts.get(p, 0) + 1
    rapport = mp.generer(list(distincts.items()), cfg, dossier_pieces, apercus=False, calibration=False,
                         silencieux=True)
    erreurs = [r["prenom"] for r in rapport if "ERREUR" in (r.get("alertes") or "")]
    if erreurs:
        raise SystemExit(f"Pièces en erreur, rien n'est rangé : {', '.join(erreurs)}")
    par_prenom = {r["prenom"]: r for r in rapport}
    print(f"pièces générées : {len(distincts)} prénoms différents, 0 erreur")

    # 2. le test final
    if not seulement or "test" in seulement:
        dossier_test = racine / "0_TEST_FINAL"
        shutil.rmtree(dossier_test, ignore_errors=True)
        tests = test_final(cfg, invites, par_prenom, dossier_test, trancher)
        for t in tests:
            print(f"0_TEST_FINAL/{t['fichier']} : {duree(t['minutes'])}, {t['grammes']} g  {t['pieces']}")
    else:
        tests = []

    # 3. les familles, rangées puis écrites, groupées par couleur (on change de bobine le moins souvent possible)
    fams = familles(cfg, invites, dossier_pieces)
    ordre = {"socles": 0, "plaquettes": 1}
    fams.sort(key=lambda f: (ordre.get(f.cle, 2), mp.sans_accents(f.couleurs[0][0]), f.cle))
    resume, suivi, place_invite = [], [], {}
    for k, f in enumerate(fams, 1):
        dossier = racine / f"{k}_{f.titre.replace(' ', '_').replace('É', 'E')}_{mp.sans_accents(f.couleurs[0][0]).replace(' ', '-')}" \
            if len(f.couleurs) == 1 else racine / (f"{k}_{f.titre.replace(' ', '_').replace('É', 'E')}_"
                                                   + ("-et-".join(mp.sans_accents(n).replace(' ', '-') for n, _ in f.couleurs)
                                                      if len(f.couleurs) == 2 else f"{len(f.couleurs)}-couleurs"))
        if seulement and f.cle not in seulement:
            continue
        for ancien in racine.glob(f"[1-9]_{f.titre.replace(' ', '_').replace('É', 'E')}_*"):
            shutil.rmtree(ancien, ignore_errors=True)
        multi = len(f.couleurs) > 1
        dossier.mkdir(parents=True, exist_ok=True)
        mini = minimum_theorique(f.pieces, cfg, multi)
        if f.gabarit:
            tri = f.pieces[0].tri
            places = gabarit_rectangles(tri[..., 0].max() - tri[..., 0].min(), tri[..., 1].max() - tri[..., 1].min(),
                                        cfg.production_espace_identiques, cfg.production_marge)
            plateaux, rab = ranger_gabarit(f.pieces, places, f.rab_modele, cfg.production_rab_max)
        elif f.cle == "prenoms" and cfg.production_rangeur_prenoms == "sparrow":
            plateaux = ranger_sparrow(f.pieces, cfg, tour=multi)
            rab = 0
        elif f.cle.startswith("lettres") and cfg.production_rangeur_lettres == "sparrow":
            plateaux = ranger_sparrow(f.pieces, cfg, tour=multi, espace=cfg.production_espace_lettres)
            rab = 0
        else:
            plateaux = ranger(f.pieces, cfg, tour=multi)
            rab = completer_rab(plateaux, f, cfg) if f.rab else 0
        print(f"\n{dossier.name} : {len(f.pieces)} pièces -> {len(plateaux)} plateaux (minimum théorique {mini})"
              + (f", + {rab} de rab" if rab else ""))
        lignes_famille = []
        for i, p in enumerate(plateaux, 1):
            nom = f"{f.cle}_plateau_{i:02d}"
            chemin = dossier / f"{nom}.3mf"
            hexas = [h for _, h in f.couleurs]
            if multi:
                res = ecrire_plateau_multi(p, chemin, hexas, cfg, trancher, remplissage=f.cle != "plaquettes",
                                           tour_xy=p.tour[:2] if p.tour else None)
                g = res.get("grammes", {})
                grammes = {f.couleurs[int(n) - 1][0] if str(n).isdigit() and 0 < int(n) <= len(f.couleurs)
                           else str(n): v for n, v in g.items()}
            else:
                res = ecrire_plateau_mono(p, chemin, hexas[0], cfg, trancher)
                grammes = {f.couleurs[0][0]: res.get("grammes", 0)}
            minutes = res.get("minutes", 0)
            g_total = round(sum(grammes.values()), 1)
            noms = [pc.nom for pc, *_ in p.poses]
            dessiner_plan(p, dossier / f"{nom}_plan.png", f"{f.titre} — plateau {i} / {len(plateaux)}",
                          f"bobine : {' + '.join(n for n, _ in f.couleurs)}   ·   {len(noms)} pièces"
                          + (f"   ·   {duree(minutes)}, {g_total} g" if trancher else ""),
                          [hexas[f.plan]] * len(p.poses), cfg, multi)
            for pc, *_ in p.poses:
                if pc.invite:
                    place_invite.setdefault(pc.invite, {})[f.cle.split("_")[0]] = nom
            print(f"   {nom} : {len(noms)} pièces" + (f", {duree(minutes)}, {g_total} g" if trancher else ""))
            ligne = dict(plateau=nom, dossier=dossier.name, couleur=" + ".join(n for n, _ in f.couleurs),
                         pieces=len(noms), duree=duree(minutes) if trancher else "", grammes=g_total if trancher else "",
                         contenu=", ".join(sorted(noms, key=mp.sans_accents)), etat="", imprime_le="", remarques="")
            suivi.append(ligne)
            lignes_famille.append(dict(ligne, minutes=minutes, grammes_par_couleur=grammes))
        resume.append(dict(famille=f, dossier=dossier.name, plateaux=lignes_famille, minimum=mini, rab=rab))

    # 4. suivi et page récapitulative
    if suivi and not seulement:
        ecrire_suivi(racine / "SUIVI_PLATEAUX.csv", suivi, "plateau", ["etat", "imprime_le", "remarques"])
        lignes_inv = []
        noms_par_groupe = {g: numeroter([p for p, gr in invites if gr == g]) for g in ORDRE_GROUPES}
        for groupe, noms in noms_par_groupe.items():
            for nom in noms:
                pl = place_invite.get(nom, {})
                lignes_inv.append(dict(invite=nom, groupe=groupe, plateau_lettre=pl.get("lettres", ""),
                                       plateau_prenom=pl.get("prenoms", ""), lettre_ok="", prenom_ok="", assemble=""))
        lignes_inv.sort(key=lambda l: mp.sans_accents(l["invite"]))
        ecrire_suivi(racine / "SUIVI_INVITES.csv", lignes_inv, "invite", ["lettre_ok", "prenom_ok", "assemble"])
        ecrire_lisez_moi(racine / "LISEZ-MOI.html", resume, tests, len(invites), trancher)
    elif suivi:
        mettre_a_jour_suivi(racine, suivi, place_invite, [r["famille"].cle for r in resume])
    print(f"\nTout est dans {racine}")


def mettre_a_jour_suivi(racine: Path, suivi: list[dict], place_invite: dict, refaites: list[str]) -> None:
    """
    Production partielle (--seulement) : les lignes des familles refaites sont remplacées, les autres gardées telles
    quelles, et chaque invité concerné reçoit son nouveau plateau (sans ça, le suivi des invités indiquait
    encore l'ancien plateau de leur lettre). LISEZ-MOI.html n'est refait que par une production complète.
    """
    prefixes = tuple(f"{c}_plateau_" for c in refaites)
    ancien = lire_suivi(racine / "SUIVI_PLATEAUX.csv", "plateau")
    lignes, places = [], False
    for k, l in ancien.items():
        if k.startswith(prefixes):
            if not places:
                lignes += suivi
                places = True
        else:
            lignes.append(l)
    if not places:
        lignes += suivi
    ecrire_suivi(racine / "SUIVI_PLATEAUX.csv", [dict(l) for l in lignes], "plateau", ["etat", "imprime_le", "remarques"])
    chemin = racine / "SUIVI_INVITES.csv"
    invites = list(lire_suivi(chemin, "invite").values())
    if not invites:
        return
    for l in invites:
        for col, sorte in (("plateau_lettre", "lettres"), ("plateau_prenom", "prenoms")):
            if l.get(col, "").startswith(prefixes):
                l[col] = place_invite.get(l["invite"], {}).get(sorte, "")
    ecrire_suivi(chemin, invites, "invite", ["lettre_ok", "prenom_ok", "assemble"])


def ecrire_lisez_moi(chemin: Path, resume: list[dict], tests: list[dict], nb: int, trancher: bool) -> None:
    """La page à ouvrir en premier : ordre d'impression, bobines, temps, grammes, et tous les plans."""
    e = html.escape
    total_min = sum(pl["minutes"] for r in resume for pl in r["plateaux"])
    par_couleur: dict[str, float] = {}
    for r in resume:
        for pl in r["plateaux"]:
            for c, g in pl["grammes_par_couleur"].items():
                par_couleur[c] = par_couleur.get(c, 0) + g
    nb_plateaux = sum(len(r["plateaux"]) for r in resume)
    h = [f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Impression finale — Lettrine</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px auto;max-width:1300px;color:#222}}
h1{{margin-bottom:4px}} h2{{margin-top:36px;border-bottom:2px solid #ddd;padding-bottom:4px}}
table{{border-collapse:collapse;margin:8px 0}} td,th{{border:1px solid #ccc;padding:4px 10px;text-align:left}}
th{{background:#f3f3f3}} img{{max-width:100%;border:1px solid #ddd;margin:6px 0}} .note{{color:#555}}
.pastille{{display:inline-block;width:14px;height:14px;border-radius:50%;border:1px solid #888;vertical-align:middle}}</style>
</head><body><h1>Lettrine — impression finale</h1>
<p class="note">{nb} invités · {nb_plateaux} plateaux de production""" +
         (f" · environ <b>{duree(total_min)}</b> d'impression" if trancher else "") + """</p>
<h2>Avant tout : le test final (dossier 0_TEST_FINAL)</h2>
<p>Dès que les bobines définitives sont là, imprimer les deux plateaux de test et vérifier : la plaquette entre dans la
poche du socle, chaque prénom entre dans sa lettre sans forcer, le tenon tient dans le socle. Si quelque chose force ou
flotte, ne pas lancer la production : corriger le jeu (Lettrine : réglages « Ajustement des pièces » ; ou
<code>jeu_poche</code> / <code>jeu_mortaise</code> dans le fichier de réglages) et relancer la génération.</p><table>
<tr><th>Fichier</th><th>Bobines (AMS)</th><th>Durée</th><th>Pièces</th></tr>"""]
    for t in tests:
        h.append(f"<tr><td>{e(t['fichier'])}</td><td>{e(t['couleurs'])}</td><td>{duree(t['minutes'])}</td>"
                 f"<td>{e(', '.join(t['pieces']))}</td></tr>")
    h.append("</table>")
    for t in tests:
        h.append(f'<img src="0_TEST_FINAL/{e(Path(t["fichier"]).stem)}_plan.png">')
    h.append("<h2>Ordre conseillé (une bobine à la fois)</h2><table><tr><th>Dossier</th><th>Bobine</th>"
             "<th>Plateaux</th><th>Minimum théorique</th><th>Durée</th><th>Grammes</th><th>Contenu</th></tr>")
    for r in resume:
        f = r["famille"]
        minutes = sum(pl["minutes"] for pl in r["plateaux"])
        grammes = sum(pl["grammes"] or 0 for pl in r["plateaux"])
        pastilles = " ".join(f'<span class="pastille" style="background:{hx}"></span> {e(n)}' for n, hx in f.couleurs)
        h.append(f"<tr><td><b>{e(r['dossier'])}</b></td><td>{pastilles}</td><td>{len(r['plateaux'])}</td>"
                 f"<td>{r['minimum']}</td><td>{duree(minutes) if trancher else ''}</td>"
                 f"<td>{round(grammes) if trancher else ''}</td><td>{len(f.pieces)} pièces ({e(f.note)})"
                 + (f" + {r['rab']} de rab" if r["rab"] else "") + "</td></tr>")
    h.append("</table>")
    if trancher:
        h.append("<p><b>Filament par couleur</b> (grammes donnés par Bambu Studio, hors purge de l'AMS) : "
                 + " · ".join(f"{e(c)} {round(g)} g" for c, g in sorted(par_couleur.items(), key=lambda x: -x[1]))
                 + "</p>")
    h.append("""<p class="note">Chaque plateau : un fichier <code>.3mf</code> déjà tranché (double-clic : il s'ouvre dans
Bambu Studio ; à re-trancher si vous changez d'imprimante, de buse ou de profil), son <b>plan</b> (prénom écrit sur chaque
pièce) et la vue de Bambu Studio. Suivi : <code>SUIVI_PLATEAUX.csv</code> (une ligne par plateau, à cocher dans Excel) et
<code>SUIVI_INVITES.csv</code> (où sont la lettre et le prénom de chacun). Les colonnes que vous remplissez sont gardées
si la génération est relancée dans ce dossier.</p>""")
    for r in resume:
        h.append(f"<h2>{e(r['dossier'])}</h2>")
        for pl in r["plateaux"]:
            h.append(f'<img src="{e(r["dossier"])}/{e(pl["plateau"])}_plan.png">')
    h.append("</body></html>")
    chemin.write_text("\n".join(h), encoding="utf-8")


def main(argv=None) -> int:
    mp.console_utf8()
    ap = argparse.ArgumentParser(description="Plateaux de production des marque-places (rien n'est envoyé à l'imprimante).")
    ap.add_argument("--sans-trancher", action="store_true", help="ne pas trancher (plus rapide, pour voir le rangement)")
    ap.add_argument("--seulement", nargs="+", help="test, socles, plaquettes, lettres_hommes, prenoms_femmes...")
    ap.add_argument("--liste", help="liste des invités, CSV ou JSON (défaut : production_liste de config.toml)")
    ap.add_argument("--config", default=None, help="fichier de réglages (défaut : config.toml ; l'interface "
                    "lettrine_app.py passe le sien, avec production_dossier et production_liste)")
    args = ap.parse_args(argv)
    cfg = mp.charger_config(Path(args.config) if args.config else mp.DOSSIER / "config.toml")
    if args.liste:
        cfg.production_liste = str(Path(args.liste).resolve())
    produire(cfg, trancher=not args.sans_trancher, seulement=args.seulement)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
