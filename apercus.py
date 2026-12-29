#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Aperçus des marque-places (facultatif : le générateur fonctionne sans ce fichier).

  python apercus.py polices                 -> planche comparative des polices
  python apercus.py rendu "Gaspard"        -> images 3D : marque-place assemblé + pièces à plat
  python apercus.py rendu "Gaspard" "Joséphine" --sortie sortie/apercus

Les aperçus 2D (vue de face) sont produits automatiquement par marque_places.py.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MPath
from dataclasses import replace

from shapely import affinity

import marque_places as mp

SAUGE, SAUGE_FONCE, SAUGE_CLAIR = "#9CAF88", "#869A73", "#B4C4A2"
ROSE, ROSE_FONCE = "#F3CBD0", "#D9A3AB"
BLANC, BLANC_OMBRE, BLANC_FONCE = "#F6F3EE", "#E4DFD6", "#CFC8BC"   # socle blanc cassé
# Couleurs d'impression : lettre + plinthe rose, prénom sauge, socle blanc
FOND = "#FAF8F4"


# -----------------------------------------------------------------------------
# Dessin 2D
# -----------------------------------------------------------------------------
def _patch(geom, **kw) -> PathPatch | None:
    """Forme shapely (avec trous) -> patch matplotlib."""
    sommets, codes = [], []
    for p in mp.composantes(geom):
        for anneau in [p.exterior, *p.interiors]:
            pts = np.asarray(anneau.coords)
            sommets.extend(pts)
            codes.extend([MPath.MOVETO] + [MPath.LINETO] * (len(pts) - 2) + [MPath.CLOSEPOLY])
    if not sommets:
        return None
    return PathPatch(MPath(np.asarray(sommets), codes), **kw)


def _ajouter(ax, geom, **kw):
    patch = _patch(geom, **kw)
    if patch is not None:
        ax.add_patch(patch)


def dessiner_face(ax, p: mp.Piece, cfg: mp.Config, titre: bool = True, cadre=None) -> None:
    """Vue de face d'un marque-place assemblé (ce que voit l'invité).
    cadre = (demi-largeur, hauteur) impose le même cadrage à plusieurs dessins : même échelle pour tous."""
    W, hb, hf = cfg.socle_largeur, cfg.socle_hauteur_arriere, cfg.socle_hauteur_avant
    # socle : face avant + pente (vue en raccourci) + gravure
    ax.add_patch(plt.Rectangle((-W / 2, -hb), W, hf, fc=BLANC_OMBRE, ec="none"))
    ax.add_patch(plt.Rectangle((-W / 2, -hb + hf), W, hb - hf, fc=BLANC, ec="none"))
    grav = mp.forme_gravure(cfg)
    if not grav.is_empty:
        grav = affinity.scale(grav, 1, math.sin(math.radians(cfg.angle_chanfrein)), origin=(0, 0))
        _ajouter(ax, affinity.translate(grav, 0, -hb + hf + (hb - hf) / 2), fc=BLANC_FONCE, ec="none")
    # tenon (caché dans le socle) en pointillés
    w = cfg.tenon_largeur / 2
    ax.plot([-w, -w, w, w], [0, -cfg.tenon_longueur, -cfg.tenon_longueur, 0], ls=":", lw=0.8, color="#5d6e50")
    # lettre (au-dessus du socle) puis prénom
    visible = p.lettre.intersection(mp.box(-1e4, 0, 1e4, 1e4))
    _ajouter(ax, visible, fc=ROSE, ec=ROSE_FONCE, lw=0.6)
    _ajouter(ax, affinity.translate(p.nom, 0.5, -0.5), fc="#00000022", ec="none")       # ombre portée
    _ajouter(ax, p.nom, fc=SAUGE, ec=SAUGE_FONCE, lw=0.6)
    xs = [-W / 2, W / 2, p.nom.bounds[0], p.nom.bounds[2], p.lettre.bounds[0], p.lettre.bounds[2]]
    if cadre:
        ax.set_xlim(-cadre[0], cadre[0])
        ax.set_ylim(-hb - 3, cadre[1])
    else:
        ax.set_xlim(min(xs) - 4, max(xs) + 4)
        ax.set_ylim(-hb - 3, max(p.lettre.bounds[3], p.nom.bounds[3]) + 4)
    ax.set_aspect("equal")
    ax.axis("off")
    if titre:
        marque = " ⚠" if p.alertes else ""
        ax.set_title(f"{p.prenom}{marque}", fontsize=9, color="#333")


def planche_invites(pieces: list, cfg: mp.Config, dossier: Path, par_planche: int = 30) -> None:
    """Une image par invité + des planches récapitulatives."""
    dossier.mkdir(parents=True, exist_ok=True)
    for p in pieces:
        fig, ax = plt.subplots(figsize=(6, 4.2), dpi=130)
        fig.patch.set_facecolor(FOND)
        dessiner_face(ax, p, cfg)
        fig.savefig(dossier / f"{p.fichier}.png", bbox_inches="tight", facecolor=FOND)
        plt.close(fig)
    # Planches : tout le monde à la MÊME échelle, pour comparer les tailles d'un coup d'œil
    # (une lettre réduite, comme un J-C, doit se voir plus petite que ses voisines).
    demi = max(max(abs(v) for v in (*p.nom.bounds[::2], *p.lettre.bounds[::2], cfg.socle_largeur / 2))
               for p in pieces) + 4
    haut = max(max(p.lettre.bounds[3], p.nom.bounds[3]) for p in pieces) + 4
    cols = 5
    for n, debut in enumerate(range(0, len(pieces), par_planche), 1):
        lot = pieces[debut:debut + par_planche]
        lignes = math.ceil(len(lot) / cols)
        fig, axes = plt.subplots(lignes, cols, figsize=(cols * 3.6, lignes * 2.7), dpi=110, squeeze=False)
        fig.patch.set_facecolor(FOND)
        for ax in axes.flat:
            ax.axis("off")
        for ax, p in zip(axes.flat, lot):
            dessiner_face(ax, p, cfg, cadre=(demi, haut))
        fig.tight_layout()
        fig.savefig(dossier / f"planche_{n:02d}.png", facecolor=FOND)
        plt.close(fig)


# -----------------------------------------------------------------------------
# Planche de variantes : pour faire trancher une décision à l'œil
# -----------------------------------------------------------------------------
def planche_variantes(variantes: list, prenoms: list, chemin: Path, titre: str = "") -> list:
    """
    Une ligne par option, un prénom par colonne, TOUT à la même échelle (sinon une lettre
    réduite paraît aussi grande que les autres et l'image ne sert à rien).
    variantes = [(titre de la ligne, fonction prénom -> Config)] ; chaque prénom peut ainsi
    avoir sa propre configuration (ex. un socle plus large réservé aux prénoms composés).
    Retourne les mesures de chaque case (hauteur de lettre, largeur du socle, problèmes).
    """
    cases, mesures = [], []
    for nom_var, cfg_pour in variantes:
        ligne = []
        for prenom in prenoms:
            cfg = cfg_pour(prenom)
            p = mp.construire(prenom, cfg)
            socle, _ = mp.solide_socle(cfg)
            pb = mp.controler(p, cfg, socle)
            h = cfg.hauteur_lettre * p.infos["reduction_lettre"]
            mesures.append(dict(option=nom_var, prenom=prenom, socle=cfg.socle_largeur, hauteur_lettre=round(h, 1),
                                taille_prenom=p.infos["reduction"], problemes=pb))
            ligne.append((p, cfg, h))
        cases.append((nom_var, ligne))
    demi = max(max(abs(v) for v in (*p.nom.bounds[::2], *p.lettre.bounds[::2], c.socle_largeur / 2))
               for _, l in cases for p, c, _ in l) + 3
    haut = max(max(p.lettre.bounds[3], p.nom.bounds[3]) for _, l in cases for p, _, _ in l) + 3
    fig, axes = plt.subplots(len(cases), len(prenoms), figsize=(3.3 * len(prenoms) + 1.6, 2.55 * len(cases)),
                             dpi=120, squeeze=False)
    fig.patch.set_facecolor(FOND)
    for i, (nom_var, ligne) in enumerate(cases):
        for j, (p, cfg, h) in enumerate(ligne):
            ax = axes[i][j]
            dessiner_face(ax, p, cfg, titre=False, cadre=(demi, haut))
            ax.text(0, -cfg.socle_hauteur_arriere - 6, f"lettre {h:.0f} mm · socle {cfg.socle_largeur:.0f} mm",
                    ha="center", va="top", fontsize=8, color="#555")
            if i == 0:
                ax.set_title(p.prenom, fontsize=11, color="#333")
        axes[i][0].text(-0.06, 0.5, nom_var, transform=axes[i][0].transAxes, ha="right", va="center",
                        fontsize=11, fontweight="bold", color="#333", linespacing=1.4)
    if titre:
        fig.suptitle(titre, fontsize=12, color="#333")
    fig.tight_layout(rect=(0.09, 0, 1, 0.97 if titre else 1))
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(chemin, facecolor=FOND)
    plt.close(fig)
    return mesures


# -----------------------------------------------------------------------------
# Planche comparative des polices
# -----------------------------------------------------------------------------
POLICES_PRENOM = [("Pacifico-Regular.ttf", 0), ("LeckerliOne-Regular.ttf", 0), ("Lobster-Regular.ttf", 0),
                  ("KaushanScript-Regular.ttf", 0), ("DancingScript[wght].ttf", 700),
                  ("Yellowtail-Regular.ttf", 0), ("Cookie-Regular.ttf", 0), ("Satisfy-Regular.ttf", 0),
                  ("GreatVibes-Regular.ttf", 0)]
POLICES_LETTRE = [("Poppins-Bold.ttf", 0), ("Montserrat[wght].ttf", 800), ("PlayfairDisplay[wght].ttf", 900),
                  ("DMSerifDisplay-Regular.ttf", 0), ("AbrilFatface-Regular.ttf", 0), ("Lora[wght].ttf", 700)]


def planche_polices(chemin: Path, cfg: mp.Config, prenoms=("Gaspard", "Joséphine", "Jacques-Antoine")) -> list:
    """Compare les polices sur des prénoms pièges, après raccord des îlots et mise à la taille."""
    dispo_p = [(n, g) for n, g in POLICES_PRENOM if (mp.DOSSIER / "fonts" / n).exists()]
    dispo_l = [(n, g) for n, g in POLICES_LETTRE if (mp.DOSSIER / "fonts" / n).exists()]
    em = cfg.hauteur_lettre * cfg.prenom_taille_ratio
    lignes = len(dispo_p) + len(dispo_l)
    fig, axes = plt.subplots(lignes, len(prenoms), figsize=(5.2 * len(prenoms), 1.75 * lignes), dpi=110,
                             squeeze=False)
    fig.patch.set_facecolor(FOND)
    mesures = []
    for i, (nom, graisse) in enumerate(dispo_p):
        essai = replace(cfg, police_prenom=nom, graisse_prenom=graisse)
        for j, prenom in enumerate(prenoms):
            ax = axes[i][j]
            ax.axis("off")
            try:
                g, infos = mp.forme_prenom(prenom, essai)
            except ValueError as e:
                ax.text(0.5, 0.5, str(e), ha="center", va="center", fontsize=7, transform=ax.transAxes)
                continue
            fins = mp.part_traits_fins(g, 0.9)
            mesures.append(dict(police=nom, prenom=prenom, traits_fins=fins, **infos))
            _ajouter(ax, g, fc=SAUGE, ec=SAUGE_FONCE, lw=0.5)
            ax.set_xlim(g.bounds[0] - 3, g.bounds[0] + cfg.prenom_largeur_max + 3)
            ax.set_ylim(g.bounds[1] - 3, g.bounds[3] + 3)
            ax.set_aspect("equal")
            ok = infos["col_min"] >= cfg.prenom_col_min - 0.05 and fins < 0.08
            ax.set_title(f"{nom.split('-')[0].split('[')[0]}{' ' + str(graisse) if graisse else ''} — "
                         f"îlots {infos['nb_ilots']} · liaison la plus fine {infos['col_min']:.1f} mm · "
                         f"épaissi +{infos['epaississement']:.2f} · taille {infos['reduction'] * 100:.0f} %"
                         f"{'' if ok else ' · TROP FIN'}", fontsize=7.5, color="#333" if ok else "#b00")
    for i, (nom, graisse) in enumerate(dispo_l, start=len(dispo_p)):
        pol = mp.police(nom, graisse)
        ech = cfg.hauteur_lettre / pol.h_capitale
        for j, txt in enumerate(("G J N", "C P A", "J-C")):
            ax = axes[i][j]
            ax.axis("off")
            g = mp.forme_texte(pol, txt, ech, cfg.pas_courbe)
            fins = mp.part_traits_fins(g, 3.0)
            _ajouter(ax, g, fc=ROSE, ec=ROSE_FONCE, lw=0.5)
            ax.set_xlim(g.bounds[0] - 5, g.bounds[2] + 5)
            ax.set_ylim(g.bounds[1] - 5, g.bounds[3] + 5)
            ax.set_aspect("equal")
            ax.set_title(f"{pol.nom}{' ' + str(graisse) if graisse else ''} — traits < 3 mm : {fins * 100:.0f} %",
                         fontsize=7.5, color="#333" if fins < 0.05 else "#b00")
    fig.tight_layout()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(chemin, facecolor=FOND)
    plt.close(fig)
    return mesures


# -----------------------------------------------------------------------------
# Rendu 3D (petit moteur à tampon de profondeur, numpy uniquement)
# -----------------------------------------------------------------------------
def _hex(c: str) -> np.ndarray:
    c = c.lstrip("#")
    return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64)


def rendre(objets: list, chemin: Path, largeur: int = 1300, hauteur: int = 950,
           azimut: float = -28, elevation: float = 16, suréch: int = 2) -> None:
    """objets = [(Manifold, couleur hex[, fonction creux])]. Projection orthographique, éclairage simple."""
    az, el = math.radians(azimut), math.radians(elevation)
    d = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    f = -d
    r = np.cross(f, (0, 0, 1.0))
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    lumiere = np.array([-0.45, -0.55, 0.70])
    lumiere /= np.linalg.norm(lumiere)

    scenes = []
    for objet in objets:
        m, couleur = objet[0], objet[1]
        creux = objet[2] if len(objet) > 2 else None
        mesh = m.to_mesh()
        v = np.asarray(mesh.vert_properties)[:, :3].astype(np.float64)
        t = np.asarray(mesh.tri_verts)
        n = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
        norme = np.linalg.norm(n, axis=1)
        garde = norme > 1e-12
        t, n = t[garde], n[garde] / norme[garde, None]
        face = n @ f < 0                                    # on ne garde que les faces tournées vers la caméra
        t, n = t[face], n[face]
        teinte = 0.42 + 0.58 * np.clip(n @ lumiere, 0, 1)
        if creux is not None:                               # fonds de gravure / de poche : un peu plus sombres
            centres = (v[t[:, 0]] + v[t[:, 1]] + v[t[:, 2]]) / 3
            teinte = np.where(creux(centres, n), teinte * 0.62, teinte)
        scenes.append((np.stack([v @ r, v @ u, v @ f], axis=1), t, _hex(couleur)[None, :] * teinte[:, None]))

    tous = np.concatenate([s[0] for s in scenes])
    W, H = largeur * suréch, hauteur * suréch
    marge = 0.07
    ech = min(W * (1 - 2 * marge) / np.ptp(tous[:, 0]), H * (1 - 2 * marge) / np.ptp(tous[:, 1]))
    cx, cy = (tous[:, 0].min() + tous[:, 0].max()) / 2, (tous[:, 1].min() + tous[:, 1].max()) / 2
    image = np.tile(_hex(FOND), (H, W, 1))
    zbuf = np.full((H, W), np.inf)
    for pts, tris, couleurs in scenes:
        px = (pts[:, 0] - cx) * ech + W / 2
        py = H / 2 - (pts[:, 1] - cy) * ech
        pz = pts[:, 2]
        for (ia, ib, ic), coul in zip(tris, couleurs):
            ax_, ay, bx, by, cx_, cy_ = px[ia], py[ia], px[ib], py[ib], px[ic], py[ic]
            x0, x1 = int(max(0, math.floor(min(ax_, bx, cx_)))), int(min(W - 1, math.ceil(max(ax_, bx, cx_))))
            y0, y1 = int(max(0, math.floor(min(ay, by, cy_)))), int(min(H - 1, math.ceil(max(ay, by, cy_))))
            if x1 < x0 or y1 < y0:
                continue
            aire = (bx - ax_) * (cy_ - ay) - (by - ay) * (cx_ - ax_)
            if abs(aire) < 1e-9:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            w0 = ((bx - gx) * (cy_ - gy) - (by - gy) * (cx_ - gx)) / aire
            w1 = ((cx_ - gx) * (ay - gy) - (cy_ - gy) * (ax_ - gx)) / aire
            w2 = 1 - w0 - w1
            z = w0 * pz[ia] + w1 * pz[ib] + w2 * pz[ic]
            zone = zbuf[y0:y1 + 1, x0:x1 + 1]
            ok = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6) & (z < zone)
            if ok.any():
                zone[ok] = z[ok]
                image[y0:y1 + 1, x0:x1 + 1][ok] = coul
    image = image.reshape(hauteur, suréch, largeur, suréch, 3).mean(axis=(1, 3))
    chemin.parent.mkdir(parents=True, exist_ok=True)
    plt.imsave(chemin, np.clip(image / 255, 0, 1))


def _creux_socle(cfg: mp.Config, decalage=(0.0, 0.0, 0.0)):
    """Repère les fonds de gravure du socle : faces parallèles à la pente, mais en dessous d'elle."""
    a = math.radians(cfg.angle_chanfrein)
    normale = np.array([0.0, -math.sin(a), math.cos(a)])
    p0 = np.array([0.0, 0.0, cfg.socle_hauteur_avant]) + np.asarray(decalage)

    def test(centres, n):
        return ((centres - p0) @ normale < -0.2) & (n @ normale > 0.9)
    return test


def _creux_dessus(z_max: float):
    """Repère les fonds de poche d'une pièce à plat : faces horizontales sous le dessus."""
    def test(centres, n):
        return (centres[:, 2] < z_max - 0.2) & (centres[:, 2] > 0.2) & (n[:, 2] > 0.9)
    return test


def rendu_assemble(prenom: str, cfg: mp.Config, chemin: Path, **kw) -> None:
    """Rend un marque-place complet : socle + lettre + prénom."""
    p = mp.construire(prenom, cfg)
    socle, _ = mp.solide_socle(cfg)
    lettre, nom = mp.assembler(p, cfg)
    rendre([(socle, BLANC, _creux_socle(cfg)), (lettre, ROSE), (nom, SAUGE)], chemin, **kw)


def rendu_pieces(prenom: str, cfg: mp.Config, chemin: Path) -> None:
    """Rend les pièces telles qu'elles sortent du plateau : lettre (poche visible), prénom, socle."""
    p = mp.construire(prenom, cfg)
    lettre, nom = mp.solide_lettre(p, cfg), mp.solide_prenom(p, cfg)
    socle, _ = mp.solide_socle(cfg)
    bl, bn = lettre.bounding_box(), nom.bounding_box()
    nom = nom.translate((bl[3] - bn[0] + 12, bl[1] - bn[1] + 20, 0))
    decalage = (bl[0] - cfg.socle_largeur / 2 - 14, bl[1] + 10, 0)
    socle = socle.translate(decalage)
    rendre([(lettre, ROSE, _creux_dessus(cfg.epaisseur_lettre)), (nom, SAUGE),
            (socle, BLANC, _creux_socle(cfg, decalage))],
           chemin, azimut=-18, elevation=52)


def planche_gravure(variantes: list, chemin: Path, prenom: str = "Joséphine") -> list[dict]:
    """
    Pour choisir la gravure du socle : une ligne par variante (titre, Config).
    À gauche, le marque-place complet vu par un invité assis ; à droite, un gros plan de la pente vue
    de face (perpendiculaire à la pente), fonds de gravure assombris. Retourne les mesures de chaque variante.
    """
    import tempfile
    mesures = []
    with tempfile.TemporaryDirectory() as tmp:
        fichiers = []
        for i, (titre, cfg) in enumerate(variantes):
            socle, alertes = mp.solide_socle(cfg)
            m = mp.mesures_gravure(cfg)
            m["alertes"] = alertes
            mesures.append(m)
            p = mp.construire(prenom, cfg)
            lettre, nom = mp.assembler(p, cfg)
            vue = Path(tmp) / f"vue_{i}.png"
            rendre([(socle, BLANC, _creux_socle(cfg)), (lettre, ROSE), (nom, SAUGE)], vue,
                   largeur=800, hauteur=900, azimut=0, elevation=30)
            # gros plan : une tranche de 3 mm sous la pente seulement (sans la face avant ni le dessus)
            W = cfg.socle_largeur
            tranche = (mp.Manifold.cube((W + 2, m["pente"] + 2, 3.0)).translate((-W / 2 - 1, -1, -2.5))
                       .rotate((cfg.angle_chanfrein, 0, 0)).translate((0, 0, cfg.socle_hauteur_avant)))
            pente = socle ^ tranche
            zoom = Path(tmp) / f"zoom_{i}.png"
            rendre([(pente, BLANC, _creux_socle(cfg))], zoom, largeur=1400, hauteur=560,
                   azimut=0, elevation=90 - cfg.angle_chanfrein)
            fichiers.append((titre, vue, zoom, m))
        fig, axes = plt.subplots(len(fichiers), 2, figsize=(16, 5.2 * len(fichiers)),
                                 gridspec_kw=dict(width_ratios=[1, 2.1]))
        fig.patch.set_facecolor(FOND)
        for ligne, (titre, vue, zoom, m) in zip(np.atleast_2d(axes), fichiers):
            for ax, img in zip(ligne, (vue, zoom)):
                ax.imshow(plt.imread(img))
                ax.axis("off")
            ligne[0].set_title(titre, loc="left", fontsize=17, fontweight="bold")
            ligne[1].set_title(f"Gros plan de la pente ({m['pente']} × {cfg.socle_largeur:.0f} mm). "
                               f"Texte {m['largeur']} × {m['hauteur']} mm ; blanc : {m['marge_cotes']} mm "
                               f"sur les côtés, {m['marge_pente']} mm en haut et en bas.\n"
                               f"Trait gravé le plus fin : {m['trait_min']} mm (buse 0,4)"
                               + ("" if not m["alertes"] else "  —  ALERTE : " + " ; ".join(m["alertes"])),
                               loc="left", fontsize=12)
        fig.tight_layout()
        chemin.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(chemin, dpi=90, facecolor=FOND)
        plt.close(fig)
    return mesures


def variantes_gravure(cfg: mp.Config) -> list:
    """Les variantes de gravure du socle (la B est devenue le réglage par défaut)."""
    return [
        ("A — Sobre", replace(cfg, socle_hauteur_ligne1=8.0, socle_hauteur_ligne2=5.5,
                              coeur_hauteur=4.5, socle_interligne=2.5)),
        ("B — Prénoms en grand", replace(cfg, socle_hauteur_ligne1=9.5, socle_hauteur_ligne2=5.0,
                                         coeur_hauteur=4.0, socle_interligne=2.0)),
        ("C — Sur deux lignes", replace(cfg, socle_ligne1="Camille\n& Antoine", socle_hauteur_ligne1=5.6,
                                        socle_hauteur_ligne2=4.5, coeur_hauteur=4.0, socle_interligne=1.1)),
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Aperçus des marque-places.")
    sous = ap.add_subparsers(dest="commande", required=True)
    a = sous.add_parser("polices", help="planche comparative des polices")
    a.add_argument("--sortie", default="sortie/apercus/planche_polices.png")
    b = sous.add_parser("rendu", help="image 3D d'un ou plusieurs marque-places assemblés")
    b.add_argument("prenoms", nargs="+")
    b.add_argument("--sortie", default="sortie/apercus")
    g = sous.add_parser("gravure", help="variantes de gravure du socle, vue de face et gros plan")
    g.add_argument("--sortie", default="sortie/apercus/variantes_gravure.png")
    for s in (a, b, g):
        s.add_argument("--config", default=None)
    args = ap.parse_args(argv)
    mp.console_utf8()
    chemin_cfg = Path(args.config) if args.config else (mp.DOSSIER / "config.toml")
    cfg = mp.charger_config(chemin_cfg if chemin_cfg.exists() else None)
    if args.commande == "polices":
        planche_polices(Path(args.sortie), cfg)
        print(f"Planche écrite : {args.sortie}")
    elif args.commande == "gravure":
        variantes = variantes_gravure(cfg)
        for (titre, _), m in zip(variantes, planche_gravure(variantes, Path(args.sortie))):
            print(titre, m)
        print(f"Planche écrite : {args.sortie}")
    else:
        for prenom in args.prenoms:
            base = Path(args.sortie) / mp.nom_fichier(prenom, cfg)
            rendu_assemble(prenom, cfg, Path(f"{base}_rendu.png"))
            rendu_pieces(prenom, cfg, Path(f"{base}_pieces.png"))
            print(f"Rendus écrits : {base}_rendu.png et {base}_pieces.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
