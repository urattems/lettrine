#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests du générateur de marque-places.

    python tests.py            (ou : python -m pytest tests.py)

Ils vérifient les règles du cahier des charges : initiales, pièces d'un seul tenant,
poche à 30 %, jeu constant, tenon qui entre dans la mortaise, équilibre, fichiers produits.
"""
from __future__ import annotations

import csv
import struct
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

import marque_places as mp

CFG = mp.Config()
PIEGES = ["Gaspard", "Joséphine", "Jacques-Antoine", "Noémie", "Charles-Édouard", "Aloïs", "Irène", "Lilou",
          "Éloïse", "Ismaël", "Gonçalo", "Noé", "Yolande", "Ana Sofia", "D'Angelo", "Marcellin"]
_SOCLE = None


def socle():
    global _SOCLE
    if _SOCLE is None:
        _SOCLE = mp.solide_socle(CFG)[0]
    return _SOCLE


def _aretes_ouvertes(stl: bytes) -> int:
    """Relit un STL binaire : nombre d'arêtes qui ne sont pas partagées par exactement deux triangles."""
    enr = np.frombuffer(stl[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("x", "<u2")])
    sommets, indice = np.unique(enr["v"].reshape(-1, 3), axis=0, return_inverse=True)
    tri = indice.reshape(-1, 3)
    aretes = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    _, compte = np.unique(aretes, axis=0, return_counts=True)
    return int((compte != 2).sum())


# --- prénom -> initiales et noms de fichiers ---------------------------------
def test_initiales():
    cas = {"Joséphine": "J", "Jacques-Antoine": "J-A", "Éloïse": "E", "josé-luis": "J-L", "  Claire-Lise ": "C-L",
           "Ana Sofia": "A", "D'Angelo": "D", "Charles-Édouard": "C-E"}
    for prenom, attendu in cas.items():
        assert mp.initiales(prenom, CFG) == attendu, (prenom, mp.initiales(prenom, CFG))
    assert mp.initiales("Ana Sofia", replace(CFG, initiales_espace="toutes")) == "A-S"
    assert mp.initiales("Éloïse", replace(CFG, initiale_sans_accent=False)) == "É"


def test_initiale_introuvable():
    try:
        mp.initiales("123", CFG)
    except ValueError:
        return
    raise AssertionError("un prénom sans lettre doit être refusé")


def test_noms_de_fichiers():
    assert mp.nom_fichier("Joséphine", CFG) == "J_josephine"
    assert mp.nom_fichier("Jacques-Antoine", CFG) == "J-A_jacques-antoine"
    assert mp.nom_fichier("Ana Sofia", CFG) == "A_ana-sofia"
    assert mp.nom_fichier("D'Angelo", CFG) == "D_d-angelo"


def test_casse():
    assert mp.texte_prenom("josé-LUIS", replace(CFG, prenom_casse="majuscule_initiale")) == "José-Luis"
    assert mp.texte_prenom("Joséphine", replace(CFG, prenom_casse="minuscule")) == "joséphine"
    assert mp.texte_prenom("  Ana   Sofia ", CFG) == "Ana Sofia"


# --- îlots et mesures --------------------------------------------------------
def test_raccord_des_ilots():
    forme = unary_union([box(0, 0, 10, 10), box(3, 13, 5, 15), box(14, 2, 18, 6)])   # un corps, un « point », un voisin
    for mode in ("deplacer", "pont"):
        uni, nb = mp.raccorder_ilots(forme, 0.8, mode)
        assert nb == 2 and uni.geom_type == "Polygon", mode
        assert uni.area >= 100, mode


def test_point_du_i_tombe_a_la_verticale():
    forme = unary_union([box(0, 0, 4, 10), box(1, 13, 3, 15)])
    uni, _ = mp.raccorder_ilots(forme, 0.8, "deplacer")
    x0, y0, x1, y1 = uni.bounds
    assert (x0, x1) == (0, 4) and abs(y1 - (15 - 3 - 0.8)) < 0.15       # descendu de 3 mm + 0,8 de recouvrement


def test_col_minimal():
    haltere = unary_union([box(0, 0, 10, 10), box(10, 4.5, 20, 5.5), box(20, 0, 30, 10)])   # col de 1 mm
    assert abs(mp.col_minimal(haltere) - 1.0) < 0.1
    assert mp.col_minimal(box(0, 0, 30, 10)) == 3.0                      # rien ne casse : valeur plafond


# --- chaque prénom piège -----------------------------------------------------
def test_pieces_d_un_seul_tenant_et_assemblables():
    for prenom in PIEGES:
        p = mp.construire(prenom, CFG)
        assert p.lettre.geom_type == "Polygon", f"{prenom} : lettre en plusieurs morceaux"
        assert p.nom.geom_type == "Polygon", f"{prenom} : prénom en plusieurs morceaux"
        assert mp.controler(p, CFG, socle()) == [], (prenom, mp.controler(p, CFG, socle()))


def test_largeur_max_du_prenom():
    for prenom in ("Jacques-Antoine", "Charles-Édouard", "Marcellin"):
        p = mp.construire(prenom, CFG)
        assert p.nom.bounds[2] - p.nom.bounds[0] <= CFG.prenom_largeur_max + 0.05, prenom
    assert mp.construire("Noé", CFG).infos["reduction"] == 1.0           # un prénom court garde sa taille


def test_le_Q_est_a_la_meme_hauteur_que_le_O():
    """La queue du Q plonge dans la plinthe : ce n'est pas elle qui porte la lettre."""
    q, o = mp.construire("Quitterie", CFG), mp.construire("Octave", CFG)
    assert abs(q.lettre_seule.bounds[3] - o.lettre_seule.bounds[3]) < 1.0, (q.lettre_seule.bounds, o.lettre_seule.bounds)
    assert q.lettre.bounds[1] >= -CFG.tenon_longueur - 0.01          # rien ne descend sous le tenon
    assert not q.alertes or all("ERREUR" not in a for a in q.alertes)


def test_rien_ne_depasse_trop_du_socle():
    """Initiales jamais plus larges que le socle ; prénom limité à socle + débord de chaque côté."""
    limite_nom = CFG.socle_largeur + 2 * CFG.prenom_debord_max
    for prenom in ("Jacques-Antoine", "Gwendoline", "Wilfried", "Marcellin", "Gaspard", "Iphigénie"):
        p = mp.construire(prenom, CFG)
        lx0, _, lx1, _ = p.lettre_seule.bounds
        assert lx1 - lx0 <= CFG.socle_largeur + 0.05, (prenom, lx1 - lx0)
        assert p.nom.bounds[2] - p.nom.bounds[0] <= limite_nom + 0.05, prenom
    # une lettre étroite ne doit pas écraser son prénom : la limite se cale sur le socle, pas sur le I
    assert mp.construire("Iphigénie", CFG).infos["reduction"] > 0.9
    # réglages : valeur négative = aucune limite sur la lettre, 0 = aucun plafond de débord
    libre = replace(CFG, largeur_lettre_max=-1.0, prenom_debord_max=0.0)
    p = mp.construire("Jacques-Antoine", libre)
    assert p.lettre_seule.bounds[2] - p.lettre_seule.bounds[0] > CFG.socle_largeur + 10
    assert p.infos["reduction_lettre"] == 1.0


def test_liaisons_du_prenom_assez_epaisses():
    for prenom in PIEGES:
        p = mp.construire(prenom, CFG)
        assert p.infos["col_min"] >= CFG.prenom_col_min - 0.05, (prenom, p.infos["col_min"])


def test_poche_a_30_pourcent_et_jeu_constant():
    for prenom in ("Gaspard", "Joséphine", "Jacques-Antoine"):
        p = mp.construire(prenom, CFG)
        lettre = mp.solide_lettre(p, CFG)
        z = lettre.bounding_box()
        assert abs(z[5] - CFG.epaisseur_lettre) < 1e-6 and abs(z[2]) < 1e-6
        # sous la poche il reste 70 % d'épaisseur : la coupe juste sous le fond de poche est la lettre entière
        sous = lettre.slice(CFG.epaisseur_lettre - CFG.profondeur_poche - 0.05).area()
        assert abs(sous - p.lettre.area) < 0.5, prenom
        dans = lettre.slice(CFG.epaisseur_lettre - 0.05).area()
        assert abs(dans - p.dessus.area) < 0.5, prenom
        assert abs(CFG.profondeur_poche - 1.5) < 1e-9
        # jeu : la matière du dessus de la lettre reste à au moins « jeu » du prénom, partout
        assert p.dessus.distance(p.nom) >= CFG.jeu_poche - 0.02, (prenom, p.dessus.distance(p.nom))
        # et la poche couvre tout le prénom posé sur la lettre
        assert p.nom.intersection(p.lettre).difference(p.lettre.difference(p.dessus)).area < 0.01


def test_prenom_en_relief():
    p = mp.construire("Gaspard", CFG)
    lettre, nom = mp.assembler(p, CFG)
    # la lettre debout occupe 5 mm de profondeur ; le prénom dépasse vers l'invité (y plus petit) de 1,5 mm
    assert abs((lettre.bounding_box()[1] - nom.bounding_box()[1]) - (CFG.prenom_epaisseur - CFG.profondeur_poche)) < 0.01


def test_tenon_et_mortaise():
    p = mp.construire("Gaspard", CFG)
    b = p.lettre.bounds
    assert abs(b[1] + CFG.tenon_longueur) < 1e-6                         # le tenon descend de 12 mm sous le socle
    lettre, _ = mp.assembler(p, CFG)
    assert (lettre ^ socle()).volume() < 0.05                            # il entre sans forcer...
    serre = mp.solide_socle(replace(CFG, jeu_mortaise=-0.2))[0]                  # ...et le contrôle sait dire non
    assert (lettre ^ serre).volume() > 5
    assert any("mortaise" in x for x in mp.controler(p, CFG, serre))


def test_jeux_separes():
    """jeu_poche ne touche qu'à la poche du prénom, jeu_mortaise qu'à la mortaise du socle."""
    a, b = replace(CFG, jeu_poche=0.10), replace(CFG, jeu_poche=0.25)
    pa, pb = mp.construire("Joséphine", a), mp.construire("Joséphine", b)
    assert abs(pa.dessus.distance(pa.nom) - 0.10) < 0.02 and abs(pb.dessus.distance(pb.nom) - 0.25) < 0.02
    assert pb.poche.area > pa.poche.area                                  # poche plus large...
    assert abs(mp.solide_socle(a)[0].volume() - mp.solide_socle(b)[0].volume()) < 1e-6   # ...socle inchangé
    m1, m2 = replace(CFG, jeu_mortaise=0.10), replace(CFG, jeu_mortaise=0.25)
    s1, s2 = mp.solide_socle(m1)[0], mp.solide_socle(m2)[0]
    attendu = ((16 + 0.5) * (5 + 0.5) - (16 + 0.2) * (5 + 0.2)) * (CFG.tenon_longueur + CFG.mortaise_surprofondeur)
    assert abs((s1.volume() - s2.volume()) - attendu) < 0.15 * attendu    # seule la mortaise s'élargit
    assert mp.construire("Joséphine", m1).poche.equals(mp.construire("Joséphine", m2).poche)
    p = mp.construire("Joséphine", m1)
    assert mp.controler(p, m1, s1) == [] and mp.controler(mp.construire("Joséphine", m2), m2, s2) == []


def test_essai_jeu():
    """Lettres d'essai : une par jeu, chacune d'un seul tenant, marquée sur le tenon ; un seul prénom."""
    pieces = mp.solides_essai_jeu("Marcellin", CFG, [0.10, 0.12])
    assert set(pieces) == {"M_marcellin_lettre_poche010", "M_marcellin_lettre_poche012", "M_marcellin_prenom"}
    for nom, m in pieces.items():
        assert len(m.decompose()) == 1, nom
    for j in (0.10, 0.12):
        p = mp.construire("Marcellin", replace(CFG, jeu_poche=j))
        nu = mp.solide_lettre(p, CFG).volume()
        marque = pieces[f"M_marcellin_lettre_poche{round(j * 100):03d}"].volume()
        assert 2 < nu - marque < 30, (j, nu - marque)                   # le marquage est là, et petit
    # le marquage reste dans le tenon : la partie visible de la lettre (au-dessus du socle) est intacte
    z = CFG.epaisseur_lettre - 0.2
    marque = mp.cs_vers_shapely(pieces["M_marcellin_lettre_poche010"].slice(z))
    nu = mp.cs_vers_shapely(mp.solide_lettre(mp.construire("Marcellin", replace(CFG, jeu_poche=0.10)), CFG).slice(z))
    grave = nu.difference(marque)
    assert grave.area > 2 and grave.bounds[3] < 0                         # tout le marquage est sous le socle (y < 0)


def test_les_26_lettres():
    for i in range(26):
        lettre = chr(65 + i)
        p = mp.construire(lettre + "ana", CFG)
        assert p.initiales == lettre
        assert mp.controler(p, CFG, socle()) == [], (lettre, mp.controler(p, CFG, socle()))
        assert p.lettre.intersection(box(-8, -12, 8, 0)).area > 0.95 * 16 * 12, lettre      # tenon complet et centré


def test_sans_plinthe():
    cfg = replace(CFG, plinthe_hauteur=0.0)
    s = mp.solide_socle(cfg)[0]
    for prenom in ("Gaspard", "Octave", "Noé"):
        p = mp.construire(prenom, cfg)
        assert p.lettre.geom_type == "Polygon"
        assert mp.controler(p, cfg, s) == [], (prenom, mp.controler(p, cfg, s))


def test_plinthe_si_besoin():
    """Pas de barre sous M, V, O (la lettre touche le tenon) ; la barre reste sous A, H, N."""
    cfg = replace(CFG, plinthe_mode="si_besoin")
    s = mp.solide_socle(cfg)[0]
    for prenom, barre in (("Marcellin", False), ("Valentin", False), ("Octave", False), ("Iris", False),
                          ("Aloïs", True), ("Hector", True), ("Noémie", True), ("Jacques-Antoine", True),
                          ("Faustine", False), ("Pascal", False), ("Romain", True)):
        p = mp.construire(prenom, cfg)
        assert (p.infos["plinthe"] > 0) == barre, prenom
        assert p.lettre.geom_type == "Polygon", prenom
        assert mp.controler(p, cfg, s) == [], (prenom, mp.controler(p, cfg, s))
        assert p.lettre.bounds[1] >= -cfg.tenon_longueur - 1e-6                      # rien sous le tenon
        assert p.lettre.intersection(box(-30, -1, 30, 0)).area <= 16 * 1 + 1e-6, prenom   # sous le socle : le tenon seul
    for prenom in ("Faustine", "Pascal"):                                   # la jambe du F / du P est sur le tenon
        p = mp.construire(prenom, cfg)
        assert p.lettre.intersection(box(-8, 0, 8, 0.3)).area / 0.3 > 15, prenom
    m = mp.construire("Marcellin", cfg)
    avec_barre = replace(CFG, plinthe_mode="lettre")
    assert m.lettre.intersection(box(-60, 0, 60, 2)).area < mp.construire("Marcellin", avec_barre).lettre.intersection(
        box(-60, 0, 60, 2)).area                                                       # la barre a bien disparu
    sabot = mp.construire("Marcellin", replace(cfg, plinthe_sabot=1.5))
    assert sabot.lettre.intersection(box(-8, 0, 8, 1.5)).area > 0.99 * 16 * 1.5     # le sabot cache la mortaise


def test_jeu_en_plus_sur_les_petites_formes():
    """Point du i : jeu plus large ; pointe de lettre trop fine dans la boucle du e : creusée."""
    base = mp.construire("Marcellin", replace(CFG, jeu_trous=0.0, jeu_ilots=0.0))
    plus = mp.construire("Marcellin", replace(CFG, jeu_trous=0.05, jeu_ilots=0.05))
    assert plus.poche.area > base.poche.area + 1.0
    assert base.poche.difference(plus.poche.buffer(1e-4)).is_empty                    # on ne fait qu'agrandir
    # le jeu ailleurs ne change pas : loin des îlots et des boucles, même contour
    assert abs(plus.poche.area - base.poche.area) < 0.05 * base.poche.area
    assert mp.controler(plus, CFG, mp.solide_socle(CFG)[0]) == []
    for nom in ("jeu_trous", "jeu_ilots"):
        try:
            replace(CFG, **{nom: 0.5}).verifier()
            raise AssertionError(nom)
        except ValueError:
            pass


def test_conge_avant_du_socle():
    """Congé entre face avant et pente : socle fermé, plus léger qu'à arête vive, gravure toujours dans la pente."""
    vif = mp.solide_socle(replace(CFG, socle_conge=0.0))[0]
    for r in (2.0, 3.0):
        cfg = replace(CFG, socle_conge=r, socle_plat=12.0, socle_marge=2.0, socle_marge_pente=1.5,
                      socle_hauteur_ligne1=10.7, socle_interligne=3.0)
        cfg.verifier()
        s, alertes = mp.solide_socle(cfg)
        assert alertes == [] and s.genus() == 0, (r, alertes)
        m = mp.mesures_gravure(cfg)
        assert m["marge_cotes"] >= 1.99 and m["marge_pente"] >= 1.5, m
        assert s.volume() < vif.volume()
    try:
        replace(CFG, socle_conge=20.0).verifier()
        raise AssertionError("congé trop grand accepté")
    except ValueError:
        pass


def test_socle_tout_arrondi():
    """Toutes les arêtes arrondies sauf le dessous : fermé, dessous plat, mortaise intacte, texte hors des arrondis."""
    cfg = replace(CFG, socle_arrondi=2.0, socle_chanfrein_dessous=0.0, socle_marge=2.5)
    cfg.verifier()
    s, alertes = mp.solide_socle(cfg)
    assert alertes == [] and s.genus() == 0, alertes
    b = s.bounding_box()
    assert abs(b[3] - b[0] - cfg.socle_largeur) < 0.05 and abs(b[4] - b[1] - cfg.socle_profondeur) < 0.05
    dessous = s.slice(0.05).area()                     # dessous presque entier : seuls les coins sont arrondis
    assert dessous > 0.97 * cfg.socle_largeur * cfg.socle_profondeur, dessous
    trou = mp.cs_vers_shapely(s.slice(cfg.socle_hauteur_arriere - 3))   # la mortaise traverse ce niveau
    mw = cfg.tenon_largeur + 2 * cfg.jeu_mortaise
    assert sum(mp.Polygon(t).area for p in mp.composantes(trou) for t in p.interiors) > 0.95 * mw * (
        cfg.epaisseur_lettre + 2 * cfg.jeu_mortaise)
    assert mp.mesures_gravure(cfg)["marge_cotes"] >= cfg.socle_arrondi
    try:
        replace(CFG, socle_arrondi=4.0).verifier()
        raise AssertionError("arrondi trop grand accepté")
    except ValueError:
        pass


def test_lisere():
    """Liseré doré posé sur le prénom : jamais plus large que le prénom, juste au-dessus, collé sans chevauchement."""
    for prenom in ("Joséphine", "Aloïs", "Jacques-Antoine"):
        p = mp.construire(prenom, CFG)
        prenom_3d, lis = mp.solide_prenom(p, CFG), mp.solide_lisere(p, CFG)
        b = lis.bounding_box()
        assert abs(b[2] - CFG.prenom_epaisseur) < 1e-6 and abs(b[5] - CFG.prenom_epaisseur - CFG.lisere_relief) < 1e-6
        assert (prenom_3d ^ lis).volume() < 1e-3, prenom                          # posé dessus, sans se mélanger
        bande = mp.cs_vers_shapely(lis.slice(CFG.prenom_epaisseur + CFG.lisere_relief / 2))
        assert bande.difference(p.nom).area < 0.01, prenom                       # ne déborde jamais du prénom
        assert 0.3 < bande.area / p.nom.area < 0.85, prenom                      # du blanc reste visible (prénom composé, réduit : 78 %)
    try:
        replace(CFG, production_prenoms="arc-en-ciel").verifier()
        raise AssertionError("mode de prénoms inconnu accepté")
    except ValueError:
        pass


def test_socle_chanfrein_dessous():
    """Socle arrondi : arrondi 1 mm, chanfrein 45° au dessous, congé avant gardé à 2 mm, poche intacte."""
    cfg = replace(CFG, socle_arrondi=1.0, socle_chanfrein_dessous=1.0, socle_conge=2.0, socle_decor="plaquette")
    cfg.verifier()
    s, alertes = mp.solide_socle(cfg)
    assert alertes == [] and s.genus() == 0, alertes
    b = s.bounding_box()
    W, D, c = cfg.socle_largeur, cfg.socle_profondeur, cfg.socle_chanfrein_dessous
    assert abs(b[3] - b[0] - W) < 0.05 and abs(b[4] - b[1] - D) < 0.05 and abs(b[2]) < 1e-6
    retrait = c - 0.05                                  # à 0,05 du plateau, le chanfrein rentre de c - 0,05
    plein = (W - 2 * retrait) * (D - 2 * retrait)
    assert 0.98 * plein < s.slice(0.05).area() <= plein + 0.5, s.slice(0.05).area()
    assert s.slice(c + 0.2).area() > 0.995 * W * D       # au-dessus du chanfrein : pleine largeur, coins arrondis
    assert abs(mp._retrait_conge(cfg) - mp._retrait_conge(replace(cfg, socle_arrondi=0.0))) < 1e-9   # congé avant inchangé
    try:
        replace(cfg, socle_chanfrein_dessous=1.5).verifier()
        raise AssertionError("chanfrein plus grand que l'arrondi accepté")
    except ValueError:
        pass


def test_plaquette_gravure():
    """Plaquette d'essai : une pièce fermée, face inclinée comme la pente du socle, gravure et numéro creusés."""
    m = mp.solide_plaquette_gravure(CFG, 3)
    assert m.genus() >= 0 and len(m.decompose()) == 1
    plein = mp.solide_plaquette_gravure(replace(CFG, gravure_profondeur=0.0), 3)
    assert m.volume() < plein.volume() - 20                       # le texte est bien creusé
    b = m.bounding_box()
    pente = np.degrees(np.arctan2(b[5] - 1.2, b[4] - b[1]))
    assert abs(pente - CFG.angle_chanfrein) < 0.5, pente


def test_echantillon_polices():
    """Échantillonneur à plat : une seule plaque fine, toutes les lignes gravées sans la traverser."""
    import bambu
    m = mp.solide_echantillon_polices(CFG, [(f, h, ep) for _, f, h, ep in bambu.POLICES_GRAVURE])
    assert len(m.decompose()) == 1
    b = m.bounding_box()
    assert abs(b[5] - 1.6) < 1e-6 and b[3] - b[0] < 90
    assert m.slice(0.3).area() > 0.99 * (b[3] - b[0]) * (b[4] - b[1])     # le fond n'est pas percé


def test_essai_plaquettes():
    """3 plaquettes bicolores : blanc et couleur ne se chevauchent pas ; relief au-dessus, affleurant au ras du
    plateau, creusé sous le blanc."""
    s = mp.solides_essai_plaquettes(CFG, premiere_couche=0.10, hauteur_couche=0.12)
    blanc, couleur = s["blanc"], s["couleur"]
    assert (blanc ^ couleur).volume() < 1e-3
    assert abs(couleur.bounding_box()[5] - 2.14) < 1e-6 and abs(blanc.bounding_box()[5] - 1.54) < 1e-6
    # aucune frontière blanc / couleur au milieu d'une couche (sinon le trancheur sort des éclats)
    milieux = [0.05] + [0.10 + 0.12 * k + 0.06 for k in range(20)]
    for z in milieux:
        for m in (blanc, couleur):
            assert abs(m.slice(z - 0.03).area() - m.slice(z + 0.03).area()) < 1e-3, z
    assert mp.caler_sur_couches(1.0, 0.10, 0.12) in (0.94, 1.06) and mp.caler_sur_couches(1.6, 0.2, 0.12) == 1.64
    assert couleur.bounding_box()[2] < 1e-6                           # l'affleurant et le creusé partent du plateau
    assert couleur.volume() > 200 and blanc.volume() > 1000


def test_essai_poches():
    """Plaque à poches + plaquettes : 5 pièces blanches, relief au-dessus du blanc, hauteurs sur des fins de couche
    de 0,20, texte réduit mais trait encore imprimable, et chaque plaquette rentre dans sa poche avec le jeu."""
    s = mp.solides_essai_poches(CFG)
    blanc, couleur = s["blanc"], s["couleur"]
    assert len(blanc.decompose()) == 5                                  # la plaque + 4 fonds de plaquette
    assert (blanc ^ couleur).volume() < 1e-3
    assert abs(blanc.bounding_box()[5] - 2.4) < 1e-6
    assert abs(couleur.bounding_box()[2] - 1.6) < 1e-6 and abs(couleur.bounding_box()[5] - 2.2) < 1e-6
    for z in [0.1 + 0.2 * k for k in range(12)]:                       # rien ne change au milieu d'une couche
        for m in (blanc, couleur):
            assert abs(m.slice(z - 0.05).area() - m.slice(z + 0.05).area()) < 1e-3, z
    for modele, texte in s["textes"].items():
        contour, decor, zone = mp.forme_plaquette(modele, 64.0, 23.0)
        x0, y0, x1, y1 = texte.bounds
        assert x1 - x0 <= zone[0] + 0.05 and y1 - y0 <= zone[1] + 0.05, modele
        assert mp.trait_le_plus_fin(texte) >= CFG.gravure_trait_min, modele
        assert texte.difference(contour.buffer(-0.5)).area < 1e-6, modele      # le texte reste sur la plaquette
        assert decor.is_empty or decor.difference(contour).area < 1e-6, modele
        poche = contour.buffer(0.12, quad_segs=8)
        assert poche.contains(contour) and contour.hausdorff_distance(poche) < 0.2, modele
        assert contour.bounds[3] - contour.bounds[1] <= 23.0 + 1e-6               # rentre dans la pente du socle
    # la 7 (la 5 sans clous) a le même contour que la 5 : elle entre dans la poche 5
    c5, d5, _ = mp.forme_plaquette(5, 64.0, 23.0)
    c7, d7, _ = mp.forme_plaquette(7, 64.0, 23.0)
    assert c5.symmetric_difference(c7).area < 1e-6 and d7.area < d5.area
    p7 = mp.solides_plaquette_relief(CFG, 7)
    assert len(p7["blanc"].decompose()) == 1 and len(p7["decor"].decompose()) == 1      # le cadre d'un seul tenant
    for a, b in (("blanc", "texte"), ("blanc", "decor"), ("texte", "decor")):        # 3 couleurs sans chevauchement
        assert (p7[a] ^ p7[b]).volume() < 1e-3, (a, b)
    assert mp.solides_plaquette_relief(CFG, 2)["decor"] is None


def test_lettre_autre_police():
    """Le J de Parisienne pris dans une autre police : seule la ligne 1 change, même hauteur de capitale, le reste en
    place, et le trait reste imprimable."""
    cj = mp.replace(CFG, socle_ligne1="Noémie & Joachim")
    base = mp.forme_gravure(mp.replace(cj, lettres_autre_police_ligne1="", autre_police_ligne1=""))
    c = mp.replace(cj, lettres_autre_police_ligne1="J", autre_police_ligne1="RougeScript-Regular.ttf")
    g = mp.forme_gravure(c)
    assert g.symmetric_difference(base).area > 1.0                     # le J a bien changé
    seul = mp.forme_ligne("J", "RougeScript-Regular.ttf", 0, CFG.socle_hauteur_ligne1, 0, 999, CFG)
    pol = mp.police("RougeScript-Regular.ttf")
    assert abs(pol.h_capitale * CFG.socle_hauteur_ligne1 / pol.h_capitale - CFG.socle_hauteur_ligne1) < 1e-9
    assert not seul.is_empty
    sans = mp.forme_ligne("Noémie & Joachim", CFG.police_ligne1, 0, 7.7, 0.15, 999, CFG)
    avec = mp.forme_ligne("Noémie & Joachim", CFG.police_ligne1, 0, 7.7, 0.15, 999, CFG,
                          ("J", "RougeScript-Regular.ttf"))
    gauche = lambda geom: geom.intersection(mp.box(-999, -99, geom.bounds[0] + 20, 99)).area
    assert abs(gauche(sans) - gauche(avec)) < 0.5                    # « Noémie » ne bouge pas (à la translation près)
    assert mp.trait_le_plus_fin(g) >= CFG.gravure_trait_min


def test_3mf_multipieces():
    """Projet 3MF à objets multi-pièces : chaque pièce garde son filament, et pas de métadonnée « Application »
    (avec elle, la CLI de Bambu Studio 2.9.1.70 plante)."""
    import tempfile
    import zipfile
    import bambu
    a = mp.Manifold.cube((10, 10, 2))
    b = mp.Manifold.cube((4, 4, 1)).translate((3, 3, 2))
    with tempfile.TemporaryDirectory() as d:
        chemin = bambu.ecrire_3mf_multipieces([("o1", (50, 50), [("fond", a, 1), ("haut", b, 3)]),
                                               ("o2", (90, 50), [("fond", a, 1)])], mp.Path(d) / "t.3mf")
        with zipfile.ZipFile(chemin) as z:
            reglages = z.read("Metadata/model_settings.config").decode()
            principal = z.read("3D/3dmodel.model").decode()
            assert len([n for n in z.namelist() if n.startswith("3D/Objects/")]) == 2
    import re
    assert reglages.count("<object ") == 2 and reglages.count("<part ") == 3
    assert '<metadata key="name" value="haut"/><metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>' \
           '<metadata key="extruder" value="3"/>' in reglages
    assert "Application" not in principal
    # numéros de maillage uniques dans tout le projet (sinon Bambu reprend les pièces du 1er objet partout),
    # et chaque pièce des réglages porte le numéro de son maillage (sinon elle perd son filament)
    maillages = re.findall(r'<component [^>]*objectid="(\d+)"', principal)
    assert len(maillages) == len(set(maillages)) == 3
    assert sorted(re.findall(r'<part id="(\d+)"', reglages)) == sorted(maillages)


def test_essai_morceau():
    """Mini-essai : deux pièces d'un seul tenant, la fin du prénom entre dans son morceau de lettre."""
    s = mp.solides_essai_morceau("Marcellin", CFG)
    assert len(s) == 2
    for nom, m in s.items():
        assert m.genus() == 0 or m.num_vert() > 0, nom
        assert len(m.decompose()) == 1, nom
    lettre, prenom = s["M_marcellin_morceau_lettre"], s["M_marcellin_morceau_prenom"]
    T, prof = CFG.epaisseur_lettre, CFG.profondeur_poche
    # posé dans la poche (retourné), le prénom ne touche jamais la matière de la lettre
    pose = prenom.translate((0, 0, T - prof))          # face du dessous du prénom sur le fond de la poche
    assert (pose ^ lettre).volume() < 0.05
    assert (prenom.translate((0, 0, T - prof - 0.5)) ^ lettre).volume() > 1.0   # le contrôle mord bien


def test_modes_et_polices_de_rechange():
    variantes = [replace(CFG, ilot_mode="pont"),
                 replace(CFG, police_prenom="LeckerliOne-Regular.ttf"),
                 replace(CFG, police_prenom="DancingScript[wght].ttf", graisse_prenom=700),
                 replace(CFG, police_prenom="Cookie-Regular.ttf"),
                 replace(CFG, police_lettre="Lora[wght].ttf", graisse_lettre=700),
                 replace(CFG, prenom_casse="minuscule")]
    for cfg in variantes:
        for prenom in ("Joséphine", "Jacques-Antoine", "Aloïs"):
            p = mp.construire(prenom, cfg)
            assert p.nom.geom_type == "Polygon" and p.lettre.geom_type == "Polygon"
            assert mp.controler(p, cfg, socle()) == [], (cfg.police_prenom, prenom, mp.controler(p, cfg, socle()))


# --- socle et calibration ----------------------------------------------------
def test_socle():
    """Socle en mode « gravure » (texte gravé dans la pente, l'ancien décor), arêtes vives : aires exactes."""
    CG = replace(CFG, socle_decor="gravure", socle_arrondi=0.0, socle_chanfrein_dessous=0.0)
    s = mp.solide_socle(CG)[0]
    W, D, hb, hf, plat = (CFG.socle_largeur, CFG.socle_profondeur, CFG.socle_hauteur_arriere,
                          CFG.socle_hauteur_avant, CFG.socle_plat)
    assert [round(v, 3) for v in s.bounding_box()] == [-W / 2, 0, 0, W / 2, D, hb]
    assert len(s.decompose()) == 1
    plein = W * (plat * hb + (hb + hf) / 2 * (D - plat))
    assert 0.94 * plein < s.volume() < plein                              # mortaise + gravure retirées
    # la mortaise : à 5 mm sous le dessus, la coupe = profil plein - (tenon + jeu de chaque côté)
    # (mesurée sur un socle sans gravure : la gravure traverse aussi cette coupe)
    nu = mp.solide_socle(replace(CG, socle_ligne1="", socle_ligne2=""))[0]
    z = hb - 5
    profondeur = plat + (hb - z) / (hb - hf) * (D - plat)
    aire_mortaise = (CFG.tenon_largeur + 2 * CFG.jeu_mortaise) * (CFG.epaisseur_lettre + 2 * CFG.jeu_mortaise)
    assert abs(nu.slice(z).area() - (W * profondeur - aire_mortaise)) < 0.5
    # la gravure retire de la matière, 0,9 mm de profondeur au plus
    assert 50 < nu.volume() - s.volume() < 0.9 * CFG.socle_largeur * 24.7
    # il reste de la matière sous la mortaise et autour
    assert hb - CFG.tenon_longueur - CFG.mortaise_surprofondeur >= 4
    assert (plat - CFG.epaisseur_lettre - 2 * CFG.jeu_mortaise) / 2 >= 3
    assert 30 <= CFG.angle_chanfrein <= 40
    assert mp.solide_socle(CG)[1] == []                                   # aucune alerte de gravure


def test_socle_poche_plaquette():
    """Socle en mode « plaquette » : une poche au contour de la plaquette + jeu, profonde du blanc, d'un seul
    tenant ; la plaquette (blanc) posée dans la poche ne touche pas le socle, et la poche mord bien."""
    s, alertes = mp.solide_socle(CFG)
    assert alertes == [] and len(s.decompose()) == 1 and s.genus() == 0
    nu = mp.solide_socle(replace(CFG, socle_decor="gravure", socle_ligne1="", socle_ligne2=""))[0]
    contour = mp.forme_plaquette(CFG.plaquette_modele, CFG.plaquette_largeur, CFG.plaquette_hauteur)[0]
    poche = contour.buffer(CFG.jeu_plaquette, quad_segs=8)
    assert abs((nu.volume() - s.volume()) - poche.area * CFG.plaquette_fond) < 0.03 * poche.area * CFG.plaquette_fond
    # la plaquette, posée comme la poche (même transformation), entre sans toucher ; 0,3 mm plus bas elle mord
    import math
    D, plat, hb, hf = CFG.socle_profondeur, CFG.socle_plat, CFG.socle_hauteur_arriere, CFG.socle_hauteur_avant
    a, t = math.radians(CFG.angle_chanfrein), (mp._retrait_conge(CFG) - mp._retrait_haut(CFG)) / 2

    def pose(m):
        return m.rotate((CFG.angle_chanfrein, 0, 0)).translate(
            (0, (D - plat) / 2 + t * math.cos(a), (hf + hb) / 2 + t * math.sin(a)))
    blanc = mp.extruder(contour, -CFG.plaquette_fond, 0)
    assert (pose(blanc) ^ s).volume() < 0.05
    assert (pose(mp.extruder(contour.buffer(0.3), -CFG.plaquette_fond, 0)) ^ s).volume() > 1.0
    with_err = replace(CFG, plaquette_hauteur=30.0)
    try:
        with_err.verifier()
        assert False, "une plaquette de 30 mm ne tient pas dans la pente"
    except ValueError:
        pass


def test_gravure_trop_fine_signalee():
    # Great Vibes sans épaississement : déliés de 0,14 mm, la buse de 0,4 ne peut pas les graver
    CG = replace(CFG, socle_decor="gravure")
    alertes = mp.solide_socle(replace(CG, police_ligne1="GreatVibes-Regular.ttf", epaississement_ligne1=0.0))[1]
    assert any("trait de gravure" in a for a in alertes), alertes
    alertes = mp.solide_socle(replace(CG, socle_interligne=15.0))[1]
    assert any("trop haut" in a for a in alertes), alertes


def test_gravure_du_socle():
    """Texte dans la pente sans toucher les bords, trait assez épais, cœurs dessinés à la bonne taille."""
    m = mp.mesures_gravure(CFG)
    assert m["marge_cotes"] >= CFG.socle_marge - 0.01 and m["marge_pente"] >= CFG.socle_marge_pente, m
    assert m["trait_min"] >= CFG.gravure_trait_min, m
    # l'épaississement élargit chaque trait de 2 × epaississement
    h1, e1 = CFG.socle_hauteur_ligne1, CFG.epaississement_ligne1
    nu = mp.trait_le_plus_fin(mp.forme_ligne(CFG.socle_ligne1, CFG.police_ligne1, 0, h1, 0.0, 1e9, CFG))
    epais = mp.trait_le_plus_fin(mp.forme_ligne(CFG.socle_ligne1, CFG.police_ligne1, 0, h1, e1, 1e9, CFG))
    assert nu < 0.4 and abs(epais - (nu + 2 * e1)) < 0.08, (nu, epais)
    assert m["trait_min"] <= epais + 0.01                 # la date peut être plus fine que les prénoms
    # la date : 3 groupes de chiffres + 2 cœurs, chaque cœur haut de coeur_hauteur
    hc, h2 = CFG.coeur_hauteur, CFG.socle_hauteur_ligne2
    c = mp.forme_coeur(hc)
    assert abs((c.bounds[3] - c.bounds[1]) - hc) < 0.01 and c.is_valid
    sans = mp.forme_ligne("14 06 2025", CFG.police_ligne2, CFG.graisse_ligne2, h2, 0.0, 1e9, CFG)
    avec = mp.forme_ligne(CFG.socle_ligne2, CFG.police_ligne2, CFG.graisse_ligne2, h2, 0.0, 1e9, CFG)
    assert abs((avec.area - sans.area) - 2 * c.area) < 0.5
    morceaux = sorted(mp.composantes(avec), key=lambda g: g.bounds[0])
    coeurs = [g for g in morceaux if abs(g.area - c.area) < 0.3]
    assert len(coeurs) == 2
    for g in coeurs:                                   # un cœur ne touche pas les chiffres voisins
        autres = mp.propre(unary_union([h for h in morceaux if h is not g]))
        assert g.distance(autres) > 1.0
    # coupé en deux lignes avec « \n » : trois lignes empilées, toujours dans la pente
    une = replace(CFG, socle_hauteur_ligne1=6.0, socle_interligne=1.5)
    deux = replace(une, socle_ligne1="Camille\n& Antoine")
    hauteur = lambda c: mp.forme_gravure(c).bounds[3] - mp.forme_gravure(c).bounds[1]
    assert hauteur(deux) > hauteur(une) + 5


def test_maillages_fermes():
    """Chaque solide, une fois écrit comme dans un STL, est fermé (aucune arête orpheline)."""
    solides = dict(mp.solides_calibration(CFG), socle=socle())
    for prenom in PIEGES:
        p = mp.construire(prenom, CFG)
        solides[prenom + " / lettre"] = mp.solide_lettre(p, CFG)
        solides[prenom + " / prénom"] = mp.solide_prenom(p, CFG)
    for nom, m in solides.items():
        tri = mp.triangles_propres(m)
        _, indice = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
        t = indice.reshape(-1, 3)
        aretes = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
        _, compte = np.unique(aretes, axis=0, return_counts=True)
        assert (compte == 2).all(), f"{nom} : {(compte != 2).sum()} arêtes non fermées"


def test_calibration():
    pieces = mp.solides_calibration(CFG)
    assert set(pieces) == {"calibration_mortaises", "calibration_tenon", "calibration_poches", "calibration_prenom"}
    for nom, m in pieces.items():
        assert len(m.decompose()) == 1 and m.volume() > 0, nom
    assert abs(pieces["calibration_tenon"].bounding_box()[5] - CFG.epaisseur_lettre) < 1e-6
    assert abs(pieces["calibration_prenom"].bounding_box()[5] - CFG.prenom_epaisseur) < 1e-6


# --- configuration et fichiers -----------------------------------------------
def test_config():
    cfg = mp.charger_config(mp.DOSSIER / "config.toml")
    assert cfg == CFG, "config.toml doit refléter les valeurs par défaut du script"
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "c.toml"
        f.write_text("[x]\njeu_poche = 0.15\nhauteur_lettre = 70\n", encoding="utf-8")
        c = mp.charger_config(f)
        assert c.jeu_poche == 0.15 and c.jeu_mortaise == CFG.jeu_mortaise and c.hauteur_lettre == 70
        for contenu in ("[x]\njeux = 0.15\n", "[x]\nprenom_epaisseur = 1.0\n", '[x]\nilot_mode = "colle"\n',
                        "[x]\njeu = 0.15\n",            # ancien réglage unique : refusé avec un message clair
                        "[x]\njeu_poche = 1.2\n",       # faute de frappe probable (1,2 mm par côté)
                        "[x]\njeu_mortaise = -0.1\n"):
            f.write_text(contenu, encoding="utf-8")
            try:
                mp.charger_config(f)
            except ValueError:
                continue
            raise AssertionError(f"réglage invalide accepté : {contenu!r}")


def test_lecture_des_listes():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "a.csv").write_text("prenom;table\nJoséphine;1\nNoémie;1\nJoséphine;2\n", encoding="utf-8-sig")
        assert mp.lire_prenoms(d / "a.csv") == [("Joséphine", 2), ("Noémie", 1)]
        (d / "b.csv").write_text("Nom,Prénom,Quantité\nDupont,Éloïse,3\nMartin,Noé,\n", encoding="utf-8")
        assert mp.lire_prenoms(d / "b.csv") == [("Éloïse", 3), ("Noé", 1)]
        (d / "c.txt").write_bytes("Joséphine\n\nAloïs\n".encode("cp1252"))          # liste simple, encodage Windows
        assert mp.lire_prenoms(d / "c.txt") == [("Joséphine", 1), ("Aloïs", 1)]


def test_lecture_json():
    """Liste JSON : prénoms seuls, ou objets avec catégorie et quantité ; un JSON mal formé est refusé clairement."""
    import production as pr
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "a.json").write_text('["Agathe", " Jacques-Antoine ", "", "Agathe"]', encoding="utf-8")
        assert mp.lire_prenoms(d / "a.json") == [("Agathe", 2), ("Jacques-Antoine", 1)]
        (d / "b.json").write_text('[{"prenom": "Héloïse", "categorie": "femme"}, '
                                  '{"Prénom": "Gaspard", "Catégorie": "garçon", "quantite": 2}]', encoding="utf-8-sig")
        assert mp.lire_prenoms(d / "b.json") == [("Héloïse", 1), ("Gaspard", 2)]
        assert pr.lire_liste(d / "b.json") == [("Héloïse", "femmes"), ("Gaspard", "hommes"), ("Gaspard", "hommes")]
        (d / "c.json").write_text('{"invites": ["Noé"]}', encoding="utf-8")
        assert mp.lire_prenoms(d / "c.json") == [("Noé", 1)]
        for mauvais in ('["Noé",', '{"x": 1}', '[3]'):
            (d / "m.json").write_text(mauvais, encoding="utf-8")
            try:
                mp.lire_prenoms(d / "m.json")
            except ValueError:
                continue
            raise AssertionError(f"JSON invalide accepté : {mauvais}")
        # pas de catégorie : tout le monde dans le même groupe (une seule couleur, couleurs.lettre)
        assert {g for _, g in pr.lire_liste(d / "a.json")} == {"tous"}
        (d / "x.json").write_text('[{"prenom": "Lou", "categorie": "lutin"}]', encoding="utf-8")
        try:
            pr.lire_liste(d / "x.json")                               # catégorie inconnue : refusée
        except ValueError:
            pass
        else:
            raise AssertionError("une catégorie inconnue ne doit pas passer en production")


def test_listes_d_exemple():
    """Les deux listes fournies (CSV et JSON) se lisent, avec 30 hommes et 30 femmes, et donnent les mêmes invités."""
    import production as pr
    csv_ = pr.lire_liste(mp.DOSSIER / "prenoms_exemple.csv")
    json_ = pr.lire_liste(mp.DOSSIER / "prenoms_exemple.json")
    assert csv_ == json_ and len(csv_) == 60
    assert sum(g == "hommes" for _, g in csv_) == 30 and sum(g == "femmes" for _, g in csv_) == 30


def test_generation_complete():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        rapport = mp.generer([("Joséphine", 2), ("Ève★", 1), ("Noémie", 1)], CFG, d, apercus=False, silencieux=True)
        assert len(rapport) == 3
        assert "ERREUR" in rapport[1]["alertes"] and "★" in rapport[1]["alertes"]     # caractère absent : signalé
        assert "ERREUR" not in rapport[0]["alertes"] and "ERREUR" not in rapport[2]["alertes"]  # le lot continue
        attendus = {"socle.stl", "J_josephine_lettre.stl", "J_josephine_prenom.stl", "N_noemie_lettre.stl",
                    "N_noemie_prenom.stl", "calibration_mortaises.stl", "calibration_tenon.stl",
                    "calibration_poches.stl", "calibration_prenom.stl"}
        if CFG.socle_decor == "plaquette":                              # la plaquette du socle, en trois couleurs
            attendus |= {"plaquette_fond.stl", "plaquette_texte.stl", "plaquette_cadre.stl"}
        assert {f.name for f in (d / "stl").iterdir()} == attendus
        for f in (d / "stl").iterdir():                                    # STL binaires bien formés et fermés
            donnees = f.read_bytes()
            (n,) = struct.unpack("<I", donnees[80:84])
            assert n > 10 and len(donnees) == 84 + 50 * n, f.name
            assert _aretes_ouvertes(donnees) == 0, f"{f.name} : maillage non fermé"
        lignes = (d / "rapport.csv").read_text(encoding="utf-8-sig").splitlines()
        assert lignes[0].startswith("prenom;quantite;initiales") and len(lignes) == 4


# --- Bambu Studio (sautés si Bambu Studio n'est pas installé) -----------------
def _bambu_present() -> bool:
    import bambu
    try:
        bambu.trouver_exe(CFG)
        return True
    except FileNotFoundError:
        print("         (Bambu Studio absent : test sauté)")
        return False


def test_profils_bambu_aplatis():
    """La ligne de commande ne remonte pas la cascade des profils : on doit lui donner des profils complets."""
    if not _bambu_present():
        return
    import bambu
    exe = bambu.trouver_exe(CFG)
    imp = bambu.profil_complet(exe, "machine", CFG.bambu_imprimante)
    fil = bambu.profil_complet(exe, "filament", CFG.bambu_filament)
    proc = bambu.profil_complet(exe, "process", CFG.bambu_process)
    for p in (imp, fil, proc):
        assert "inherits" not in p
    assert imp["printer_model"] == "Bambu Lab A1"
    assert float(fil["filament_density"][0]) > 1.0                      # sinon Bambu Studio annonce 0 g
    assert "outer_wall_speed" in proc                                   # sinon les temps sont faux


def test_plateau_bambu():
    """Un vrai passage dans Bambu Studio : import sans réparation, tranchage, grammes non nuls."""
    if not _bambu_present():
        return
    import bambu
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        mp.ecrire_stl(mp.solides_calibration(CFG)["calibration_tenon"], d / "tenon.stl")
        res = bambu.plateau([d / "tenon.stl"], d / "essai.3mf", CFG, trancher=True)
        assert Path(res["fichier"]).exists()
        assert sum(res["reparations"].values()) == 0, res["reparations"]
        assert res["grammes"] > 0 and res["minutes"] > 0
        assert abs(res["objets"][0]["hauteur"] - CFG.epaisseur_lettre) < 0.01   # posé à plat, pas réorienté


def _aire2d(v: np.ndarray) -> np.ndarray:
    """Double de l'aire signée de chaque triangle vu de dessus."""
    a, b, c = v[:, 0, :2], v[:, 1, :2], v[:, 2, :2]
    return (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])


def test_rangement_production():
    """Rangement des plateaux : aucune pièce ne se touche (écart ≥ production_espace à la grille près), toutes dans
    la zone imprimable, et pas plus de plateaux que nécessaire."""
    import production as pr
    cfg = replace(CFG, production_essais=2)
    lettre = mp.solide_lettre(mp.construire("Gaspard", cfg), cfg)
    tri = mp.triangles_propres(lettre).astype(np.float64)
    pieces = [pr.preparer(pr.Piece(f"G{i}", f"G{i}", tri), cfg, "test:G") for i in range(14)]
    plateaux = pr.ranger(pieces, cfg)
    assert sum(len(p.poses) for p in plateaux) == 14
    assert len(plateaux) <= 2, len(plateaux)                     # un G fait ~64 × 79 mm : 9 à 12 par plateau
    g, demi = cfg.production_grille, cfg.production_espace / 2
    for p in plateaux:
        contours = []
        for piece, r, x, y in p.poses:
            v = pr.tourner_xy(tri, r)
            dx, dy = x - v[..., 0].min(), y - v[..., 1].min()
            pts = unary_union([box(0, 0, 0, 0)] + [Polygon(t[:, :2] + [dx, dy])
                                                   for t in v[np.abs(_aire2d(v)) > 1e-9]])
            x0, y0, x1, y1 = pts.bounds
            assert x0 >= cfg.production_marge - g and y0 >= cfg.production_marge - g
            assert x1 <= pr.PLATEAU - cfg.production_marge + g and y1 <= pr.PLATEAU - cfg.production_marge + g
            contours.append(pts)
        for i in range(len(contours)):
            for j in range(i):
                assert contours[i].distance(contours[j]) >= 2 * demi - 1.5 * g, (i, j, contours[i].distance(contours[j]))


def test_tenon_epaule():
    """Sous une lettre ronde, plus de fente en V aux coins du tenon. Sur toute la largeur du tenon, le
    premier millimètre au-dessus du socle est plein (il ne l'était pas avant) ; le trou des D et O reste ouvert."""
    w = CFG.tenon_largeur / 2
    haut = box(-w + 0.02, 0.02, w - 0.02, 1.0)
    for prenom in ("Daphné", "Octave", "Simon", "Clément", "Gaëlle", "Héloïse"):
        apres = mp.construire(prenom, CFG).lettre
        assert apres.intersection(haut).area >= haut.area * 0.999, (prenom, apres.intersection(haut).area / haut.area)
        avant = mp.construire(prenom, replace(CFG, tenon_epaule=False)).lettre
        assert len(apres.interiors) == len(avant.interiors), prenom
        if prenom == "Octave":
            assert avant.intersection(haut).area < haut.area * 0.99      # le test voit bien la fente d'avant


def test_contour_maillage():
    """Silhouette d'une majuscule vue de dessus (pour sparrow) : même aire que la lettre posée à plat (le dessus
    de la pièce), à 1 % près, et un seul contour sans trou."""
    import production as pr
    pc = mp.construire("Aloïs", CFG)
    m = mp.solide_lettre(pc, CFG).to_mesh()
    tri = np.asarray(m.vert_properties)[:, :3][np.asarray(m.tri_verts)]
    c = Polygon(pr.contour_maillage(tri))
    attendu = Polygon(pc.lettre.exterior) if pc.lettre.geom_type == "Polygon" else max(pc.lettre.geoms, key=lambda g: g.area)
    attendu = Polygon(attendu.exterior)
    assert c.is_valid and abs(c.area - attendu.area) / attendu.area < 0.01, (c.area, attendu.area)


def test_suivi_partiel():
    """Production partielle : les plateaux de la famille refaite remplacent les anciens (le plateau 3 disparu s'en
    va), les autres familles et ce qui a été rempli à la main restent, l'invité reçoit son nouveau plateau."""
    import production as pr
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        base = dict(dossier="x", couleur="c", pieces=1, duree="", grammes="", contenu="", etat="", imprime_le="", remarques="")
        def ecrire(nom, lignes):                 # fichier de départ tel que rempli à la main
            with open(d / nom, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(lignes[0]), delimiter=";")
                w.writeheader()
                w.writerows(lignes)
        ecrire("SUIVI_PLATEAUX.csv", [dict(base, plateau="socles_plateau_01", etat="imprimé"),
                                      dict(base, plateau="lettres_femmes_plateau_01", remarques="à voir"),
                                      dict(base, plateau="lettres_femmes_plateau_03")])
        ecrire("SUIVI_INVITES.csv", [dict(invite="Agathe", groupe="femmes", plateau_lettre="lettres_femmes_plateau_03",
                                          plateau_prenom="prenoms_plateau_02", lettre_ok="", prenom_ok="oui", assemble="")])
        pr.mettre_a_jour_suivi(d, [dict(base, plateau="lettres_femmes_plateau_01", pieces=13)],
                               {"Agathe": {"lettres": "lettres_femmes_plateau_01"}}, ["lettres_femmes"])
        pl = pr.lire_suivi(d / "SUIVI_PLATEAUX.csv", "plateau")
        assert list(pl) == ["socles_plateau_01", "lettres_femmes_plateau_01"], list(pl)
        assert pl["socles_plateau_01"]["etat"] == "imprimé" and pl["lettres_femmes_plateau_01"]["remarques"] == "à voir"
        assert pl["lettres_femmes_plateau_01"]["pieces"] == "13"
        inv = pr.lire_suivi(d / "SUIVI_INVITES.csv", "invite")["Agathe"]
        assert inv["plateau_lettre"] == "lettres_femmes_plateau_01" and inv["plateau_prenom"] == "prenoms_plateau_02"
        assert inv["prenom_ok"] == "oui"


def test_rangement_sparrow():
    """Rangement sparrow des prénoms : rotation libre, tous posés, dans la zone imprimable, écart ≥ 1 mm entre
    prénoms (contours exacts) et la place de la tour de purge laissée libre."""
    import production as pr
    try:
        import spyrrow  # noqa: F401
    except ImportError:
        print("    (spyrrow absent : test sauté)")
        return
    cfg = replace(CFG, production_sparrow_secondes=4)
    pieces = []
    for prenom in ("Joséphine", "Aloïs", "Gaspard", "Simon", "Héloïse", "Clément"):
        pc = mp.construire(prenom, cfg)
        for k in range(2):
            pieces.append(pr.Piece(f"{prenom} {k}", f"{prenom} {k}", None, contour=pr.contour_prenom(pc),
                                   forme=prenom, surface=pc.nom.area))
    plateaux = pr.ranger_sparrow(pieces, cfg, tour=True)
    assert len(plateaux) == 1 and len(plateaux[0].poses) == 12 and plateaux[0].tour
    m, e = cfg.production_marge, cfg.production_espace_prenoms
    formes = []
    for piece, r, x, y in plateaux[0].poses:
        v = pr._tourner_contour(piece.contour, r)
        f = Polygon(v - v.min(axis=0) + (x, y))
        x0, y0, x1, y1 = f.bounds
        assert x0 >= m - 0.01 and y0 >= m - 0.01 and x1 <= pr.PLATEAU - m + 0.01 and y1 <= pr.PLATEAU - m + 0.01
        formes.append(f)
    formes.append(box(*plateaux[0].tour))
    for i in range(len(formes)):
        for j in range(i):
            assert formes[i].distance(formes[j]) >= e - 0.05, (i, j, formes[i].distance(formes[j]))


def test_tableau_de_bord_suivi():
    """Le tableau de bord écrit l'état et les notes dans SUIVI_PLATEAUX.csv sans perdre les autres colonnes,
    date l'impression, et refuse un état inconnu."""
    import csv
    import tableau_de_bord as tdb
    with tempfile.TemporaryDirectory() as d:
        cfg = replace(CFG, production_dossier=d)
        chemin = Path(d) / "SUIVI_PLATEAUX.csv"
        chemin.write_text("plateau;couleur;etat;imprime_le;remarques\nsocles_plateau_01;blanc;;;\n", encoding="utf-8-sig")
        tdb.enregistrer(cfg, "socles_plateau_01", {"etat": "imprimé", "remarques": "boîte 2 ; ok"})
        tdb.enregistrer(cfg, "test_A_socle_plaquette", {"remarques": "rentre bien"})
        lignes = {l["plateau"]: l for l in csv.DictReader(open(chemin, encoding="utf-8-sig"), delimiter=";")}
        assert lignes["socles_plateau_01"]["couleur"] == "blanc"
        assert lignes["socles_plateau_01"]["etat"] == "imprimé" and lignes["socles_plateau_01"]["imprime_le"]
        assert lignes["socles_plateau_01"]["remarques"] == "boîte 2 ; ok"
        assert lignes["test_A_socle_plaquette"]["remarques"] == "rentre bien"
        try:
            tdb.enregistrer(cfg, "socles_plateau_01", {"etat": "n'importe quoi"})
            assert False, "état inconnu accepté"
        except ValueError:
            pass


def test_gabarit_socles():
    """Socles 70 × 35 à 1 mm d'écart et 2,5 mm du bord : 24 par plateau , sans chevauchement."""
    import production as pr
    places = pr.gabarit_rectangles(70, 35, 1.0, 2.5)
    assert len(places) == 24
    boites = [box(x, y, x + (70 if r == 0 else 35), y + (35 if r == 0 else 70)) for x, y, r in places]
    for i, b in enumerate(boites):
        assert b.bounds[0] >= 2.5 and b.bounds[1] >= 2.5 and b.bounds[2] <= 253.5 and b.bounds[3] <= 253.5
        assert all(b.distance(o) >= 1.0 - 1e-9 for o in boites[:i])


def test_ilots_tout_droit():
    """Héloïse : les deux points du ï descendent tout droit (côte à côte, aucun ne glisse vers le t) ;
    une majuscule détachée (T de Timothée) reste sur la ligne d'écriture au lieu de descendre."""
    vrai = mp.raccorder_ilots
    for nom, petit in (("Héloïse", True), ("Timothée", False)):
        avant, apres = [], []
        def espion(geom, *a, **k):
            k["ilots"] = apres
            avant.extend(sorted(mp.composantes(geom), key=lambda p: p.area, reverse=True)[1:])
            return vrai(geom, *a, **k)
        mp.raccorder_ilots = espion
        try:
            p = mp.construire(nom, CFG)
        finally:
            mp.raccorder_ilots = vrai
        assert p.nom.geom_type == "Polygon" and avant and len(avant) == len(apres)
        for g in apres:
            src = min(avant, key=lambda q: abs(q.area - g.area) + 0.01 * q.centroid.distance(g.centroid))
            dx, dy = g.centroid.x - src.centroid.x, g.centroid.y - src.centroid.y
            if src.area <= CFG.ilot_tout_droit_aire_max:
                assert abs(dx) < 1e-6 and dy < 0, (nom, dx, dy)          # point / accent : tout droit vers le bas
            else:
                assert abs(dy) < 1e-6, (nom, dx, dy)                     # majuscule : de côté, même hauteur



# --- interface visuelle (lettrine_app.py) -----------------------------------
def test_couverture_des_polices():
    """Un caractère absent de la police est signalé AVANT de construire (accents, symboles)."""
    assert mp.absents_de_la_police("Maëlys Héloïse - ♥", "Pacifico-Regular.ttf") == []
    assert mp.absents_de_la_police("Ève★★", "Pacifico-Regular.ttf") == ["★"]
    assert mp.absents_de_la_police("Gaëlle", "LeckerliOne-Regular.ttf") == []
    assert mp.absents_de_la_police("ł", "LeckerliOne-Regular.ttf") == ["ł"]          # une police sans ce caractère
    assert mp.caracteres_absents("Joséphine", CFG) == {}
    assert mp.caracteres_absents("Ève★", CFG) == {CFG.police_prenom: ["★"]}
    assert mp.caracteres_absents_socle(CFG) == {}
    assert mp.caracteres_absents_socle(replace(CFG, socle_ligne2="14 ★ 06")) == {CFG.police_ligne2: ["★"]}


def test_plaquettes_ovale_et_arrondie():
    """Formes ajoutées avec l'interface : contour d'un seul tenant, zone de texte dedans, poche dans la pente."""
    for modele in (8, 9, 10):
        contour, decor, (zl, zh) = mp.forme_plaquette(modele, 64.0, 23.0)
        assert contour.geom_type == "Polygon" and contour.is_valid
        assert contour.contains(box(-zl / 2, -zh / 2, zl / 2, zh / 2)), modele
        assert decor.is_empty == (modele != 10)
        cfg = replace(CFG, plaquette_modele=modele)
        cfg.verifier()
        s, alertes = mp.solide_socle(cfg)
        assert len(s.decompose()) == 1 and not alertes
        p = mp.solides_plaquette_relief(cfg, modele, 64.0, 23.0)
        assert p["texte"].volume() > 1
    try:
        replace(CFG, plaquette_modele=6).verifier()
        raise AssertionError("plaquette_modele 6 accepté")
    except ValueError:
        pass


def test_generer_progression_et_lisere():
    with tempfile.TemporaryDirectory() as d:
        vus = []
        def suivre(i, n, prenom):
            vus.append((i, n, prenom))
            return i < 1                                                  # arrêt avant le 2e prénom
        rapport = mp.generer([("Noé", 1), ("Lou", 1), ("Iris", 1)], CFG, Path(d), apercus=False, calibration=False,
                             silencieux=True, lisere=True, progression=suivre)
        assert [r["prenom"] for r in rapport] == ["Noé"] and vus[0] == (0, 3, "Noé") and len(vus) == 2
        noms = {f.name for f in (Path(d) / "stl").iterdir()}
        assert {"N_noe_lettre.stl", "N_noe_prenom.stl", "N_noe_lisere.stl"} <= noms and "L_lou_lettre.stl" not in noms


def test_interface_listes():
    import lettrine_app as la
    csv_ = "prenom;categorie;quantite\nJoséphine;femme;2\nGaspard;homme;\n".encode("utf-8-sig")
    assert la.lire_liste_texte("a.csv", csv_) == [dict(prenom="Joséphine", categorie="femme", quantite=2),
                                                  dict(prenom="Gaspard", categorie="homme", quantite=1)]
    assert [l["prenom"] for l in la.lire_liste_texte("b.txt", "Noé\n\n  Ana   Sofia \n".encode("cp1252"))] == \
        ["Noé", "Ana Sofia"]
    assert la.lire_liste_texte("c.json", '[{"prenom": "Lou", "categorie": "femme"}, "Simon"]'.encode()) == \
        [dict(prenom="Lou", categorie="femme", quantite=1), dict(prenom="Simon", categorie="", quantite=1)]
    assert [l["prenom"] for l in la.lire_liste_texte("d.tsv", b"prenom\tcategorie\nIris\tfemme\n")] == ["Iris"]
    for nom, contenu in (("e.xlsx", b"PK"), ("f.json", b"[oups")):
        try:
            la.lire_liste_texte(nom, contenu)
            raise AssertionError(f"{nom} accepté")
        except ValueError:
            pass
    assert la.groupe("Garçon") == "hommes" and la.groupe("fille") == "femmes" and la.groupe("") == "tous"
    assert la.groupe("Filles") == "femmes" and la.groupe("F") == "femmes" and la.groupe("boy") == "hommes"
    assert la.groupe("table 3") == "tous"


def test_listes_pieges():
    """B2 : les listes réelles d'un utilisateur (Excel, Bloc-notes, anglais) : en-têtes reconnus, UTF-16, .xlsx,
    message clair pour les formats non pris en charge, diagnostic des listes absurdes."""
    import lettrine_app as la
    noms = lambda nom, brut: [l["prenom"] for l in la.lire_liste_texte(nom, brut)]          # noqa: E731
    assert noms("a.csv", "\ufeffPrénoms\r\nZoé\r\nHugo\r\n".encode("utf-8")) == ["Zoé", "Hugo"]
    assert noms("b.csv", b"First name,Last name,Table\r\nEmily,Smith,0\r\nZo\xc3\xab,Smith,4\r\n") == ["Emily", "Zoë"]
    assert noms("c.csv", "Nom;Prénom;Table\r\nMartin;  Zoé ;1\r\n".encode("cp1252")) == ["Zoé"]
    assert noms("d.csv", b"Name;Qty\nLou;2\n") == ["Lou"]
    l = la.lire_liste_texte("e.csv", "Invités;Quantité;Catégorie\nZoé;3;Femmes\nHugo;;H\n".encode("utf-8"))
    assert l == [dict(prenom="Zoé", categorie="Femmes", quantite=3), dict(prenom="Hugo", categorie="H", quantite=1)]
    assert [la.groupe(x["categorie"]) for x in l] == ["femmes", "hommes"]
    unicode_ = "Prénom\r\nZoé\r\nNguyễn\r\n".encode("utf-16")                           # Excel « Texte Unicode »
    assert noms("f.txt", unicode_) == ["Zoé", "Nguyễn"]
    assert noms("g.txt", "Zoé\nHugo\n".encode("utf-16-le")) == ["Zoé", "Hugo"]            # sans BOM
    assert noms("h.txt", "Zo\u200bé\n\x00\n".encode("utf-8")) == ["Zoé"]                  # invisibles retirés
    import openpyxl
    with tempfile.TemporaryDirectory() as d:
        classeur = openpyxl.Workbook()
        f = classeur.active
        for rang in (["Nom", "Prénom", "Nombre d'exemplaires"], ["Martin", "Zoé", 2], ["Dupont", "Hugo", None], []):
            f.append(rang)
        classeur.save(Path(d) / "invites.xlsx")
        brut = (Path(d) / "invites.xlsx").read_bytes()
    assert la.lire_liste_texte("invites.xlsx", brut) == [dict(prenom="Zoé", categorie="", quantite=2),
                                                         dict(prenom="Hugo", categorie="", quantite=1)]
    for nom, brut in (("faux.xlsx", b"PK\x03\x04fake"), ("vieux.xls", b"\xd0\xcf"), ("x.docx", b"PK")):
        try:
            la.lire_liste_texte(nom, brut)
            raise AssertionError(f"{nom} accepté")
        except ValueError as e:
            assert "CSV UTF-8" in str(e) and nom in str(e), e
    assert la.diagnostic_liste([dict(prenom=str(i)) for i in range(10)]) == ["chiffres"]
    assert la.diagnostic_liste([dict(prenom="\ufffd\ufffd")] * 5) == ["illisible"]
    assert la.diagnostic_liste([dict(prenom="Zoé")]) == [] and la.diagnostic_liste([]) == ["vide"]


def test_interface_traductions():
    """Chaque texte existe en français ET en anglais, et chaque clé utilisée par la page existe."""
    import json
    import re
    textes = json.loads((mp.DOSSIER / "interface" / "textes.json").read_text(encoding="utf-8"))
    fr, en = textes["fr"], textes["en"]
    assert set(fr) == set(en), f"clés manquantes : {sorted(set(fr) ^ set(en))}"
    assert all(str(v).strip() for v in list(fr.values()) + list(en.values()))
    page = (mp.DOSSIER / "interface" / "index.html").read_text(encoding="utf-8")
    js = (mp.DOSSIER / "interface" / "app.js").read_text(encoding="utf-8")
    utilisees = set(re.findall(r'data-t(?:-placeholder)?="([\w.]+)"', page)) | set(re.findall(r'\bt\("([\w.]+)"[,)]', js))
    assert utilisees and not utilisees - set(fr), f"clés absentes de textes.json : {sorted(utilisees - set(fr))}"
    for motif, _ in textes["alertes_en"]:                               # les motifs sont valides (même syntaxe en JS)
        re.compile(motif)
    # les alertes que le générateur produit vraiment sont toutes traduites
    alertes = mp.construire("Jacques-Antoine", CFG).alertes + ["prénom long : réduit à 58 % de la taille normale",
                                                               "peu de surface d'accroche (41 mm²) : colle conseillée"]
    import lettrine_app as la                                            # et celles, reformulées, de l'interface
    for prenom in ("Maud-Ange", "Paul Martin"):
        alertes += [x["texte"] if isinstance(x, dict) else x
                    for x in la.alertes_humaines(prenom, mp.construire(prenom, CFG), CFG)]
    alertes += [x["texte"] for x in la.alertes_socle(replace(CFG, socle_ligne1="Mariage de Zoé & Hugo — 12.09.2026"))]
    alertes.append("le prénom descend jusqu'au pied de la lettre : monte le réglage prenom_position_y")
    for a in alertes:
        assert any(re.search(m, a) for m, _ in textes["alertes_en"]), a
    for cle, options in (("socle_decor", ["plaquette", "gravure"]), ("prenom_casse", ["tel_quel", "minuscule"]),
                         ("production_prenoms", ["lisere", "uni", "groupes"])):
        assert all(f"opt.{cle}.{o}" in fr for o in options)
    assert all(f"opt.plaquette_modele.{n}" in fr for n in mp.MODELES_PLAQUETTE)


def test_interface_reglages_toml():
    """Enregistrer garde config.toml tel quel (commentaires compris) ; seules les valeurs changées bougent."""
    import lettrine_app as la
    original = la.CONFIG.read_text(encoding="utf-8")
    assert la.texte_toml(mp.Config()) == original
    cfg = replace(CFG, hauteur_lettre=70.0, socle_ligne1="Camille\n& Antoine", plaquette_modele=9,
                  couleurs={**CFG.couleurs, "socle": "ivoire #FFFFF0"})
    texte = la.texte_toml(cfg)
    assert texte.count("\n") == original.count("\n")
    assert "hauteur_lettre = 70.0                 # hauteur d'une capitale" in texte
    assert la.config_texte(texte) == cfg
    with tempfile.TemporaryDirectory() as d:
        cible = la.enregistrer_toml(cfg, Path(d) / "mes_reglages.toml")
        assert mp.charger_config(cible) == cfg
    c = la.config_depuis({"hauteur_lettre": 70, "tenon_epaule": "false", "jeu_poche": "0,14", "graisse_lettre": 700.0})
    assert c.hauteur_lettre == 70.0 and isinstance(c.hauteur_lettre, float) and c.tenon_epaule is False
    assert c.jeu_poche == 0.14 and c.graisse_lettre == 700
    for mauvais in ({"jeu_poche": 1.2}, {"hauteur_lettre": "abc"}, {"inconnu": 1}, {"plaquette_modele": 6}):
        try:
            la.config_depuis(mauvais)
            raise AssertionError(f"accepté : {mauvais}")
        except ValueError as e:
            assert "Configuration invalide" in str(e)


def test_reglages_rouverts_apres_bloc_notes():
    """B1 : « Enregistrer sous » puis « Ouvrir des réglages » (le texte arrive de la page avec ses \\r\\n), et un
    .toml retouché au Bloc-notes (CRLF, BOM, \\r seuls) : tout se relit. Les .toml écrits n'ont que des \\n."""
    import lettrine_app as la
    cfg = replace(CFG, hauteur_lettre=71.0, socle_ligne1="Zoé\n& Hugo")
    with tempfile.TemporaryDirectory() as d:
        cible = la.enregistrer_toml(cfg, Path(d) / "mariage.toml")
        brut = cible.read_bytes()
        assert b"\r" not in brut
        texte_page = brut.decode("utf-8").replace("\n", "\r\n")          # ce que FileReader rend d'un fichier CRLF
        assert la.config_texte(texte_page) == cfg
        assert la.config_texte(texte_page.replace("\r\n", "\r\r\n")) == cfg   # passé deux fois en mode texte
        for variante in (b"\xef\xbb\xbf" + brut.replace(b"\n", b"\r\n"),      # Bloc-notes : BOM + CRLF
                         brut.replace(b"\n", b"\r")):                        # vieux Mac : \r seuls
            f = Path(d) / "retouche.toml"
            f.write_bytes(variante)
            assert mp.charger_config(f) == cfg
            assert la.config_texte(variante.decode("utf-8-sig")) == cfg


def test_analyse_avec_doublon_se_termine():
    """G1 : avec « Zoé » deux fois, le compteur finit (total = prénoms différents)."""
    import time
    import lettrine_app as la
    an = la.Analyse()
    an.lancer(["Zoé", "Hugo", "Zoé"], CFG)
    for _ in range(300):
        if an.etat()["fait"] >= an.etat()["total"]:
            break
        time.sleep(0.05)
    e = an.etat()
    assert e["total"] == 2 and e["fait"] == 2 and set(e["resultats"]) == {"Zoé", "Hugo"}


def test_notice_en_anglais_et_3mf():
    """B3 : la notice suit la langue ; le .3mf d'un prénom = un objet à 2 pièces (prénom filament 1, liseré 2),
    la plaquette = un objet à 3 pièces ; une génération arrêtée le dit."""
    import zipfile
    import notice
    with tempfile.TemporaryDirectory() as d:
        racine = Path(d)
        invites = [dict(prenom="Iris", categorie="", quantite=1)]
        rapport = mp.generer([("Iris", 1)], CFG, racine, apercus=False, calibration=True, silencieux=True, lisere=True)
        n = notice.preparer_dossier(racine, rapport, invites, CFG, "en", arrete=True)
        texte = n.read_text(encoding="utf-8")
        assert "Your place cards are ready" in texte and "Generation stopped" in texte and 'lang="en"' in texte
        assert (racine / "1_BASES" / "socle.stl").exists() and (racine / "3_INITIALS_dore" / "I_iris_lettre.stl").exists()
        with zipfile.ZipFile(racine / "4_NAMES" / "I_iris_prenom.3mf") as z:
            reglages = z.read("Metadata/model_settings.config").decode()
        assert reglages.count("<object ") == 1 and reglages.count("<part ") == 2
        assert '<metadata key="extruder" value="2"/>' in reglages
        with zipfile.ZipFile(racine / "2_PLAQUES" / "plaquette.3mf") as z:
            assert z.read("Metadata/model_settings.config").decode().count("<part ") == 3


def test_alertes_pour_humains():
    """G3 à G6 : texte du socle trop petit, initiales très réduites, prénom en deux mots : dit simplement, avec
    une correction en un clic ; plus de nom de réglage interne dans le texte des alertes du prénom."""
    import lettrine_app as la
    long_ = replace(CFG, socle_ligne1="Mariage de Zoé & Hugo — 12.09.2026", socle_ligne2="")
    a = la.alertes_socle(long_)
    assert a and "trop petit" in a[0]["texte"] and a[0]["actions"] == [dict(couper="Mariage de Zoé & Hugo — 12.09.2026")]
    # avec une deuxième ligne, couper ferait trois lignes encore trop petites : pas de bouton trompeur
    a = la.alertes_socle(replace(long_, socle_ligne2="12 ♥ 09 ♥ 2026"))
    assert a and all(x["actions"] == [] for x in a)
    assert la.alertes_socle(CFG) == []
    p = mp.construire("Maud-Ange", CFG)
    al = la.alertes_humaines("Maud-Ange", p, CFG)
    petit = [x for x in al if isinstance(x, dict) and "plus petit" in x["texte"]]
    assert petit and petit[0]["actions"] == [dict(reglage="initiales_tiret", valeur="premiere"),
                                                dict(reglage="lettre_tient_sur_socle", valeur=False)]
    assert mp.initiales("Maud-Ange", replace(CFG, initiales_tiret="premiere")) == "M"
    deux = [x for x in la.alertes_humaines("Paul Martin", mp.construire("Paul Martin", CFG), CFG)
            if isinstance(x, dict) and x["texte"].startswith("2 mots")]
    assert deux and deux[0]["actions"] == [dict(prenom="Paul-Martin"), dict(prenom="Paul")]
    r = la.analyser_prenom("Anne Sophie", CFG)
    assert r["etat"] == "remarques"


def _serveur_de_test():
    import socket
    import threading
    import lettrine_app as la
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    donnees = Path(tempfile.mkdtemp(prefix="lettrine_test_"))       # jamais le vrai %APPDATA%\Lettrine
    srv = la.serveur(la.Application(None, donnees=donnees), port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def _appel(port: int, route: str, donnees=None):
    import json
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{port}{route}", headers={"Content-Type": "application/json"},
                                 data=None if donnees is None else json.dumps(donnees).encode("utf-8"))
    def lire(brut: bytes):
        try:
            return json.loads(brut or b"{}")
        except ValueError:                                                # fichiers servis (JS, 404 en texte)
            return brut
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, lire(r.read())
    except urllib.error.HTTPError as e:
        return e.code, lire(e.read())


def test_interface_serveur():
    """L'API du serveur local : démarrage, aperçu (maillages valides), réglage refusé, réglages, liste, polices."""
    import base64
    srv, port = _serveur_de_test()
    try:
        code, d = _appel(port, "/api/demarrage")
        assert code == 200 and len(d["schema"]) == len(mp.Config.__dataclass_fields__)
        assert d["reglages"] == d["origine"] and len(d["polices"]) >= 18 and "7" in d["plaquettes"]
        code, a = _appel(port, "/api/apercu", {"prenom": "Joséphine", "categorie": "femme", "reglages": d["reglages"]})
        assert code == 200 and a["initiales"] == "J" and not a["problemes"] and not a["absents"]
        noms = {(p["nom"], p["vue"]) for p in a["pieces"]}
        assert {("socle", "assemble"), ("lettre", "assemble"), ("prenom", "assemble"), ("lisere", "assemble"),
                ("plaquette_fond", "assemble"), ("lettre", "plat"), ("prenom", "plat")} <= noms
        for p in a["pieces"]:                                             # maillages lisibles et fermés
            v = np.frombuffer(base64.b64decode(p["maillage"]["sommets"]), dtype="<f4").reshape(-1, 3)
            t = np.frombuffer(base64.b64decode(p["maillage"]["triangles"]), dtype="<u4").reshape(-1, 3)
            assert len(t) == p["maillage"]["nb"] > 10 and t.max() < len(v) and np.isfinite(v).all()
            aretes = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
            _, n = np.unique(aretes, axis=0, return_counts=True)
            assert (n == 2).all(), p["nom"]
        plat = [p for p in a["pieces"] if p["vue"] == "plat"]
        for p in plat:                                                     # tout tient sur le plateau, posé à z = 0
            v = np.frombuffer(base64.b64decode(p["maillage"]["sommets"]), dtype="<f4").reshape(-1, 3)
            assert v[:, :2].min() >= 0 and v[:, :2].max() <= 256 and v[:, 2].min() > -1e-3
        code, e = _appel(port, "/api/apercu", {"prenom": "Joséphine", "reglages": {**d["reglages"], "jeu_poche": 2}})
        assert code == 400 and "jeu_poche" in e["erreur"]
        code, e = _appel(port, "/api/apercu", {"prenom": "Ève★", "reglages": d["reglages"]})
        assert code == 200 and e["absents"] == {CFG.police_prenom: ["★"]} and not e["pieces"]
        code, l = _appel(port, "/api/liste", {"nom": "x.txt", "donnees": base64.b64encode("Lou\nNoé\n".encode()).decode()})
        assert code == 200 and [x["prenom"] for x in l["liste"]] == ["Lou", "Noé"]
        code, x = _appel(port, "/api/exemple", {})
        assert code == 200 and len(x["liste"]) == 60
        with tempfile.TemporaryDirectory() as dossier:
            cible = str(Path(dossier) / "r.toml")
            code, r = _appel(port, "/api/reglages/enregistrer", {"reglages": {**d["reglages"], "hauteur_lettre": 72.0},
                                                                  "chemin": cible})
            assert code == 200 and mp.charger_config(Path(cible)).hauteur_lettre == 72.0
            code, r = _appel(port, "/api/reglages/lire", {"texte": Path(cible).read_text(encoding="utf-8")})
            assert code == 200 and r["reglages"]["hauteur_lettre"] == 72.0
        code, r = _appel(port, "/api/reglages/lire", {"texte": "[x]\njeu_poche = 3\n"})
        assert code == 400
        avant = sorted(p.name for p in (mp.DOSSIER / "fonts").iterdir())
        code, r = _appel(port, "/api/police", {"nom": "faux.ttf", "donnees": base64.b64encode(b"pas une police").decode()})
        assert code == 400
        meme = (mp.DOSSIER / "fonts" / "Cookie-Regular.ttf").read_bytes()  # même fichier : pas de doublon
        code, r = _appel(port, "/api/police", {"nom": "Cookie-Regular.ttf", "donnees": base64.b64encode(meme).decode()})
        assert code == 200 and r["fichier"] == "Cookie-Regular.ttf"
        assert sorted(p.name for p in (mp.DOSSIER / "fonts").iterdir()) == avant
        code, _ = _appel(port, "/../config.toml")
        assert code == 404
        code, _ = _appel(port, "/vendor/three/three.module.min.js")
        assert code == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_interface_analyse_et_generation():
    """Les pastilles de la liste (analyse en tâche de fond) et « Tout générer » dans un dossier."""
    import time
    import lettrine_app as la
    an = la.Analyse()
    an.lancer(["Joséphine", "Jacques-Antoine", "Ève★"], CFG)
    for _ in range(300):
        if an.etat()["fait"] == 3:
            break
        time.sleep(0.05)
    r = an.etat()["resultats"]
    assert r["Joséphine"]["etat"] == "ok" and r["Jacques-Antoine"]["etat"] == "remarques" and r["Ève★"]["etat"] == "erreur"
    assert la.alerte_lettres_detachees("Héloïse", CFG, 4) == [] and la.alerte_lettres_detachees("Simon", CFG, 6)
    with tempfile.TemporaryDirectory() as d:
        g = la.Generation()
        g.lancer([dict(prenom="Lou", categorie="femme", quantite=2), dict(prenom="Noé", categorie="homme")],
                 replace(CFG, socle_decor="gravure"), Path(d), plateaux=False, ouvrir=False)
        for _ in range(1200):
            if g.etat["fini"]:
                break
            time.sleep(0.1)
        assert g.etat["fini"] and not g.etat["erreur"], g.etat
        racine = Path(d)
        # B3 : rangé par pièce et par couleur, plus de dossier stl en vrac, une notice à la racine
        assert not (racine / "stl").exists()
        assert (racine / "1_SOCLES" / "socle.stl").exists() and not (racine / "2_PLAQUETTES").exists()
        assert (racine / "3_INITIALES_rose-pale" / "L_lou_lettre.stl").exists()
        assert (racine / "3_INITIALES_vert-sauge" / "N_noe_lettre.stl").exists()
        assert (racine / "4_PRENOMS" / "L_lou_prenom.3mf").exists()
        assert (racine / "4_PRENOMS" / "pieces_separees" / "L_lou_lisere.stl").exists()
        assert len(list((racine / "0_ESSAI_a_imprimer_en_premier").glob("*_marque-place_complet.3mf"))) == 1
        notice = (racine / "A_LIRE_EN_PREMIER.html").read_text(encoding="utf-8")
        assert g.etat["notice"].endswith("A_LIRE_EN_PREMIER.html")
        for attendu in ("Lou", "Noé", "socle.stl", "3 × le même fichier", "Assembler", "apercus/notice/eclate.png",
                        "reglages_utilises.toml"):
            assert attendu in notice, attendu
        for interdit in ("python production.py", "icône", "production_remplissage"):
            assert interdit not in notice
        assert (racine / "apercus" / "notice" / "monte.png").exists()
        assert mp.charger_config(racine / "reglages_utilises.toml").socle_decor == "gravure"
        assert (racine / "liste.csv").read_text(encoding="utf-8-sig").splitlines()[1] == "Lou;femme;2"


def test_notice_remarques_sans_noms_internes():
    """Les remarques du mode d'emploi parlent comme l'interface : pas de prenom_position_y, traduites en anglais."""
    import notice
    fr = notice.lisible("le prénom descend jusqu'à la plinthe : remonter prenom_position_y")
    assert "prenom_position_y" not in fr and "« Hauteur du prénom" in fr
    en = notice.lisible("prénom long : réduit à 73 % de la taille normale", "en")
    assert en.startswith("long name") and "73" in en


def test_prenom_ne_touche_jamais_le_socle():
    """Une queue de g ou de y sous des initiales réduites touchait le socle : prénom refusé à la génération."""
    for mode in ("si_besoin", "lettre", "pleine"):
        cfg = mp.Config(plinthe_mode=mode)
        socle = mp.solide_socle(cfg)[0]
        for prenom in ("Maud-Ange", "Pierre-Guy", "Peggy"):
            p = mp.construire(prenom, cfg)
            assert p.nom.bounds[1] >= 0.29, (mode, prenom)
            assert mp.controler(p, cfg, socle) == [], (mode, prenom)


def test_lettre_entiere():
    """Case décochée : l'initiale large garde sa taille. Boucle d'un J manuscrit : posée sur le socle, pas coupée."""
    large = replace(CFG, police_lettre="Parisienne-Regular.ttf")
    assert mp.construire("Yseult", large).infos["reduction_lettre"] < 0.9
    libre = replace(large, lettre_tient_sur_socle=False)
    p = mp.construire("Yseult", libre)
    assert p.infos["reduction_lettre"] == 1.0
    assert mp.controler(p, libre, mp.solide_socle(libre)[0]) == []
    for prenom in ("Joachim", "Gaspard", "Yseult"):
        cfg = replace(CFG, police_lettre="LeckerliOne-Regular.ttf")
        entiere, coupee = (mp.construire(prenom, replace(cfg, lettre_queue_entiere=v)) for v in (True, False))
        assert entiere.lettre_seule.bounds[3] > coupee.lettre_seule.bounds[3] + 0.2 * cfg.hauteur_lettre, prenom
        assert mp.controler(entiere, cfg, mp.solide_socle(cfg)[0]) == [], prenom
    # la police par défaut ne change pas, même le Q (sa petite queue plonge toujours)
    for prenom in ("Quentin", "Joachim", "Gaspard"):
        a, b = (mp.construire(prenom, replace(CFG, lettre_queue_entiere=v)) for v in (True, False))
        assert a.lettre.equals(b.lettre), prenom


if __name__ == "__main__":
    tests =[(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    echecs = 0
    for nom, f in tests:
        try:
            f()
            print(f"  ok     {nom}")
        except Exception as e:                                             # noqa: BLE001
            echecs += 1
            print(f"  ÉCHEC  {nom} : {type(e).__name__} : {e}")
    print(f"\n{len(tests) - echecs}/{len(tests)} tests réussis")
    sys.exit(1 if echecs else 0)
