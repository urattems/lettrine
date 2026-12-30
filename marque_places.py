#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lettrine — générateur de marque-places imprimés en 3D
=====================================================

Pour chaque invité, à partir d'un simple CSV de prénoms, le script produit :

  * <INITIALES>_<prenom>_lettre.stl  : la grosse initiale, sa plinthe et son
    tenon, avec une poche creusée à 30 % d'épaisseur pour recevoir le prénom.
  * <INITIALES>_<prenom>_prenom.stl  : le prénom en écriture manuscrite, en UNE
    seule pièce (points des i, accents et tirets raccordés automatiquement).

Et une seule fois pour tout le monde :

  * socle.stl               : le socle « pupitre » (mortaise + gravure).
  * calibration_*.stl       : les pièces de test pour choisir le jeu d'emboîtement.
  * rapport.csv             : mesures et alertes pour chaque invité.

Tout se règle dans config.toml (aucune valeur n'est à modifier dans ce fichier).

Carte du fichier (les sections sont numérotées plus bas)
---------------------------------------------------------
   1. Config            tous les réglages, leurs valeurs par défaut, les garde-fous
   2. Police            texte -> contours en mm (HarfBuzz : ligatures et liaisons manuscrites)
   3. Outils 2D         shapely pour dessiner/mesurer, manifold pour passer en 3D
   4. Îlots             rendre un prénom d'un seul tenant (points des i, accents, tirets)
   5. Initiales, noms   « Jacques-Antoine » -> J-C -> J-A_jacques-antoine
   6. construire()      LE CŒUR : toutes les formes 2D d'un invité + mesures + alertes
   7. Solides 3D        lettre, prénom, socle, assemblage virtuel, pièces de calibration
   8. controler()       ce qui est vérifié avant d'écrire un fichier
   9. Fichiers          STL binaire, lecture du CSV
  10. generer(), main() la boucle sur les invités et la ligne de commande

Le principe en une phrase : tout est dessiné en 2D (c'est là que se jouent le jeu
d'emboîtement, les raccords et les mesures), puis simplement extrudé en 3D.

Deux repères à connaître
------------------------
  * Repère d'assemblage (2D, objets Piece) : x = 0 au centre du tenon, y = 0 sur le
    dessus du socle. La lettre monte vers y > 0, le tenon descend vers y < 0.
  * Repère d'impression (3D, fichiers STL) : la pièce est couchée, z = 0 sur le plateau.
    Lettre : poche ouverte vers le haut. Prénom : la face posée sur le plateau est celle
    qui entre dans la poche. Socle : posé sur son fond, face avant en y = 0.

La logique complète, les choix et les pièges déjà rencontrés : docs/ARCHITECTURE.md

Utilisation :
    python marque_places.py prenoms_exemple.csv
    python marque_places.py prenoms_exemple.json --config config.toml --sortie sortie
    python marque_places.py --prenom "Jacques-Antoine" --prenom "Gaspard"
"""
from __future__ import annotations

import argparse
import csv
import math
import re
import struct
import sys
import time
import unicodedata
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

import numpy as np
import uharfbuzz as hb
from manifold3d import CrossSection, FillRule, Manifold
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import nearest_points, unary_union
from shapely.validation import make_valid

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

DOSSIER = Path(__file__).resolve().parent
# Plage acceptée pour un jeu d'emboîtement (mm par côté). Au-delà, c'est presque sûrement une faute de frappe
# (0.1 tapé 1, ou un pourcentage) : mieux vaut refuser que générer 100 pièces qui flottent.
JEU_MIN, JEU_MAX = 0.0, 0.5


# =============================================================================
# 1. CONFIGURATION — les valeurs par défaut ; config.toml les remplace
# =============================================================================
@dataclass
class Config:
    # --- Lettre (la grosse initiale) -----------------------------------------
    police_lettre: str = "Poppins-Bold.ttf"
    graisse_lettre: int = 0             # police variable uniquement (ex. 900), 0 = sans objet
    hauteur_lettre: float = 65.0        # hauteur d'une capitale, en mm
    largeur_lettre_max: float = 0.0     # au-delà (ex. « J-C »), la lettre est réduite ; 0 = largeur du socle ; < 0 = pas de limite
    lettre_tient_sur_socle: bool = True # True = une initiale plus large que largeur_lettre_max est réduite ; False = pleine taille
    lettre_queue_entiere: bool = True   # une queue ou une boucle sous la ligne (G, J, Y manuscrits) : la lettre est remontée
                                        # pour qu'elle se voie en entier ; False = elle est coupée par le socle
    epaisseur_lettre: float = 5.0
    ratio_poche: float = 0.30           # profondeur de la poche = 30 % de l'épaisseur
    recouvrement_initiales: float = 2.0 # de combien le tiret de « J-C » mord sur chaque lettre
    tiret_initiales: bool = True        # dessiner le tiret de « J-C » (il passe en partie derrière le prénom)
    tiret_largeur_ratio: float = 0.14   # écart entre les deux lettres = largeur visible du tiret / hauteur de lettre
    tiret_epaisseur_ratio: float = 0.11
    tiret_position: float = 0.42        # hauteur du tiret sur la lettre (0 = bas, 1 = haut)
    initiale_sans_accent: bool = True   # « Éloïse » -> E (sinon l'accent dépasse en hauteur)
    initiales_espace: str = "premiere"  # « Ana Sofia » -> "premiere" = M, "toutes" = M-C
    initiales_tiret: str = "toutes"     # « Maud-Ange » -> "toutes" = M-A, "premiere" = M (lettre pleine taille)
    descente_max_ratio: float = 0.015   # ce qui descend plus bas sous la ligne de base (queue du Q) plonge dans la plinthe

    # --- Plinthe et tenon (sous la lettre) -----------------------------------
    plinthe_hauteur: float = 3.0        # 0 = pas de plinthe (tenon directement sous la lettre)
    plinthe_enfoncement: float = 1.5    # la lettre s'enfonce d'autant dans la plinthe (bas des C, J, O...)
    plinthe_mode: str = "si_besoin"     # "lettre" = la barre suit la base de la lettre ; "pleine" = toute la largeur ;
                                        # "si_besoin" = pas de barre si la lettre touche le tenon (M, V, O...), sinon "lettre"
    plinthe_largeur_min: float = 30.0   # mode "pleine" seulement
    plinthe_contact_min: float = 10.0   # mode "si_besoin" : largeur d'appui de la lettre sur le tenon pour se passer de barre
    plinthe_sabot: float = 0.0          # mode "si_besoin" : hauteur d'un petit sabot large comme le tenon sous un pied
                                        # plus étroit que lui (pointe du M), pour cacher la mortaise ; 0 = aucun
    plinthe_jambe: str = "FP"           # mode "si_besoin" : lettres posées sur leur jambe verticale (tenon sous la jambe)
    tenon_largeur: float = 16.0
    tenon_longueur: float = 12.0
    tenon_biseau: float = 1.0           # coins coupés au bout du tenon, pour l'insertion
    tenon_epaule: bool = True           # sous une lettre ronde, la matière monte du tenon jusqu'à la
                                        # lettre sur toute sa largeur : plus de fente en V aux coins (point faible)

    # --- Prénom --------------------------------------------------------------
    police_prenom: str = "Pacifico-Regular.ttf"
    graisse_prenom: int = 0
    prenom_casse: str = "majuscule_initiale"   # "majuscule_initiale" (BASILE -> Basile), "tel_quel" ou "minuscule"
    prenom_taille_ratio: float = 0.42   # taille du corps du prénom / hauteur de la lettre
    prenom_largeur_max: float = 130.0   # au-delà, le prénom est réduit automatiquement
    prenom_debord_max: float = 16.6     # (+10 % sur un long prénom) débord max du prénom, de chaque côté du socle (ou de la lettre si plus large) ; 0 = pas de limite
    prenom_epaisseur: float = 3.0       # dont (poche) dans la lettre, le reste en relief
    prenom_position_y: float = 0.45     # hauteur du prénom sur la lettre (0 = bas, 1 = haut)
    prenom_decalage_x: float = 0.0
    prenom_col_min: float = 1.2         # largeur minimale d'une liaison entre lettres, en mm
    prenom_epaissir_max: float = 0.5    # épaississement automatique maximal pour y arriver
    recouvrement_min: float = 60.0      # surface prénom/lettre en dessous de laquelle on alerte (mm²)

    # --- Îlots (points des i, accents, tirets, capitales détachées) ----------
    ilot_mode: str = "deplacer"         # "deplacer" = glisse jusqu'au contact, "pont" = petite barre
    ilot_recouvrement: float = 0.8
    ilot_tout_droit: bool = True        # un point ou un accent qui a une lettre sous lui descend tout droit dessus
    ilot_tout_droit_aire_max: float = 60.0  # mm² : au-delà ce n'est pas un point/accent mais une majuscule détachée (T de Timothée)
    pont_largeur: float = 1.6

    # --- Emboîtements --------------------------------------------------------
    jeu_poche: float = 0.12             # jeu constant autour du prénom dans sa poche (calibration : 0,10 parfait sur « Oui »)
    jeu_mortaise: float = 0.12          # jeu constant autour du tenon dans la mortaise du socle (0,10 calibré, 0,12 pour un poil de marge)
    jeu_trous: float = 0.05             # jeu EN PLUS dans les boucles du prénom (e, a, o) : un trou imprimé rétrécit
    jeu_ilots: float = 0.05             # jeu EN PLUS autour des points des i et des accents (petites formes)
    pied_elephant: float = 0.2          # retrait des 2 premières couches du prénom
    pied_elephant_hauteur: float = 0.4

    # --- Socle pupitre -------------------------------------------------------
    socle_largeur: float = 70.0
    socle_profondeur: float = 35.0
    socle_hauteur_arriere: float = 20.0
    socle_hauteur_avant: float = 5.0
    socle_plat: float = 12.0            # profondeur du plat du dessus (là où est la mortaise)
    socle_arrondi: float = 1.0          # rayon d'arrondi de toutes les arêtes sauf le dessous ; 0 = non (congé avant gardé s'il est plus grand)
    socle_chanfrein_dessous: float = 1.0   # chanfrein à 45° du pourtour du dessous (avec socle_arrondi) ; 0 = arêtes vives
    socle_conge: float = 2.0           # rayon de l'arrondi entre la face avant et la pente (0 = arête vive)
    socle_ligne1: str = "Camille & Antoine"    # « \n » dans le texte = coupé en deux lignes
    police_ligne1: str = "Parisienne-Regular.ttf"
    graisse_ligne1: int = 0
    lettres_autre_police_ligne1: str = "J"  # lettres de la ligne 1 prises dans autre_police_ligne1 (le J de Parisienne ressemble à un G)
    autre_police_ligne1: str = "RougeScript-Regular.ttf"   # même hauteur de capitale ; "" = aucune
    epaississement_ligne1: float = 0.17 # épaissit tout le tracé pour la buse (trait ≥ 0,45 mm)
    socle_hauteur_ligne1: float = 7.7   # hauteur d'un H de la police, en mm
    socle_ligne2: str = "14 ♥ 06 ♥ 2025"     # chaque ♥ est un cœur plein dessiné par le code (pas la police)
    police_ligne2: str = "Playball-Regular.ttf"   # chiffres calligraphiques
    graisse_ligne2: int = 0
    epaississement_ligne2: float = 0.12
    socle_hauteur_ligne2: float = 5.0
    coeur_hauteur: float = 4.0
    coeur_espace: float = 1.6           # blanc de chaque côté d'un cœur
    socle_interligne: float = 3.5       # blanc entre deux lignes, mesuré sur le vrai tracé (jambages compris)
    socle_marge: float = 2.0            # blanc minimal à gauche et à droite de la pente
    socle_marge_pente: float = 1.5      # blanc minimal en haut et en bas de la pente
    gravure_profondeur: float = 0.9
    gravure_trait_min: float = 0.45     # trait gravé le plus fin accepté (buse de 0,4 mm)
    socle_decor: str = "plaquette"      # "plaquette" : poche pour la plaquette en relief ; "gravure" : texte gravé
    plaquette_modele: int = 7           # forme (forme_plaquette) : 7 = coins de tableau + filet
    plaquette_largeur: float = 64.0
    plaquette_hauteur: float = 23.0     # le long de la pente
    plaquette_fond: float = 1.6         # épaisseur du blanc = profondeur de la poche (plaquette au ras)
    plaquette_relief: float = 0.6       # texte et filet au-dessus du blanc
    jeu_plaquette: float = 0.12         # poche = contour de la plaquette décalé de ce jeu (validé par l'essai des poches)
    police_etiquettes: str = "Montserrat[wght].ttf"   # chiffres gravés sur les pièces de calibration et d'essai
    graisse_etiquettes: int = 700
    mortaise_surprofondeur: float = 0.3
    mortaise_chanfrein: float = 0.6

    # --- Calibration ---------------------------------------------------------
    calibration_jeux: list = field(default_factory=lambda: [0.10, 0.15, 0.20, 0.25, 0.30])
    calibration_mot: str = "Oui"

    # --- Qualité -------------------------------------------------------------
    pas_courbe: float = 0.2             # longueur max d'un segment de courbe, en mm

    # --- Bambu Studio (utilisé par bambu.py seulement) -----------------------
    bambu_exe: str = ""                 # vide = recherche dans les emplacements habituels
    bambu_imprimante: str = "Bambu Lab A1 0.4 nozzle"
    bambu_process: str = "0.20mm Standard @BBL A1"
    bambu_filament: str = "Generic PLA @BBL A1"   # nom d'un profil système ou d'un de vos profils
    bambu_plaque: str = "Textured PEI Plate"       # type de plaque, tel qu'écrit dans Bambu Studio

    # --- Production (utilisé par production.py seulement) --------------------
    production_dossier: str = "IMPRESSION_FINALE"
    production_liste: str = "prenoms_exemple.csv"
    production_espace: float = 3.0      # entre deux pièces
    production_marge: float = 2.5       # au bord du plateau
    production_espace_identiques: float = 1.0   # socles et plaquettes
    production_remplissage: int = 8     # % de remplissage (socles, lettres, prénoms) ; plaquettes : profil
    production_grille: float = 0.5      # pas de la grille de rangement
    production_rotations: list = field(default_factory=lambda: [0, 90, 180, 270])
    production_essais: int = 32
    production_rab_max: int = 4
    production_zone_libre: list = field(default_factory=list)     # [] = aucune
    production_zone_tour: list = field(default_factory=lambda: [5.0, 190.0, 66.0, 256.0])
    production_rangeur_lettres: str = "sparrow"   # idem pour les majuscules (une famille par couleur, comme avant)
    production_espace_lettres: float = 1.0   # écart entre deux majuscules avec sparrow (1 mm partout)
    production_rangeur_prenoms: str = "sparrow"   # "sparrow" (nesting, rotation libre) ou "grille" (rangement de base)
    production_espace_prenoms: float = 1.0   # écart entre deux prénoms (1 mm comme les socles)
    production_sparrow_secondes: int = 120   # temps de calcul de sparrow pour la bande entière (la moitié par plateau)
    production_tour_taille: float = 43.0     # place carrée gardée pour la tour de purge (35 mm + bordure) si sparrow la place
    production_prenoms: str = "lisere"   # "lisere" (blanc + liseré doré, tous pareils), "uni" (une couleur) ou "groupes"
    lisere_largeur: float = 0.8         # liseré posé sur le prénom, bord aligné sur le bord (cotes du filet des plaquettes)
    lisere_relief: float = 0.6
    couleurs: dict = field(default_factory=lambda: {
        "lettre": "doré #C9A227",       # initiales des invités sans catégorie (une couleur pour tout le monde)
        "socle": "blanc #FFFFFF", "plaquette_fond": "blanc #FFFFFF", "plaquette_texte": "noir #111111",
        "plaquette_cadre": "doré #C9A227", "lettre_hommes": "vert sauge #9CAF88", "prenom_hommes": "vert sauge #9CAF88",
        "lettre_femmes": "rose pâle #F2B8C6", "prenom_femmes": "rose pâle #F2B8C6",
        "prenom": "blanc #FFFFFF", "lisere": "doré #C9A227"})   # avec une catégorie : rose = femmes et filles, vert = hommes et garçons

    # Valeurs dérivées --------------------------------------------------------
    @property
    def profondeur_poche(self) -> float:
        return round(self.epaisseur_lettre * self.ratio_poche, 3)

    @property
    def angle_chanfrein(self) -> float:
        """Angle du pupitre par rapport à l'horizontale, en degrés."""
        return math.degrees(math.atan2(self.socle_hauteur_arriere - self.socle_hauteur_avant,
                                       self.socle_profondeur - self.socle_plat))

    @property
    def largeur_lettre_limite(self) -> float:
        """Largeur maxi des initiales : 0 dans la config = largeur du socle ; négatif = aucune limite."""
        if self.largeur_lettre_max < 0 or not self.lettre_tient_sur_socle:
            return 0.0
        return self.largeur_lettre_max or self.socle_largeur

    def verifier(self) -> None:
        """Refuse les combinaisons de réglages physiquement impossibles."""
        e = []
        if not 0.1 <= self.ratio_poche <= 0.6:
            e.append("ratio_poche doit rester entre 0.1 et 0.6")
        if self.prenom_epaisseur <= self.profondeur_poche:
            e.append("prenom_epaisseur doit dépasser la profondeur de la poche (sinon pas de relief)")
        for nom in ("jeu_poche", "jeu_mortaise"):
            if not JEU_MIN <= getattr(self, nom) <= JEU_MAX:
                e.append(f"{nom} doit rester entre {JEU_MIN} et {JEU_MAX} mm (c'est un décalage par côté, "
                         "pas un pourcentage)")
        if self.socle_plat < self.epaisseur_lettre + 2 * self.jeu_mortaise + 6:
            e.append("socle_plat trop petit : il faut au moins 3 mm de paroi de chaque côté de la mortaise")
        if self.socle_hauteur_arriere < self.tenon_longueur + self.mortaise_surprofondeur + 4:
            e.append("socle_hauteur_arriere trop petit : il faut au moins 4 mm sous la mortaise")
        if self.socle_plat >= self.socle_profondeur or self.socle_hauteur_avant >= self.socle_hauteur_arriere:
            e.append("le pupitre n'a plus de pente (socle_plat / socle_hauteur_avant trop grands)")
        if self.tenon_largeur + 2 * self.jeu_mortaise + 8 > self.socle_largeur:
            e.append("tenon_largeur trop grand pour le socle")
        for nom in ("epaississement_ligne1", "epaississement_ligne2"):
            if not 0.0 <= getattr(self, nom) <= 0.6:
                e.append(f"{nom} doit rester entre 0 et 0.6 mm (au-delà, les lettres se bouchent)")
        if not 0.0 < self.coeur_hauteur <= 2 * self.socle_hauteur_ligne2:
            e.append("coeur_hauteur doit être positif et pas plus de deux fois la hauteur de la date")
        if not 0 <= self.socle_arrondi <= min(self.socle_hauteur_avant, self.socle_plat) / 2 - 0.5:
            e.append("socle_arrondi doit rester entre 0 et la moitié de la face avant (moins 0,5 mm)")
        if not 0 <= self.socle_chanfrein_dessous <= self.socle_arrondi:
            e.append("socle_chanfrein_dessous doit rester entre 0 et socle_arrondi (il n'existe qu'avec l'arrondi)")
        if self.socle_conge < 0 or self.socle_conge * math.tan(
                math.radians(90 - self.angle_chanfrein) / 2) > self.socle_hauteur_avant - 1:
            e.append("socle_conge doit être positif et laisser au moins 1 mm de face avant droite")
        if self.gravure_profondeur <= 0 or self.gravure_profondeur > self.socle_hauteur_avant - 2:
            e.append("gravure_profondeur doit être positive et laisser au moins 2 mm de matière à l'avant du socle")
        if self.ilot_tout_droit_aire_max <= 0:
            e.append('ilot_tout_droit_aire_max doit être positif')
        if self.ilot_mode not in ("deplacer", "pont"):
            e.append('ilot_mode doit valoir "deplacer" ou "pont"')
        if self.prenom_casse not in ("tel_quel", "minuscule", "majuscule_initiale"):
            e.append('prenom_casse doit valoir "tel_quel", "minuscule" ou "majuscule_initiale"')
        if self.plinthe_mode not in ("lettre", "pleine", "si_besoin"):
            e.append('plinthe_mode doit valoir "lettre", "pleine" ou "si_besoin"')
        if self.plinthe_mode == "si_besoin" and not 0 < self.plinthe_contact_min <= self.tenon_largeur:
            e.append("plinthe_contact_min doit être positif et pas plus large que le tenon")
        for nom in ("jeu_trous", "jeu_ilots"):
            if not 0.0 <= getattr(self, nom) <= 0.3:
                e.append(f"{nom} doit rester entre 0 et 0.3 mm (il s'ajoute à jeu_poche)")
        if self.socle_decor not in ("plaquette", "gravure"):
            e.append('socle_decor doit valoir "plaquette" ou "gravure"')
        if self.socle_decor == "plaquette":
            pente = math.hypot(self.socle_profondeur - self.socle_plat, self.socle_hauteur_arriere
                               - self.socle_hauteur_avant) - _retrait_conge(self) - _retrait_haut(self)
            if self.plaquette_hauteur + 2 * self.jeu_plaquette > pente - 2 * 1.0:
                e.append(f"plaquette_hauteur trop grande pour la pente ({pente:.1f} mm, il faut 1 mm de bord "
                         "en haut et en bas de la poche)")
            if self.plaquette_largeur + 2 * self.jeu_plaquette > self.socle_largeur - 2 * max(1.5, self.socle_arrondi):
                e.append("plaquette_largeur trop grande pour le socle (1,5 mm de bord de chaque côté au minimum)")
            if not 0.4 <= self.plaquette_fond <= self.socle_hauteur_avant - 2:
                e.append("plaquette_fond doit rester entre 0,4 mm et la face avant moins 2 mm")
            if not 0.0 <= self.jeu_plaquette <= 0.4:
                e.append("jeu_plaquette doit rester entre 0 et 0,4 mm")
        if not 0.5 <= min(self.production_espace, self.production_espace_identiques) \
                or max(self.production_espace, self.production_espace_identiques) > 20 \
                or not 0 <= self.production_marge <= 30:
            e.append("production_espace(_identiques) entre 0,5 et 20 mm, production_marge entre 0 et 30 mm")
        if not 0 <= self.production_remplissage <= 100:
            e.append("production_remplissage est un pourcentage, entre 0 et 100")
        if not 0.25 <= self.production_grille <= 2.0:
            e.append("production_grille doit rester entre 0,25 et 2 mm")
        if any(r % 90 for r in self.production_rotations) or not self.production_rotations:
            e.append("production_rotations : des multiples de 90 (0, 90, 180, 270)")
        for nom in ("production_zone_libre", "production_zone_tour"):
            z = getattr(self, nom)
            if z and (len(z) != 4 or z[0] >= z[2] or z[1] >= z[3]):
                e.append(f"{nom} doit valoir [] ou [x0, y0, x1, y1] avec x0 < x1 et y0 < y1")
        if self.production_rangeur_lettres not in ("sparrow", "grille") or not 0.5 <= self.production_espace_lettres <= 20:
            e.append('production_rangeur_lettres "sparrow" ou "grille", production_espace_lettres entre 0,5 et 20 mm')
        if self.production_rangeur_prenoms not in ("sparrow", "grille"):
            e.append('production_rangeur_prenoms doit valoir "sparrow" ou "grille"')
        if not 0.5 <= self.production_espace_prenoms <= 20 or not 1 <= self.production_sparrow_secondes <= 3600 \
                or not 35 <= self.production_tour_taille <= 80:
            e.append("production_espace_prenoms 0,5-20 mm, production_sparrow_secondes 1-3600, production_tour_taille 35-80 mm")
        if self.production_prenoms not in ("lisere", "uni", "groupes"):
            e.append('production_prenoms doit valoir "lisere", "uni" ou "groupes"')
        if not 0.4 <= self.lisere_largeur <= 2.0 or not 0.2 <= self.lisere_relief <= 2.0:
            e.append("lisere_largeur entre 0,4 et 2 mm (une buse de 0,4), lisere_relief entre 0,2 et 2 mm")
        for cle, val in self.couleurs.items():
            if not re.fullmatch(r".+ #[0-9A-Fa-f]{6}", str(val)):
                e.append(f'couleurs.{cle} doit s\'écrire "nom #RRGGBB" (ex. "blanc #FFFFFF")')
        if self.plaquette_modele not in MODELES_PLAQUETTE:
            e.append(f"plaquette_modele doit valoir {', '.join(map(str, MODELES_PLAQUETTE))}")
        if self.initiales_espace not in ("premiere", "toutes"):
            e.append('initiales_espace doit valoir "premiere" ou "toutes"')
        if self.initiales_tiret not in ("premiere", "toutes"):
            e.append('initiales_tiret doit valoir "premiere" ou "toutes"')
        if e:
            raise ValueError("Configuration invalide :\n  - " + "\n  - ".join(e))


def texte_toml_lisible(brut: bytes | str) -> str:
    """Le texte d'un fichier de réglages, prêt pour tomllib : BOM retiré (Bloc-notes), fins de ligne Windows
    (\\r\\n) ou anciennes (\\r seul) ramenées à \\n — tomllib refuse un \\r isolé, et un fichier passé deux fois par
    une écriture « texte » sous Windows finit en \\r\\r\\n. Encodage : UTF-8, à défaut Windows (cp1252)."""
    if isinstance(brut, bytes):
        try:
            brut = brut.decode("utf-8-sig")
        except UnicodeDecodeError:
            brut = brut.decode("cp1252", errors="replace")
    return brut.lstrip("\ufeff").replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")


def charger_config(chemin: Path | None) -> Config:
    """Lit config.toml (les sections ne servent qu'à ranger : toutes les clés sont à plat)."""
    cfg = Config()
    if chemin is None:
        return cfg
    if tomllib is None:
        raise RuntimeError("Lire un fichier .toml demande Python 3.11 ou plus récent.")
    donnees = tomllib.loads(texte_toml_lisible(Path(chemin).read_bytes()))
    connus = {f.name for f in fields(Config)}
    aplat = {}
    for cle, val in donnees.items():
        if isinstance(val, dict):
            aplat.update(val)
        else:
            aplat[cle] = val
    if "jeu" in aplat:
        raise ValueError(f"{chemin.name} : le réglage « jeu » a été séparé en deux : "
                         "écrire jeu_poche (prénom dans la lettre) et jeu_mortaise (tenon dans le socle).")
    inconnus = sorted(set(aplat) - connus)
    if inconnus:
        raise ValueError(f"Réglage(s) inconnu(s) dans {chemin.name} : {', '.join(inconnus)}")
    for cle, val in aplat.items():
        if cle == "couleurs" and isinstance(val, dict):       # un ancien fichier sans « lettre » garde les autres
            val = {**cfg.couleurs, **val}
        setattr(cfg, cle, val)
    cfg.verifier()
    return cfg


# =============================================================================
# 2. TEXTE -> CONTOURS (HarfBuzz gère les ligatures et les liaisons manuscrites)
# =============================================================================
class Police:
    """Une police chargée, capable de transformer un texte en contours (en mm)."""

    def __init__(self, chemin: Path, graisse: int = 0):
        if not chemin.exists():
            raise FileNotFoundError(f"Police introuvable : {chemin}")
        self.nom = chemin.stem
        self._blob = hb.Blob(chemin.read_bytes())           # lu par Python : les chemins accentués passent
        self.face = hb.Face(self._blob)
        self.font = hb.Font(self.face)
        if graisse:
            self.font.set_variations({"wght": float(graisse)})
        self.upem = self.face.upem
        self._cache: dict[int, list] = {}
        self._funcs = hb.DrawFuncs()
        self._funcs.set_move_to_func(lambda x, y, d: d.append(("M", x, y)))
        self._funcs.set_line_to_func(lambda x, y, d: d.append(("L", x, y)))
        self._funcs.set_quadratic_to_func(lambda cx, cy, x, y, d: d.append(("Q", cx, cy, x, y)))
        self._funcs.set_cubic_to_func(lambda ax, ay, bx, by, x, y, d: d.append(("C", ax, ay, bx, by, x, y)))
        self._funcs.set_close_path_func(lambda d: d.append(("Z",)))
        # Hauteurs de référence, mesurées sur les glyphes (en unités de police)
        self.h_capitale = self._hauteur_glyphe("H")
        self.h_x = self._hauteur_glyphe("x")

    def _commandes(self, gid: int) -> list:
        if gid not in self._cache:
            cmds: list = []
            self.font.draw_glyph(gid, self._funcs, cmds)
            self._cache[gid] = cmds
        return self._cache[gid]

    def avance(self, texte: str) -> float:
        """Avance du texte composé (unités de police) : où commence le texte suivant."""
        buf = hb.Buffer()
        buf.add_str(texte)
        buf.guess_segment_properties()
        hb.shape(self.font, buf)
        return float(sum(p.x_advance for p in buf.glyph_positions))

    def _hauteur_glyphe(self, car: str) -> float:
        ys = [p[1] for c in self.contours(car, 1.0, 1e9) for p in c]
        return (max(ys) - min(ys)) if ys else float(self.upem) * 0.7

    def contours(self, texte: str, echelle: float, pas: float) -> list[np.ndarray]:
        """Contours du texte, ligne de base en y = 0, en mm (echelle = mm par unité de police)."""
        buf = hb.Buffer()
        buf.add_str(texte)
        buf.guess_segment_properties()
        hb.shape(self.font, buf)
        res: list[np.ndarray] = []
        stylo_x = 0.0
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
            if info.codepoint == 0:
                car = texte[info.cluster] if info.cluster < len(texte) else "?"
                raise ValueError(f"le caractère « {car} » n'existe pas dans la police {self.nom}")
            ox, oy = stylo_x + pos.x_offset, pos.y_offset
            for c in _aplatir(self._commandes(info.codepoint), echelle, pas):
                res.append((c + (ox, oy)) * echelle)
            stylo_x += pos.x_advance
        return res


def _aplatir(cmds: list, echelle: float, pas: float) -> list[np.ndarray]:
    """Transforme les courbes de Bézier d'un glyphe en polygones (en unités de police)."""
    contours, cur = [], []

    def n_segments(*pts) -> int:
        longueur = sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) * echelle
        return int(min(48, max(2, math.ceil(longueur / pas))))

    for c in cmds:
        op = c[0]
        if op == "M":
            if len(cur) >= 3:
                contours.append(np.array(cur))
            cur = [(c[1], c[2])]
        elif op == "L":
            cur.append((c[1], c[2]))
        elif op == "Q":
            p0, p1, p2 = cur[-1], (c[1], c[2]), (c[3], c[4])
            for t in np.linspace(0, 1, n_segments(p0, p1, p2) + 1)[1:]:
                u = 1 - t
                cur.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                            u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
        elif op == "C":
            p0, p1, p2, p3 = cur[-1], (c[1], c[2]), (c[3], c[4]), (c[5], c[6])
            for t in np.linspace(0, 1, n_segments(p0, p1, p2, p3) + 1)[1:]:
                u = 1 - t
                cur.append((u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                            u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]))
        elif op == "Z":
            if len(cur) >= 3:
                contours.append(np.array(cur))
            cur = []
    if len(cur) >= 3:
        contours.append(np.array(cur))
    return contours


_POLICES: dict[tuple, Police] = {}


def police(nom: str, graisse: int = 0) -> Police:
    """Charge une police du dossier fonts/ (ou un chemin complet), avec cache."""
    cle = (nom, graisse)
    if cle not in _POLICES:
        chemin = Path(nom)
        if not chemin.is_absolute():
            chemin = DOSSIER / "fonts" / nom
        _POLICES[cle] = Police(chemin, graisse)
    return _POLICES[cle]


# =============================================================================
# 3. OUTILS 2D (shapely) et passerelles vers le 3D (manifold)
# =============================================================================
def composantes(geom) -> list[Polygon]:
    """Liste des morceaux séparés d'une forme."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    return [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon" and g.area > 1e-6]


def propre(geom):
    """Répare une forme et ne garde que ses surfaces."""
    if geom.is_empty:
        return Polygon()
    if not geom.is_valid:
        geom = make_valid(geom)
    morceaux = composantes(geom)
    return unary_union(morceaux) if morceaux else Polygon()


def cs_vers_shapely(cs: CrossSection):
    """CrossSection manifold -> shapely, en reconstituant les trous."""
    pleins, trous = [], []
    for p in cs.to_polygons():
        p = np.asarray(p)
        if len(p) < 3:
            continue
        aire = 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))
        (pleins if aire > 0 else trous).append(Polygon(p))
    pleins.sort(key=lambda g: g.area)                      # du plus petit au plus grand
    attribues: list[list] = [[] for _ in pleins]
    for t in trous:                                       # un trou appartient au plus petit plein qui le contient
        pt = t.representative_point()
        for i, pl in enumerate(pleins):
            if pl.contains(pt):
                attribues[i].append(t.exterior.coords)
                break
    polys = [Polygon(pl.exterior.coords, tr) for pl, tr in zip(pleins, attribues)]
    return propre(MultiPolygon(polys)) if polys else Polygon()


def shapely_vers_cs(geom) -> CrossSection:
    anneaux = []
    for p in composantes(geom):
        anneaux.append(np.asarray(p.exterior.coords)[:-1])
        anneaux.extend(np.asarray(i.coords)[:-1] for i in p.interiors)
    return CrossSection(anneaux, FillRule.EvenOdd)


def forme_texte(pol: Police, texte: str, echelle: float, pas: float):
    """Texte -> surface 2D (mm). La règle « non nul » fusionne les traits qui se chevauchent."""
    contours = [c for c in pol.contours(texte, echelle, pas) if len(c) >= 3]
    if not contours:
        return Polygon()
    return cs_vers_shapely(CrossSection(contours, FillRule.NonZero)).simplify(0.01)


def extruder(geom, z0: float, z1: float) -> Manifold:
    """Extrude une surface 2D entre les hauteurs z0 et z1."""
    if geom.is_empty or z1 <= z0:
        return Manifold()
    return shapely_vers_cs(geom).extrude(z1 - z0).translate((0, 0, z0))


def col_minimal(geom, r_max: float = 1.5) -> float:
    """
    Largeur du col le plus fin qui relie deux gros morceaux de la pièce (en mm).
    On érode la forme petit à petit : dès qu'elle se coupe en deux gros morceaux,
    on a trouvé le col. Les miettes (points des i...) sont ignorées.
    Retourne 2 * r_max si rien ne casse avant.
    """
    if geom.is_empty:
        return 0.0
    seuil = 0.03 * geom.area

    def scinde(r: float) -> bool:
        return sum(1 for c in composantes(geom.buffer(-r)) if c.area > seuil) >= 2

    r, pas = 0.0, 0.1
    while r < r_max - 1e-9:                    # balayage : une forme fine peut disparaître sans se scinder
        if scinde(r + pas):
            bas, haut = r, r + pas
            for _ in range(5):                 # affinage par dichotomie
                milieu = (bas + haut) / 2
                bas, haut = (bas, milieu) if scinde(milieu) else (milieu, haut)
            return round(2 * bas, 2)
        r += pas
    return 2 * r_max


def part_traits_fins(geom, largeur: float) -> float:
    """Part de la surface occupée par des traits plus fins que `largeur` (0 à 1)."""
    if geom.is_empty:
        return 1.0
    r = largeur / 2
    return max(0.0, 1 - geom.buffer(-r).buffer(r).area / geom.area)


def trait_le_plus_fin(geom, w_max: float = 1.5, longueur_min: float = 1.0) -> float:
    """
    Largeur du trait le plus fin de la forme (mm) : la plus petite largeur w telle qu'une « ouverture »
    de diamètre w (rétrécir de w/2 puis regonfler) efface un bout de trait d'au moins `longueur_min` mm.
    Les coins vifs, eux, ne perdent que des miettes plus courtes : ils ne comptent pas.
    Sert à vérifier qu'une gravure reste imprimable avec la buse (0,4 mm). Retourne w_max si rien ne casse.
    """
    if geom.is_empty:
        return 0.0

    def casse(w: float) -> bool:
        r = w / 2
        perdu = propre(geom.difference(geom.buffer(-r, quad_segs=8).buffer(r, quad_segs=8)))
        for c in composantes(perdu):
            if c.area < 0.01:
                continue
            xs = np.asarray(c.minimum_rotated_rectangle.exterior.coords)
            if max(np.hypot(*(xs[1] - xs[0])), np.hypot(*(xs[2] - xs[1]))) >= longueur_min:
                return True
        return False

    w, pas = 0.05, 0.05
    while w < w_max - 1e-9:                    # balayage, puis dichotomie (comme col_minimal)
        if casse(w + pas):
            bas, haut = w, w + pas
            for _ in range(4):
                milieu = (bas + haut) / 2
                bas, haut = (bas, milieu) if casse(milieu) else (milieu, haut)
            return round(haut, 2)
        w += pas
    return w_max


# =============================================================================
# 4. ÎLOTS : rendre une forme d'un seul tenant
# =============================================================================
def _glisser(ilot, corps, dx: float, dy: float, recouvrement: float, course_max: float):
    """Fait glisser l'îlot dans une direction jusqu'à mordre sur le corps."""
    t = max(0.0, corps.distance(ilot) - 0.2)
    while t <= course_max:
        g = affinity.translate(ilot, dx * t, dy * t)
        if g.intersects(corps) and g.intersection(corps).area > 1e-3:
            return affinity.translate(ilot, dx * (t + recouvrement), dy * (t + recouvrement))
        t += 0.1
    return None


def _pont(ilot, corps, largeur: float, recouvrement: float):
    """Petite barre entre les deux points les plus proches de l'îlot et du corps."""
    a, b = nearest_points(ilot, corps)
    d = math.hypot(b.x - a.x, b.y - a.y)
    if d < 1e-6:
        return a.buffer(largeur / 2)
    ux, uy = (b.x - a.x) / d, (b.y - a.y) / d
    seg = LineString([(a.x - ux * recouvrement, a.y - uy * recouvrement),
                      (b.x + ux * recouvrement, b.y + uy * recouvrement)])
    return seg.buffer(largeur / 2, cap_style="flat")


def raccorder_ilots(geom, recouvrement: float, mode: str = "deplacer",
                    pont_largeur: float = 1.6, course_max: float = 40.0, ilots: list | None = None,
                    tout_droit: bool = False, tout_droit_aire_max: float = 60.0):
    """
    Réunit tous les morceaux d'une forme en une seule pièce.
    Le plus gros morceau sert de corps ; les autres sont raccordés un par un,
    du plus proche au plus lointain :
      - "deplacer" : l'îlot glisse (verticalement s'il est au-dessus/en dessous,
        horizontalement s'il est à côté) jusqu'à chevaucher le corps ;
      - "pont"     : l'îlot ne bouge pas, une petite barre le relie au corps.
    `tout_droit` (mode "deplacer") : si le corps est sous l'îlot (ou au-dessus), l'îlot glisse d'abord tout droit
    vers lui, même si une autre lettre est plus proche sur le côté : le point du i retombe sur le i et non sur le
    l d'avant, les deux points du ï restent côte à côte (Héloïse). Seulement pour les petits îlots (aire ≤
    `tout_droit_aire_max`). Une majuscule détachée (plus grosse) glisse au contraire de côté, pour rester sur la
    ligne d'écriture (le T de Timothée descendait de 7,7 mm sous les autres lettres).
    Retourne (forme d'un seul tenant, nombre d'îlots raccordés). Si `ilots` est une liste, on y range
    chaque îlot à sa place finale (pour leur donner un peu plus de jeu dans la poche).
    """
    morceaux = sorted(composantes(geom), key=lambda p: p.area, reverse=True)
    if len(morceaux) <= 1:
        return (morceaux[0] if morceaux else Polygon()), 0
    corps, reste = morceaux[0], morceaux[1:]
    nb = len(reste)
    while reste:
        i = min(range(len(reste)), key=lambda k: corps.distance(reste[k]))
        ilot = reste.pop(i)
        ajout = None
        if mode == "deplacer" and tout_droit and ilot.area <= tout_droit_aire_max:
            x0, y0, x1, y1 = ilot.bounds
            for sens in (-1.0, 1.0):                        # d'abord vers le bas, puis vers le haut
                couloir = box(x0, y0 - 1e3, x1, y0) if sens < 0 else box(x0, y1, x1, y1 + 1e3)
                if corps.intersects(couloir):
                    g = _glisser(ilot, corps, 0.0, sens, recouvrement, course_max)
                    if g is not None and len(composantes(propre(corps.union(g)))) == 1:
                        ajout = g
                        break
        if mode == "deplacer" and ajout is None:
            a, b = nearest_points(ilot, corps)
            vx, vy = b.x - a.x, b.y - a.y
            if abs(vx) < 1e-9 and abs(vy) < 1e-9:           # déjà au contact (par un point)
                c = corps.centroid
                vx, vy = c.x - ilot.centroid.x, c.y - ilot.centroid.y
            if tout_droit and ilot.area > tout_droit_aire_max:     # majuscule détachée : vers le reste du prénom
                direction = (math.copysign(1.0, corps.centroid.x - ilot.centroid.x), 0.0)
            elif abs(vy) > abs(vx):
                direction = (0.0, math.copysign(1.0, vy))
            else:
                direction = (math.copysign(1.0, vx), 0.0)
            ajout = _glisser(ilot, corps, *direction, recouvrement, course_max)
            if ajout is not None and len(composantes(propre(corps.union(ajout)))) > 1:
                ajout = None
        if ajout is None:                                   # mode "pont", ou glissement sans contact
            ajout = unary_union([ilot, _pont(ilot, corps, pont_largeur, recouvrement)])
        if ilots is not None:
            ilots.append(ajout)
        corps = propre(corps.union(ajout))
        if corps.geom_type != "Polygon":                    # sécurité : on force avec un pont
            gros = sorted(composantes(corps), key=lambda p: p.area, reverse=True)
            corps = gros[0]
            reste.extend(gros[1:])
            mode = "pont"
    return corps, nb


# =============================================================================
# 5. PRÉNOM -> INITIALES, NOMS DE FICHIERS
# =============================================================================
def sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte) if unicodedata.category(c) != "Mn")


def initiales(prenom: str, cfg: Config) -> str:
    """« Joséphine » -> J ; « Jacques-Antoine » -> J-C ; « Ana Sofia » -> M (ou M-C)."""
    blocs = [b for b in re.split(r"\s+", prenom.strip()) if b]
    if cfg.initiales_espace == "premiere":
        blocs = blocs[:1]
    parties = [p for b in blocs for p in b.split("-") if p]
    if cfg.initiales_tiret == "premiere":
        parties = [p for b in blocs for p in b.split("-")[:1] if p] or parties
    lettres = [p[0].upper() for p in parties if p[0].isalpha()]
    if not lettres:
        raise ValueError(f"impossible de trouver une initiale dans « {prenom} »")
    res = "-".join(lettres)
    return sans_accents(res) if cfg.initiale_sans_accent else res


def texte_prenom(prenom: str, cfg: Config) -> str:
    p = re.sub(r"\s+", " ", prenom.strip())
    if cfg.prenom_casse == "minuscule":
        return p.lower()
    if cfg.prenom_casse == "majuscule_initiale":
        # chaque morceau (espace, tiret, apostrophe) : écrit tout en capitales -> en minuscules, puis 1re lettre en
        # capitale. « BASILE » -> Basile, « capucine » -> Capucine, mais « McKenzie » reste McKenzie.
        morceaux = re.split(r"([\s\-'’]+)", p)
        return "".join(m if re.fullmatch(r"[\s\-'’]*", m) else
                       (lambda x: x[:1].upper() + x[1:])(m.lower() if m.isupper() else m) for m in morceaux)
    return p


def absents_de_la_police(texte: str, nom_police: str, graisse: int = 0) -> list[str]:
    """Les caractères de `texte` qui n'existent pas dans la police (espaces, tirets et ♥ mis à part : le code les
    dessine ou les ignore). Ex. une police sans « ë » : ["ë"]. Une police introuvable lève FileNotFoundError."""
    font = police(nom_police, graisse).font
    manquants = []
    for c in dict.fromkeys(texte):                       # sans doublons, dans l'ordre du texte
        if c.isspace() or c in "-" + COEUR or c in manquants:
            continue
        if not font.get_nominal_glyph(ord(c)):
            manquants.append(c)
    return manquants


def caracteres_absents(prenom: str, cfg: Config) -> dict[str, list[str]]:
    """Avant de construire : {police: [caractères absents]} pour l'initiale et le prénom (casse appliquée).
    Vide si tout est là. C'est l'alerte « cette police n'a pas le ë de Maëlys »."""
    res = {}
    try:
        init = initiales(prenom, cfg).replace("-", "")
    except ValueError:
        init = ""
    for texte, nom, graisse in ((init, cfg.police_lettre, cfg.graisse_lettre),
                                (texte_prenom(prenom, cfg), cfg.police_prenom, cfg.graisse_prenom)):
        manque = absents_de_la_police(texte, nom, graisse)
        if manque:
            res.setdefault(nom, [])
            res[nom] += [c for c in manque if c not in res[nom]]
    return res


def caracteres_absents_socle(cfg: Config) -> dict[str, list[str]]:
    """Même contrôle pour le texte du socle (ligne 1 avec ses lettres prises dans l'autre police, ligne 2)."""
    autres = cfg.lettres_autre_police_ligne1 if cfg.autre_police_ligne1 else ""
    l1 = cfg.socle_ligne1
    res = {}
    for texte, nom, graisse in (("".join(c for c in l1 if c not in autres), cfg.police_ligne1, cfg.graisse_ligne1),
                                ("".join(c for c in l1 if c in autres), cfg.autre_police_ligne1, 0),
                                (cfg.socle_ligne2, cfg.police_ligne2, cfg.graisse_ligne2)):
        if texte and nom:
            manque = absents_de_la_police(texte, nom, graisse)
            if manque:
                res.setdefault(nom, [])
                res[nom] += [c for c in manque if c not in res[nom]]
    return res


def nom_fichier(prenom: str, cfg: Config) -> str:
    """« Jacques-Antoine » -> J-A_jacques-antoine (sans accents ni caractères spéciaux)."""
    base = re.sub(r"[^a-z0-9\-]+", "-", sans_accents(prenom).lower()).strip("-")
    return f"{sans_accents(initiales(prenom, cfg))}_{base}"


# =============================================================================
# 6. CONSTRUCTION 2D D'UN MARQUE-PLACE
# =============================================================================
@dataclass
class Piece:
    """Toutes les formes 2D d'un invité, dans le repère d'assemblage :
    x = 0 au centre du tenon, y = 0 sur le dessus du socle."""
    prenom: str
    initiales: str
    fichier: str
    lettre: Polygon          # initiale + plinthe + tenon
    lettre_seule: Polygon    # les glyphes uniquement
    dessus: Polygon          # la couche supérieure de la lettre (lettre moins la poche)
    poche: Polygon           # la poche : prénom + jeu, limitée à la lettre
    nom: Polygon             # le prénom placé
    infos: dict
    alertes: list


def remonter_queue(forme, car: str, H: float):
    """La lettre posée sur sa boucle (J, G, Y manuscrits) et non sur sa ligne de base : rien n'est coupé par le socle.
    Un simple arrondi sous la ligne n'est pas une queue ; celle d'un Q d'imprimerie, courte, plonge comme avant."""
    descente = -forme.bounds[1]
    if descente <= (0.20 if car.upper() == "Q" else 0.06) * H:
        return forme
    return affinity.translate(forme, 0, descente)


def forme_initiales(prenom: str, cfg: Config):
    """
    La ou les grosses lettres, ligne de base en y = 0.
    « J-C » est composé lettre par lettre : les lettres sont espacées de la largeur du tiret,
    et le tiret (dessiné ici, celui des polices est très large) s'allonge de chaque côté
    jusqu'à mordre sur la matière des lettres. C'est la plinthe qui relie le tout en bas.
    """
    pol = police(cfg.police_lettre, cfg.graisse_lettre)
    txt = initiales(prenom, cfg)
    reduction = 1.0
    for _ in range(3):
        H = cfg.hauteur_lettre * reduction
        g = None
        for car in txt.split("-"):
            forme = forme_texte(pol, car, H / pol.h_capitale, cfg.pas_courbe)
            if len(composantes(forme)) > 1:                 # capitale accentuée : l'accent rejoint la lettre
                forme, _ = raccorder_ilots(forme, cfg.recouvrement_initiales, "deplacer")
            if cfg.lettre_queue_entiere:
                forme = remonter_queue(forme, car, H)
            if g is None:
                g = forme
                continue
            ecart = cfg.tiret_largeur_ratio * H
            x_g = g.bounds[2]                               # bord droit de ce qui est déjà posé
            forme = affinity.translate(forme, x_g + ecart - forme.bounds[0], 0)
            elements = [g, forme]
            if cfg.tiret_initiales:
                y0 = cfg.tiret_position * H
                y1 = y0 + cfg.tiret_epaisseur_ratio * H
                bande = box(-1e4, y0, 1e4, y1)
                portee, rec = 0.15 * H, cfg.recouvrement_initiales
                a, b = g.intersection(bande), forme.intersection(bande)
                # extrémités du tiret : la matière la plus proche de chaque côté, si elle est à portée
                gauche = a.bounds[2] - rec if not a.is_empty and x_g - a.bounds[2] <= portee else x_g + 1
                droite = b.bounds[0] + rec if not b.is_empty and b.bounds[0] - (x_g + ecart) <= portee \
                    else x_g + ecart - 1
                if gauche < x_g or droite > x_g + ecart:    # il touche au moins une lettre : on le garde
                    elements.append(box(gauche, y0, droite, y1))
            g = propre(unary_union(elements))
        largeur = g.bounds[2] - g.bounds[0]
        limite = cfg.largeur_lettre_limite
        if not limite or largeur <= limite + 0.01:
            break
        reduction *= limite / largeur * 0.999
    return txt, propre(g), reduction


def forme_prenom(prenom: str, cfg: Config, largeur_lettre: float = 0.0):
    """Le prénom manuscrit, d'un seul tenant, ligne de base en y = 0."""
    pol = police(cfg.police_prenom, cfg.graisse_prenom)
    txt = texte_prenom(prenom, cfg)
    em_nominal = cfg.hauteur_lettre * cfg.prenom_taille_ratio
    em = em_nominal
    # Le prénom ne dépasse pas de plus de prenom_debord_max de chaque côté du plus large des deux :
    # la lettre ou le socle (0 = pas de limite). On se cale sur le socle et pas sur la lettre seule,
    # sinon les prénoms des lettres étroites (I, J, L) deviennent minuscules.
    limite = cfg.prenom_largeur_max
    if cfg.prenom_debord_max and largeur_lettre:
        limite = min(limite, max(largeur_lettre, cfg.socle_largeur) + 2 * cfg.prenom_debord_max)
    for _ in range(5):
        g = forme_texte(pol, txt, em / pol.upem, cfg.pas_courbe)
        if g.is_empty:
            raise ValueError(f"le prénom « {prenom} » ne produit aucune forme")
        ilots: list = []
        g, nb_ilots = raccorder_ilots(g, cfg.ilot_recouvrement, cfg.ilot_mode, cfg.pont_largeur, ilots=ilots,
                                       tout_droit=cfg.ilot_tout_droit, tout_droit_aire_max=cfg.ilot_tout_droit_aire_max)
        # Épaississement automatique si une liaison entre lettres est trop fine
        col = col_minimal(g)
        epaissi = 0.0
        if col < cfg.prenom_col_min:
            epaissi = min(cfg.prenom_epaissir_max, round((cfg.prenom_col_min - col) / 2 + 0.05, 2))
            g = propre(g.buffer(epaissi, join_style="round", quad_segs=6).simplify(0.01))
            col = col_minimal(g)
        largeur = g.bounds[2] - g.bounds[0]
        if largeur <= limite + 0.01:
            break
        em *= limite / largeur * 0.998
    infos = dict(em=round(em, 2), reduction=round(em / em_nominal, 3), nb_ilots=nb_ilots,
                 epaississement=epaissi, col_min=col, largeur_prenom=round(largeur, 1),
                 h_x=pol.h_x * em / pol.upem)
    # Les îlots raccordés (points des i, accents), à la même place que dans le prénom ; retirés des infos
    # par construire() avant d'aller dans le rapport.
    infos["_ilots"] = unary_union(ilots).buffer(epaissi) if ilots else Polygon()
    return propre(g), infos


def placer_prenom(lettre, nom, h_x: float, cfg: Config):
    """Centre le prénom sur la lettre ; si le recouvrement est trop faible, cherche mieux en hauteur."""
    lx0, ly0, lx1, ly1 = lettre.bounds
    nx0, _, nx1, _ = nom.bounds
    dx = (lx0 + lx1) / 2 + cfg.prenom_decalage_x - (nx0 + nx1) / 2
    dy0 = ly0 + cfg.prenom_position_y * (ly1 - ly0) - h_x / 2

    def recouvrement(dy: float) -> float:
        return affinity.translate(nom, dx, dy).intersection(lettre).area

    dy, aire = dy0, recouvrement(dy0)
    if aire < cfg.recouvrement_min:
        amplitude = 0.15 * (ly1 - ly0)
        for essai in sorted(np.arange(-amplitude, amplitude + 0.01, 1.0), key=abs):
            a = recouvrement(dy0 + essai)
            if a > aire * 1.05:
                dy, aire = dy0 + essai, a
            if aire >= cfg.recouvrement_min:
                break
    return affinity.translate(nom, dx, dy), aire, dy - dy0


def _tenon(x: float, cfg: Config):
    """Tenon sous y = 0, avec les coins du bout coupés."""
    w, L, b = cfg.tenon_largeur / 2, cfg.tenon_longueur, cfg.tenon_biseau
    return Polygon([(x - w, 0.05), (x - w, -L + b), (x - w + b, -L), (x + w - b, -L),
                    (x + w, -L + b), (x + w, 0.05)])


def _epaule(lettre, w: float):
    """
    Sous un bas arrondi (O, C, S, D, G), la lettre ne
    touche le tenon que sur ~10 mm et laisse une fente en V à chaque coin, peu de matière, risque de casse.
    Comme « Appuyer » dans Fusion : sur toute la largeur du tenon, on remplit de y = 0 jusqu'au premier contact
    avec la lettre, colonne par colonne. Au-dessus de ce contact rien ne change (le trou d'un O ou d'un D reste
    ouvert) ; une colonne sans lettre au-dessus reste vide.
    """
    haut = lettre.bounds[3] + 1
    bande = box(-w, 0, w, haut)
    p = lettre.intersection(bande)
    if p.is_empty:
        return Polygon()
    murs_haut, murs_bas = [p], [p]
    for poly in composantes(p):
        for anneau in [poly.exterior, *poly.interiors]:
            c = list(anneau.coords)
            for (ax, ay), (bx, by) in zip(c, c[1:]):
                if abs(bx - ax) < 1e-9:
                    continue
                murs_haut.append(Polygon([(ax, ay), (bx, by), (bx, haut), (ax, haut)]))
                murs_bas.append(Polygon([(ax, ay), (bx, by), (bx, 0), (ax, 0)]))
    au_dessus = unary_union(murs_haut).buffer(0)       # ce qui est sur ou au-dessus du premier contact
    dessous = unary_union(murs_bas).buffer(0)          # ce qui a de la lettre au-dessus
    return propre(bande.difference(au_dessus).intersection(dessous).buffer(0.02).buffer(-0.01).intersection(bande))


def _plinthe(lettre, cfg: Config):
    """
    La barre d'appui sous la lettre (lettre déjà placée : bas de la lettre dans la plinthe, tenon en x = 0).
      - "lettre" : la barre va du premier au dernier point où la lettre
        entre dans la plinthe, et pas plus loin. N : d'un jambage à l'autre ; I ou J : juste dessous ;
        J-C : du J au C d'un seul tenant. Jamais plus étroite que le tenon.
      - "pleine" : toute la largeur de la lettre (au moins plinthe_largeur_min) ; sous un J ou un V,
        des bouts de barre dépassent dans le vide.
    """
    hp, w = cfg.plinthe_hauteur, cfg.tenon_largeur / 2
    if cfg.plinthe_mode == "pleine":
        x0, _, x1, _ = lettre.bounds
        demi = max(x1 - x0, cfg.plinthe_largeur_min, cfg.tenon_largeur + 8) / 2
        return box(-demi, 0, demi, hp)
    contact = lettre.intersection(box(-1e4, 0, 1e4, hp))
    x0, x1 = (contact.bounds[0], contact.bounds[2]) if not contact.is_empty else (-w, w)
    return box(min(x0, -w), 0, max(x1, w), hp)


def _appui_sans_plinthe(lettre, cfg: Config) -> float | None:
    """
    Mode "si_besoin" (lettre centrée sur x = 0, pied en y = 0) : de combien enfoncer la lettre dans le
    socle pour qu'elle s'appuie sur au moins plinthe_contact_min de tenon, sans dépasser
    plinthe_enfoncement (le bas d'un O est alors coupé à plat). None = il faut une barre (A, H, N...).
    """
    w, bande = cfg.tenon_largeur / 2, 0.3
    s = 0.0
    while s <= cfg.plinthe_enfoncement + 1e-9:
        appui = affinity.translate(lettre, 0, -s).intersection(box(-w, 0, w, bande)).area / bande
        if appui >= cfg.plinthe_contact_min:
            return round(s, 2)
        s += 0.1
    return None


def _poche(nom, ilots, corps, cfg: Config):
    """
    Le prénom grossi du jeu constant, plus un supplément là où l'impression serre :
      - dans les boucles du prénom (e, a, o), qui sortent toujours un peu plus petites ;
      - autour des îlots raccordés (point du i, accents), petites formes toutes rondes.
    Constaté à l'impression sur un long prénom (le point du i et la boucle du e forçaient à 0,12).
    """
    j = cfg.jeu_poche
    poche = nom.buffer(j, join_style="round", quad_segs=6)
    ajouts = []
    if cfg.jeu_trous > 0:
        # Ce qui reste de lettre dans la boucle doit être assez large pour s'imprimer net (2 lignes de buse) :
        # sinon on creuse toute la boucle (la pointe de 1,3 mm dans le e de Marcellin, coupée par le bord du M).
        for p in composantes(nom):
            for trou in p.interiors:
                t = Polygon(trou)
                noyau = t.buffer(-(j + cfg.jeu_trous), join_style="round", quad_segs=6).intersection(corps)
                if noyau.buffer(-0.8).is_empty:
                    noyau = Polygon()
                ajouts.append(t.difference(noyau))
    if cfg.jeu_ilots > 0 and not ilots.is_empty:
        ajouts.append(ilots.buffer(j + cfg.jeu_ilots, join_style="round", quad_segs=6))
    return propre(unary_union([poche, *ajouts])) if ajouts else poche


def construire(prenom: str, cfg: Config) -> Piece:
    """Construit toutes les formes 2D d'un invité et mesure ce qui compte."""
    alertes: list[str] = []
    txt_init, lettre, reduction_lettre = forme_initiales(prenom, cfg)
    nom, infos = forme_prenom(prenom, cfg, lettre.bounds[2] - lettre.bounds[0])
    ilots = infos.pop("_ilots")
    avant = nom.bounds
    nom, aire, dy = placer_prenom(lettre, nom, infos["h_x"], cfg)
    ilots = affinity.translate(ilots, nom.bounds[0] - avant[0], nom.bounds[1] - avant[1])

    # --- plinthe + tenon : on passe dans le repère d'assemblage ---------------
    lx0, ly0, lx1, ly1 = lettre.bounds
    cx = (lx0 + lx1) / 2
    hp = cfg.plinthe_hauteur
    # On cale le bas de la lettre... sauf si elle a une queue qui descend bien sous la ligne de base
    # (le Q) : sinon c'est la queue qui se pose et toute la lettre flotte 10 mm trop haut.
    # Dans ce cas on cale le rond comme celui d'un O, et la queue plonge dans la plinthe (ou le socle).
    pied = max(ly0, -cfg.descente_max_ratio * (ly1 - ly0))
    if cfg.plinthe_mode == "si_besoin" and txt_init.upper() in cfg.plinthe_jambe.upper() and len(txt_init) == 1:
        # F, P : le tenon passe sous la jambe verticale (le plus large appui au sol), pas au milieu de la
        # lettre ; sinon la jambe flotte à côté du tenon et il faut une barre (« un E qui s'est pris un bus »).
        sol = composantes(lettre.intersection(box(-1e4, pied, 1e4, pied + 0.3)))
        if sol:
            jambe = max(sol, key=lambda c: c.area)
            cx = (jambe.bounds[0] + jambe.bounds[2]) / 2
    enfonce = _appui_sans_plinthe(affinity.translate(lettre, -cx, -pied), cfg) \
        if hp > 0 and cfg.plinthe_mode == "si_besoin" else None
    if enfonce is not None:
        # Pas de barre : la lettre se pose directement sur le socle, soudée au tenon par son pied
        # (pointe du M, bas du V, rond du O coupé à plat de `enfonce` mm).
        hp = 0.0
        decal = (-cx, -pied - enfonce)
        lettre = affinity.translate(lettre, *decal)
        nom = affinity.translate(nom, *decal)
        if lettre.bounds[1] < 0:
            lettre = propre(lettre.intersection(box(-1e4, 0, 1e4, 1e4)))
        elements = [lettre, _tenon(0.0, cfg)]
        w = cfg.tenon_largeur / 2
        if cfg.tenon_epaule:
            elements.append(_epaule(lettre, w))
        if cfg.plinthe_sabot > 0 and lettre.intersection(box(-w, 0, w, 0.3)).area / 0.3 < cfg.tenon_largeur - 0.2:
            # Pied plus étroit que la mortaise (pointe du M) : un petit sabot de la largeur du tenon
            # cache l'ouverture de la mortaise de chaque côté.
            elements.append(box(-w, 0, w, cfg.plinthe_sabot))
        corps = propre(unary_union(elements))
        col_tenon = 0.0
    elif hp > 0:
        bas = hp - cfg.plinthe_enfoncement                 # hauteur du bas de la lettre au-dessus du socle
        decal = (-cx, bas - pied)
        lettre = affinity.translate(lettre, *decal)
        nom = affinity.translate(nom, *decal)
        if lettre.bounds[1] < 0:                           # la lettre ne descend jamais sous le socle
            lettre = propre(lettre.intersection(box(-1e4, 0, 1e4, 1e4)))
        plinthe = _plinthe(lettre, cfg)
        corps = propre(unary_union([lettre, plinthe, _tenon(0.0, cfg)]))
        col_tenon = 0.0
    else:
        # Sans plinthe : le tenon monte jusqu'à trouver assez de matière sous le centre de la lettre
        decal = (-cx, -ly0)
        lettre = affinity.translate(lettre, *decal)
        nom = affinity.translate(nom, *decal)
        w = cfg.tenon_largeur / 2
        y, haut = 0.0, lettre.bounds[3]
        while y < haut and lettre.intersection(LineString([(-w, y), (w, y)])).length < 0.7 * min(
                2 * w, lx1 - lx0):
            y += 0.25
        col_tenon = round(y, 1)
        montant = box(-w, 0, w, y + 0.05) if y > 0 else Polygon()
        corps = propre(unary_union([lettre, montant, _tenon(0.0, cfg)]))
        if col_tenon > 4:
            alertes.append(f"sans plinthe, le tenon monte de {col_tenon} mm sous la lettre : activer la plinthe")
    ilots = affinity.translate(ilots, *decal)
    # La queue d'un g, d'un y... ne doit ni toucher le socle (y = 0) ni entamer la plinthe : on remonte le prénom
    # juste ce qu'il faut (cas des initiales composées, réduites : « Maud-Ange » -> M-A).
    plancher = hp + 0.5 if hp > 0 else 0.3
    if nom.bounds[1] < plancher:
        monte = plancher - nom.bounds[1]
        nom, ilots = affinity.translate(nom, 0, monte), affinity.translate(ilots, 0, monte)
        aire, dy = nom.intersection(lettre).area, dy + monte
    if corps.geom_type != "Polygon":
        corps, _ = raccorder_ilots(corps, cfg.recouvrement_initiales, "pont", 3.0)
        # le pont ne doit pas passer sous la lettre, à côté du tenon : il entrerait dans le socle
        rase = propre(unary_union([corps.intersection(box(-1e4, 0, 1e4, 1e4)), _tenon(0.0, cfg)]))
        if rase.geom_type != "Polygon":                     # le pont rasé ne relie plus : une barre posée sur le socle
            x0, x1 = corps.bounds[0], corps.bounds[2]
            pieds = rase.intersection(box(-1e4, 0, 1e4, 1.0))
            if not pieds.is_empty:
                x0, x1 = pieds.bounds[0], pieds.bounds[2]
            rase = propre(unary_union([rase, box(x0, 0, x1, max(hp, 2.0))]))
        corps = rase
        alertes.append("lettre en plusieurs morceaux : raccordée par un pont, à vérifier sur l'aperçu")

    # --- poche : prénom + jeu constant, limité à la lettre --------------------
    poche = _poche(nom, ilots, corps, cfg).intersection(corps)
    poche = propre(poche)
    dessus = propre(corps.difference(poche))
    # Lamelles de moins de 0,8 mm laissées entre la poche et le bord : inimprimables, on les retire.
    # (On ne touche qu'à celles qui longent la poche, pour garder les coins vifs de la lettre.)
    ouvert = dessus.buffer(-0.4).buffer(0.4)
    bord_poche = poche.buffer(0.05)
    lamelles = [c for c in composantes(propre(dessus.difference(ouvert))) if c.intersects(bord_poche)]
    if lamelles:
        dessus = propre(dessus.difference(unary_union(lamelles).buffer(0.005)))
    dessus = propre(dessus.simplify(0.01))                  # allège les fichiers sans toucher au jeu

    # --- mesures et alertes ---------------------------------------------------
    largeur_lettre = lettre.bounds[2] - lettre.bounds[0]
    infos.update(initiales=txt_init, recouvrement=round(aire, 1), decalage_y=round(dy, 1),
                 largeur_lettre=round(largeur_lettre, 1), reduction_lettre=round(reduction_lettre, 3),
                 hauteur_totale=round(max(corps.bounds[3], nom.bounds[3]), 1), col_tenon=col_tenon,
                 col_lettre=col_minimal(corps, 1.3), plinthe=hp)
    if infos["reduction"] < 0.75:
        alertes.append(f"prénom long : réduit à {infos['reduction'] * 100:.0f} % de la taille normale")
    if infos["col_min"] < cfg.prenom_col_min - 0.05:
        alertes.append(f"liaison fine dans le prénom ({infos['col_min']} mm) : à manipuler doucement")
    if part_traits_fins(nom, 0.9) > 0.08:
        alertes.append("traits très fins dans le prénom : police ou taille à revoir")
    if aire < cfg.recouvrement_min:
        alertes.append(f"peu de surface d'accroche ({aire:.0f} mm²) : colle conseillée")
    if reduction_lettre < 0.999:
        alertes.append(f"initiales larges : lettre réduite à {reduction_lettre * 100:.0f} %")
    if largeur_lettre > cfg.socle_largeur + 30:              # plus de 15 mm de débord de chaque côté
        alertes.append(f"lettre plus large que le socle ({largeur_lettre:.0f} mm contre {cfg.socle_largeur:.0f})")
    if nom.bounds[1] < hp + 1:
        alertes.append("le prénom descend jusqu'à la plinthe : remonter prenom_position_y")
    if infos["col_lettre"] < min(2.0, hp or 2.0):
        alertes.append(f"liaison fine dans la lettre ({infos['col_lettre']} mm)")
    return Piece(prenom, txt_init, nom_fichier(prenom, cfg), corps, lettre, dessus, poche, nom, infos, alertes)


# =============================================================================
# 7. SOLIDES 3D
# =============================================================================
def solide_lettre(p: Piece, cfg: Config) -> Manifold:
    """Lettre à plat : z = 0 sur le plateau, poche ouverte vers le haut."""
    T, prof = cfg.epaisseur_lettre, cfg.profondeur_poche
    return extruder(p.lettre, 0, T - prof) + extruder(p.dessus, T - prof, T)


def solide_lisere(p: Piece, cfg: Config) -> Manifold:
    """Liseré doré POSÉ SUR le prénom (validé sur une impression d'essai) : une bande de lisere_largeur qui suit
    tout le pourtour, bord extérieur aligné sur le bord du prénom (jamais plus large : le prénom et sa poche ne
    changent pas), de prenom_epaisseur à prenom_epaisseur + lisere_relief. Imprimé avec l'AMS."""
    bande = propre(p.nom.difference(p.nom.buffer(-cfg.lisere_largeur, join_style="round")))
    e = cfg.prenom_epaisseur
    return extruder(bande, e, e + cfg.lisere_relief)


def solide_prenom(p: Piece, cfg: Config) -> Manifold:
    """Prénom à plat : la face du dessous (z = 0) est celle qui entre dans la poche."""
    ep, r, h = cfg.prenom_epaisseur, cfg.pied_elephant, cfg.pied_elephant_hauteur
    if r <= 0 or h <= 0:
        return extruder(p.nom, 0, ep)
    pied = propre(p.nom.buffer(-r, join_style="round", quad_segs=4).simplify(0.01))
    return extruder(pied, 0, h) + extruder(p.nom, h, ep)


def _texte_centre(pol: Police, texte: str, h_capitale: float, largeur_max: float, pas: float):
    """Une ligne de texte, centrée sur l'origine, réduite si elle dépasse largeur_max."""
    ech = h_capitale / pol.h_capitale
    g = forme_texte(pol, texte, ech, pas)
    if g.is_empty:
        return g
    if g.bounds[2] - g.bounds[0] > largeur_max:
        ech *= largeur_max / (g.bounds[2] - g.bounds[0])
        g = forme_texte(pol, texte, ech, pas)
    x0, _, x1, _ = g.bounds
    return affinity.translate(g, -(x0 + x1) / 2, -(pol.h_capitale * ech) / 2)


COEUR = "♥"


def forme_coeur(hauteur: float, n: int = 160) -> Polygon:
    """Un cœur plein dessiné par le code (courbe classique en sinus), centré sur l'origine, haut de `hauteur` mm.
    Pas de police de symboles ni d'emoji : le dessin est le même partout et se règle au dixième de mm."""
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    x = 16 * np.sin(t) ** 3
    y = 13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t)
    k = hauteur / (y.max() - y.min())
    return Polygon(np.column_stack([x * k, (y - (y.max() + y.min()) / 2) * k]))


def _texte_mixte(pol: Police, texte: str, ech: float, pas: float, autre: tuple | None):
    """Texte en une police, sauf les lettres de autre = (lettres, Police) prises dans l'autre police, à la même
    hauteur de capitale. Les morceaux se suivent selon l'avance de chaque police (pas selon leur encombrement),
    pour garder l'espacement naturel."""
    if not autre or not any(c in autre[0] for c in texte):
        return forme_texte(pol, texte, ech, pas)
    lettres, pol2 = autre
    ech2 = ech * pol.h_capitale / pol2.h_capitale
    morceaux, x, debut = [], 0.0, 0
    for i in range(1, len(texte) + 1):
        if i == len(texte) or (texte[i] in lettres) != (texte[debut] in lettres):
            bout = texte[debut:i]
            p, e = (pol2, ech2) if bout[0] in lettres else (pol, ech)
            morceaux.append(affinity.translate(forme_texte(p, bout, e, pas), x, 0))
            x += p.avance(bout) * e
            debut = i
    return propre(unary_union(morceaux))


def forme_ligne(texte: str, nom_police: str, graisse: int, h_capitale: float, epaississement: float,
                largeur_max: float, cfg: Config, autre: tuple[str, str] | None = None):
    """Une ligne gravée, centrée en x, ligne de base en y = 0. Les ♥ deviennent des cœurs dessinés, centrés
    sur la mi-hauteur des capitales. Le tracé est épaissi de `epaississement` ; la ligne est réduite si,
    épaissie, elle dépasse largeur_max. autre = (lettres, fichier de police) : ces lettres-là viennent d'une
    autre police (le J de Parisienne, qui ressemble à un G)."""
    pol = police(nom_police, graisse)
    pas = min(cfg.pas_courbe, 0.05)
    ech = h_capitale / pol.h_capitale
    autre = (autre[0], police(autre[1])) if autre and autre[0] and autre[1] else None
    morceaux, x = [], 0.0
    for i, bout in enumerate(texte.split(COEUR)):
        if i > 0:                                        # un cœur entre deux bouts de texte
            c = forme_coeur(cfg.coeur_hauteur)
            l = c.bounds[2] - c.bounds[0]
            x += cfg.coeur_espace
            morceaux.append(affinity.translate(c, x + l / 2, h_capitale / 2))
            x += l + cfg.coeur_espace
        bout = bout.strip()
        if bout:
            g = _texte_mixte(pol, bout, ech, pas, autre)
            morceaux.append(affinity.translate(g, x - g.bounds[0], 0))
            x += g.bounds[2] - g.bounds[0]
    g = propre(unary_union(morceaux))
    if g.is_empty:
        return g
    # On réduit AVANT d'épaissir : réduire après rétrécirait aussi l'épaississement, et le trait redeviendrait
    # trop fin pour la buse (piège rencontré avec Parisienne).
    x0, _, x1, _ = g.bounds
    utile = largeur_max - 2 * epaississement
    if x1 - x0 > utile:
        g = affinity.scale(g, utile / (x1 - x0), utile / (x1 - x0), origin=(0, 0))
    if epaississement > 0:
        g = propre(g.buffer(epaississement, quad_segs=8).simplify(0.01))
    x0, _, x1, _ = g.bounds
    return affinity.translate(g, -(x0 + x1) / 2, 0)


def forme_gravure(cfg: Config):
    """Les lignes gravées sur le pupitre, centrées sur l'origine (y vers le haut de la pente).
    Elles s'empilent sur leur VRAI tracé (jambages et boucles compris) : socle_interligne est le blanc réel."""
    utile = cfg.socle_largeur - 2 * cfg.socle_marge
    autre = (cfg.lettres_autre_police_ligne1, cfg.autre_police_ligne1)
    lignes = [(t, cfg.police_ligne1, cfg.graisse_ligne1, cfg.socle_hauteur_ligne1, cfg.epaississement_ligne1, autre)
              for t in cfg.socle_ligne1.split("\n")]
    lignes.append((cfg.socle_ligne2, cfg.police_ligne2, cfg.graisse_ligne2, cfg.socle_hauteur_ligne2,
                   cfg.epaississement_ligne2, None))
    formes, y = [], 0.0
    for t, pol, gr, h, ep, aut in lignes:
        if not t.strip():
            continue
        g = forme_ligne(t, pol, gr, h, ep, utile, cfg, aut)
        g = affinity.translate(g, 0, y - g.bounds[3])           # le haut de cette ligne sous la précédente
        formes.append(g)
        y = g.bounds[1] - cfg.socle_interligne
    if not formes:
        return Polygon()
    g = propre(unary_union(formes))
    x0, y0, x1, y1 = g.bounds
    return affinity.translate(g, -(x0 + x1) / 2, -(y0 + y1) / 2)


def _retrait_conge(cfg: Config) -> float:
    """Longueur de pente (et de face avant) mangée par le congé de l'arête avant."""
    return _rayon_avant(cfg) * math.tan(math.radians(90 - cfg.angle_chanfrein) / 2)


def _rayon_avant(cfg: Config) -> float:
    """Rayon de l'arête face avant / pente : le congé avant, ou l'arrondi général s'il est plus grand."""
    return max(cfg.socle_conge, cfg.socle_arrondi)


def _retrait_haut(cfg: Config) -> float:
    """Longueur de pente mangée en haut par l'arrondi de l'arête pente / plat (socle_arrondi seulement)."""
    return cfg.socle_arrondi * math.tan(math.radians(cfg.angle_chanfrein) / 2)


def _socle_arrondi(cfg: Config) -> Manifold:
    """
    Socle aux arêtes arrondies (rayon socle_arrondi) (« casser le côté pointu ») ;
    1 mm validé à l'impression et contre un modèle CAO. Le profil pupitre (congé avant compris) est convexe : le socle est
    la somme de Minkowski du pupitre rentré de r et d'un « noyau » convexe, c.-à-d. l'enveloppe convexe du noyau
    posé à chaque sommet. Le noyau : demi-sphère de rayon r en haut (arêtes arrondies, congé avant gardé à son
    rayon), en bas un cylindre terminé par un cône à 45° (chanfrein socle_chanfrein_dessous). Le DESSOUS n'est
    jamais arrondi : un arrondi posé sur le plateau serait en porte-à-faux et décollerait ; un chanfrein à 45°
    s'imprime sans souci. Les coins vus de dessus sont, eux, arrondis.
    """
    W, D, r, c = cfg.socle_largeur, cfg.socle_profondeur, cfg.socle_arrondi, cfg.socle_chanfrein_dessous
    hb_, plat = cfg.socle_hauteur_arriere, cfg.socle_plat
    profil = Polygon([(0, 0), (D, 0), (D, hb_), (D - plat, hb_), *_arrondi_avant(cfg, rayon=_rayon_avant(cfg))])
    rentre = profil.buffer(-r, join_style="mitre")
    n = 48
    demi = Manifold.sphere(r, n).trim_by_plane((0, 0, 1), 0.0).to_mesh().vert_properties[:, :3]
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    cercle = np.column_stack([np.cos(a), np.sin(a), np.zeros(n)])
    noyau = [demi, cercle * r + (0, 0, -(r - c))]
    noyau.append(cercle * (r - c) + (0, 0, -r) if r - c > 1e-6 else np.array([[0.0, 0.0, -r]]))
    noyau = np.vstack(noyau)
    pts = [noyau + (x, y, z) for y, z in list(rentre.exterior.coords)[:-1] for x in (-W / 2 + r, W / 2 - r)]
    return Manifold.hull_points(np.vstack(pts))


def _arrondi_avant(cfg: Config, n: int = 24, rayon: float | None = None) -> list:
    """Sommets du profil (y, z) entre la face avant et la pente : un coin vif, ou un arc de rayon socle_conge
    (l'arête sous la date faisait saillant)."""
    hf, r = cfg.socle_hauteur_avant, cfg.socle_conge if rayon is None else rayon
    if r <= 0:
        return [(0, hf)]
    a, t = math.radians(cfg.angle_chanfrein), _retrait_conge(cfg)
    cy, cz = r, hf - t                                   # centre de l'arc, à r de la face avant
    debut = math.pi                                      # point de tangence sur la face avant (0, hf - t)
    fin = math.atan2(hf + t * math.sin(a) - cz, t * math.cos(a) - cy)   # tangence sur la pente
    # le profil tourne dans le sens direct : on descend la pente, puis la face avant -> de `fin` à `debut`
    return [(cy + r * math.cos(fin + (debut - fin) * k / n), cz + r * math.sin(fin + (debut - fin) * k / n))
            for k in range(n + 1)]


def mesures_gravure(cfg: Config, g=None) -> dict:
    """Ce qui compte pour juger la gravure : taille du bloc, blancs restants, trait le plus fin.
    `pente` = la partie plane de la pente, au-dessus du congé avant."""
    g = forme_gravure(cfg) if g is None else g
    pente = math.hypot(cfg.socle_profondeur - cfg.socle_plat,
                       cfg.socle_hauteur_arriere - cfg.socle_hauteur_avant) - _retrait_conge(cfg) - _retrait_haut(cfg)
    if g.is_empty:
        return dict(largeur=0.0, hauteur=0.0, pente=round(pente, 1), marge_cotes=cfg.socle_largeur / 2,
                    marge_pente=pente / 2, trait_min=0.0)
    x0, y0, x1, y1 = g.bounds
    return dict(largeur=round(x1 - x0, 1), hauteur=round(y1 - y0, 1), pente=round(pente, 1),
                marge_cotes=round((cfg.socle_largeur - (x1 - x0)) / 2, 1),
                marge_pente=round((pente - (y1 - y0)) / 2, 1), trait_min=trait_le_plus_fin(g))


def sur_la_pente(outil: Manifold, cfg: Config) -> Manifold:
    """Pose un outil (ou une pièce) dessiné à plat, dessus en z = 0, au centre de la partie plane de la pente du
    socle. Sert à creuser la poche de la plaquette et la gravure, et à poser la plaquette dans les aperçus."""
    D, plat = cfg.socle_profondeur, cfg.socle_plat
    a, t = math.radians(cfg.angle_chanfrein), (_retrait_conge(cfg) - _retrait_haut(cfg)) / 2
    return outil.rotate((cfg.angle_chanfrein, 0, 0)).translate(
        (0, (D - plat) / 2 + t * math.cos(a), (cfg.socle_hauteur_avant + cfg.socle_hauteur_arriere) / 2
         + t * math.sin(a)))


def solide_socle(cfg: Config) -> tuple[Manifold, list]:
    """
    Socle pupitre, posé sur son fond. Repère : x = largeur (centré), y = profondeur
    (0 = face avant, côté invité), z = hauteur.
    """
    alertes = []
    W, D = cfg.socle_largeur, cfg.socle_profondeur
    hb_, hf, plat = cfg.socle_hauteur_arriere, cfg.socle_hauteur_avant, cfg.socle_plat
    if cfg.socle_arrondi > 0:
        socle = _socle_arrondi(cfg)
    else:
        profil = Polygon([(0, 0), (D, 0), (D, hb_), (D - plat, hb_), *_arrondi_avant(cfg)])  # plan (y, z)
        # extrusion le long de x : (a, b, c) = (y, z, x) -> (x, y, z)
        socle = extruder(profil, 0, W).transform([[0, 0, 1, -W / 2], [1, 0, 0, 0], [0, 1, 0, 0]])

    # --- mortaise : tenon + jeu tout autour, avec un petit chanfrein d'entrée --
    mw = cfg.tenon_largeur / 2 + cfg.jeu_mortaise
    mt = cfg.epaisseur_lettre / 2 + cfg.jeu_mortaise
    yc = D - plat / 2
    prof = cfg.tenon_longueur + cfg.mortaise_surprofondeur
    mortaise = extruder(box(-mw, yc - mt, mw, yc + mt), hb_ - prof, hb_ + 1)
    c = cfg.mortaise_chanfrein
    if c > 0:
        pts = [(sx * (mw + (c if z else 0)), yc + sy * (mt + (c if z else 0)), hb_ - c + z * (c + 0.01))
               for z in (0, 1) for sx in (-1, 1) for sy in (-1, 1)]
        mortaise += Manifold.hull_points(pts)
    socle -= mortaise

    # --- ou bien la poche de la plaquette en relief --------------------------
    if cfg.socle_decor == "plaquette":
        contour = forme_plaquette(cfg.plaquette_modele, cfg.plaquette_largeur, cfg.plaquette_hauteur)[0]
        poche = contour.buffer(cfg.jeu_plaquette, quad_segs=8)      # décalage constant, jamais une échelle
        # parois perpendiculaires à la pente : en surplomb de angle_chanfrein (~33°) seulement, pas de support
        return socle - sur_la_pente(extruder(poche, -cfg.plaquette_fond, 1.0), cfg), alertes

    # --- gravure sur la pente -------------------------------------------------
    g = forme_gravure(cfg)
    if not g.is_empty:
        m = mesures_gravure(cfg, g)
        if m["marge_pente"] < cfg.socle_marge_pente:
            alertes.append(f"socle : le texte gravé est trop haut pour la pente ({m['hauteur']} mm sur "
                           f"{m['pente']}) : réduire les hauteurs de ligne ou l'interligne")
        if m["trait_min"] < cfg.gravure_trait_min:
            alertes.append(f"socle : trait de gravure de {m['trait_min']} mm, plus fin que {cfg.gravure_trait_min} "
                           "(augmenter l'épaississement, ou une police plus grasse)")
        if cfg.socle_arrondi > 0 and m["marge_cotes"] < cfg.socle_arrondi:
            alertes.append(f"socle : le texte gravé mord sur l'arrondi des côtés (blanc de {m['marge_cotes']} mm "
                           f"pour un arrondi de {cfg.socle_arrondi}) : augmenter socle_marge")
        # centré sur la partie plane de la pente, entre le congé du bas et l'arrondi du haut
        socle -= sur_la_pente(extruder(g, -cfg.gravure_profondeur, 0.5), cfg)
    return socle, alertes


def assembler(p: Piece, cfg: Config) -> tuple[Manifold, Manifold]:
    """Lettre et prénom debout dans le socle (repère du socle), pour les contrôles et les rendus."""
    T = cfg.epaisseur_lettre
    lettre = debout(solide_lettre(p, cfg), cfg)
    nom = debout(solide_prenom(p, cfg).translate((0, 0, T - cfg.profondeur_poche)), cfg)
    return lettre, nom


def debout(m: Manifold, cfg: Config) -> Manifold:
    """Une pièce de la lettre (à plat, repère d'impression) mise debout dans la mortaise, repère du socle :
    (x, y, z à plat) -> (x, -z, y), la face du dessus regarde l'invité. Pour le prénom et son liseré, monter
    d'abord de epaisseur_lettre - profondeur_poche (fond de la poche)."""
    yc = cfg.socle_profondeur - cfg.socle_plat / 2
    return m.rotate((90, 0, 0)).translate((0, yc + cfg.epaisseur_lettre / 2, cfg.socle_hauteur_arriere))


def solides_calibration(cfg: Config) -> dict[str, Manifold]:
    """Pièces de test : une série de mortaises et de poches avec des jeux croissants."""
    jeux = list(cfg.calibration_jeux)
    pol_s = police(cfg.police_etiquettes, cfg.graisse_etiquettes)
    res: dict[str, Manifold] = {}

    def etiquette(j: float):
        return _texte_centre(pol_s, f"{round(j * 100):02d}", 4.0, 30, 0.1)

    # 1) bloc de mortaises (s'imprime comme le socle) + 2) tenon témoin (à plat, comme la lettre)
    pas_x = cfg.tenon_largeur + 8
    L, P, H = pas_x * len(jeux), 18.0, cfg.tenon_longueur + cfg.mortaise_surprofondeur + 3
    bloc = extruder(box(0, 0, L, P), 0, H)
    for i, j in enumerate(jeux):
        cx = pas_x * (i + 0.5)
        mw, mt = cfg.tenon_largeur / 2 + j, cfg.epaisseur_lettre / 2 + j
        bloc -= extruder(box(cx - mw, P - 5 - mt, cx + mw, P - 5 + mt), 3, H + 1)
        bloc -= extruder(affinity.translate(etiquette(j), cx, 4.5), H - 0.6, H + 1)
    res["calibration_mortaises"] = bloc
    poignee = box(-14, 0, 14, 18)
    res["calibration_tenon"] = extruder(propre(unary_union([poignee, _tenon(0.0, cfg)])), 0, cfg.epaisseur_lettre)

    # 3) plaque de poches (à plat) + 4) prénom témoin
    pol_p = police(cfg.police_prenom, cfg.graisse_prenom)
    em = cfg.hauteur_lettre * cfg.prenom_taille_ratio
    mot = forme_texte(pol_p, cfg.calibration_mot, em / pol_p.upem, cfg.pas_courbe)
    mot, _ = raccorder_ilots(mot, cfg.ilot_recouvrement, cfg.ilot_mode, cfg.pont_largeur, tout_droit=cfg.ilot_tout_droit,
                             tout_droit_aire_max=cfg.ilot_tout_droit_aire_max)
    x0, y0, x1, y1 = mot.bounds
    mot = affinity.translate(mot, -x0, -y0)
    mw, mh = x1 - x0, y1 - y0
    pas_y = mh + 6
    plaque_w, plaque_h = mw + 22, pas_y * len(jeux) + 2
    fond = 1.5
    plaque = extruder(box(0, 0, plaque_w, plaque_h), 0, fond + cfg.profondeur_poche)
    for i, j in enumerate(jeux):
        oy = 4 + pas_y * i
        poche = affinity.translate(mot, 16, oy).buffer(j, join_style="round")
        plaque -= extruder(poche, fond, fond + cfg.profondeur_poche + 1)
        plaque -= extruder(affinity.translate(etiquette(j), 8, oy + mh / 2),
                           fond + cfg.profondeur_poche - 0.6, fond + cfg.profondeur_poche + 1)
    res["calibration_poches"] = plaque
    temoin = Piece("", "", "", Polygon(), Polygon(), Polygon(), Polygon(), mot, {}, [])
    res["calibration_prenom"] = solide_prenom(temoin, cfg)
    return res


def solides_essai_jeu(prenom: str, cfg: Config, jeux: list[float]) -> dict[str, Manifold]:
    """Essai en conditions réelles : la lettre d'un vrai prénom avec plusieurs jeux de poche, et UN prénom.
    Chaque lettre porte son jeu en centièmes (« 10 », « 12 ») gravé sur le dessus du tenon : caché une fois
    dans le socle, sans effet sur l'emboîtement, et impossible de confondre les deux lettres."""
    pol = police(cfg.police_etiquettes, cfg.graisse_etiquettes)
    res: dict[str, Manifold] = {}
    p = None
    for j in jeux:
        c = replace(cfg, jeu_poche=j)
        p = construire(prenom, c)
        lettre = solide_lettre(p, c)
        h = min(5.0, cfg.tenon_longueur - 2 * cfg.tenon_biseau - 2)
        txt = affinity.translate(_texte_centre(pol, f"{round(j * 100):02d}", h, cfg.tenon_largeur - 4, 0.1),
                                 0, -cfg.tenon_longueur / 2)
        lettre -= extruder(txt, cfg.epaisseur_lettre - 0.4, cfg.epaisseur_lettre + 1)
        res[f"{p.fichier}_lettre_poche{round(j * 100):03d}"] = lettre
    res[f"{p.fichier}_prenom"] = solide_prenom(p, cfg)
    return res


def solide_plaquette_gravure(cfg: Config, numero: int, marge: float = 2.0, base: float = 1.2) -> Manifold:
    """
    Plaquette d'essai de la gravure : la ligne 1 seule (« Camille & Antoine »), gravée sur une face inclinée
    EXACTEMENT comme la pente du socle. Une plaque à plat graverait beaucoup plus net que la vraie pente (pas de
    marches de couches) et tromperait le choix. Le numéro est gravé au dos (face verticale), lisible de derrière.
    Repère : posée sur le plateau, face inclinée vers l'avant (y = 0) ; largeur = celle du socle.
    """
    W, a = cfg.socle_largeur, math.radians(cfg.angle_chanfrein)
    lignes = [l for l in cfg.socle_ligne1.split("\n") if l.strip()]
    g = propre(unary_union([affinity.translate(
        forme_ligne(l, cfg.police_ligne1, cfg.graisse_ligne1, cfg.socle_hauteur_ligne1, cfg.epaississement_ligne1,
                    W - 2 * cfg.socle_marge, cfg), 0, -i * (cfg.socle_hauteur_ligne1 * 1.6)) for i, l in enumerate(lignes)]))
    x0, y0, x1, y1 = g.bounds
    g = affinity.translate(g, -(x0 + x1) / 2, -(y0 + y1) / 2)
    L = (y1 - y0) + 2 * marge                                  # longueur de pente
    Lc, Ls = L * math.cos(a), L * math.sin(a)
    profil = Polygon([(0, 0), (Lc, 0), (Lc, base + Ls), (0, base)])
    corps = extruder(profil, 0, W).transform([[0, 0, 1, -W / 2], [1, 0, 0, 0], [0, 1, 0, 0]])
    outil = extruder(g, -cfg.gravure_profondeur, 0.5).rotate((cfg.angle_chanfrein, 0, 0)).translate(
        (0, Lc / 2, base + Ls / 2))
    corps -= outil
    # numéro au dos, en miroir pour se lire de derrière
    pol = police(cfg.police_etiquettes, cfg.graisse_etiquettes)
    h = min(5.0, base + Ls - 2.0)
    num = affinity.scale(_texte_centre(pol, str(numero), h, 20, 0.1), -1, 1, origin=(0, 0))
    # rotation de 90° autour de x : (x, y, z) -> (x, -z, y) ; le chiffre debout, creusé de 0,6 mm dans le dos
    num = extruder(affinity.translate(num, 0, (base + Ls) / 2), -1.0, 0.6).rotate((90, 0, 0))
    return corps - num.translate((0, Lc, 0))


def solide_echantillon_polices(cfg: Config, polices: list, epaisseur: float = 1.6, ecart: float = 3.0,
                               marge: float = 3.0, colonne: float = 10.0) -> Manifold:
    """
    Échantillonneur À PLAT (le moins de matière possible) : la ligne 1 dans chaque police,
    l'une sous l'autre, gravée de gravure_profondeur dans une plaque à peine plus épaisse, numéro à gauche.
    polices = [(fichier, hauteur du H, épaississement)]. À plat, la gravure sort plus nette que sur la pente :
    l'échantillon sert à comparer les polices entre elles, pas à juger le rendu final.
    """
    largeur = cfg.socle_largeur - 2 * cfg.socle_marge
    pol_num = police(cfg.police_etiquettes, cfg.graisse_etiquettes)
    formes, y = [], 0.0
    for i, (fichier, h, ep) in enumerate(polices, 1):
        g = forme_ligne(cfg.socle_ligne1.replace("\n", " "), fichier, 0, h, ep, largeur, cfg)
        g = affinity.translate(g, colonne + largeur / 2, y - g.bounds[3])
        num = _texte_centre(pol_num, str(i), 5.0, colonne - 2, 0.1)
        num = affinity.translate(num, colonne / 2 - 1, (g.bounds[1] + g.bounds[3]) / 2)
        formes += [g, num]
        y = g.bounds[1] - ecart
    tout = propre(unary_union(formes))
    x0, y0, x1, y1 = tout.bounds
    plaque = box(x0 - marge, y0 - marge, x1 + marge, y1 + marge)
    return extruder(plaque, 0, epaisseur) - extruder(tout, epaisseur - cfg.gravure_profondeur, epaisseur + 1)


def caler_sur_couches(z: float, premiere: float, couche: float) -> float:
    """Ramène une hauteur sur la FIN d'une couche d'impression. Une frontière de pièce (couleur / blanc, dessus)
    qui tombe au milieu d'une couche est coupée pile dessus par le trancheur, qui sort alors des éclats au
    hasard (vu avec la buse 0,2 : 1re couche 0,10, puis 0,12 -> milieux à 1,00 et 1,60 mm)."""
    if z <= premiere:
        return premiere
    return round(premiere + max(1, round((z - premiere) / couche)) * couche, 4)


def solides_essai_plaquettes(cfg: Config, largeur: float = 66.0, marge: float = 2.0, fond: float = 1.6,
                             couche: float = 0.6, ecart: float = 8.0, premiere_couche: float = 0.10,
                             hauteur_couche: float = 0.12) -> dict[str, Manifold]:
    """
    Trois plaquettes bicolores (texte du socle, lignes 1 et 2), sur UN plateau, rangées
    d'avant en arrière :
      1. relief     : fond blanc, texte en couleur posé dessus (`couche` mm) ; 1 seul changement de couleur ;
      2. affleurant : imprimée FACE SUR LE PLATEAU, texte en couleur dans les premières couches, au même niveau
                      que le blanc ; texte en miroir pour se lire une fois retournée ;
      3. creusé     : dessous en couleur, dessus blanc percé du texte : on voit le fond coloré au creux de la
                      gravure ; 1 seul changement de couleur.
    Retourne {"blanc": ..., "couleur": ...} : deux fichiers à charger ensemble comme UN objet à deux pièces.
    Toutes les hauteurs sont calées sur la fin d'une couche (premiere_couche, hauteur_couche : ceux du profil
    de tranchage ; par défaut buse 0,2, 0,10 puis 0,12).
    """
    cale = lambda z: caler_sur_couches(z, premiere_couche, hauteur_couche)
    haut = cale(fond)
    couche = cale(haut + couche) - haut                  # le relief finit lui aussi sur une fin de couche
    fond_couleur = cale(fond - couche) if cale(fond - couche) < haut else haut - hauteur_couche
    c = replace(cfg, socle_largeur=largeur, socle_marge=marge)
    g = forme_gravure(c)
    x0, y0, x1, y1 = g.bounds
    L = (y1 - y0) + 2 * marge
    plaque = box(-largeur / 2, -L / 2, largeur / 2, L / 2)
    blanc, couleur = [], []
    for i in range(3):
        dy = i * (L + ecart)
        p, t = affinity.translate(plaque, 0, dy), affinity.translate(g, 0, dy)
        if i == 0:                                           # relief
            blanc.append(extruder(p, 0, haut))
            couleur.append(extruder(t, haut, haut + couche))
        elif i == 1:                                         # affleurant, face sur le plateau
            tm = affinity.scale(t, -1, 1, origin=(0, dy))
            couleur.append(extruder(tm, 0, cale(couche)))
            blanc.append(extruder(p, 0, haut) - extruder(tm, -1, cale(couche)))
        else:                                                # creusé, fond coloré
            couleur.append(extruder(p, 0, fond_couleur))
            blanc.append(extruder(p, fond_couleur, haut) - extruder(t, fond_couleur - 1, haut + 1))
    return {"blanc": sum(blanc[1:], blanc[0]), "couleur": sum(couleur[1:], couleur[0])}


MODELES_PLAQUETTE = {2: "coins de tableau", 3: "biseautée + filet", 4: "arrondie + clous",
                     5: "tableau + filet + clous",
                     7: "tableau + filet",  # numéros historiques des formes ; 7 = la 5 sans
                                            # clous, même contour : entre dans la poche 5
                     8: "arrondie", 9: "ovale", 10: "ovale + filet"}   # formes simples ajoutées avec l'interface


def forme_plaquette(modele: int, largeur: float, hauteur: float, arrondi_vif: float = 0.5):
    """
    Contour d'une plaquette et son décor en 2e couleur (filet, clous), centrés sur l'origine, + la zone où le
    texte doit tenir (largeur, hauteur). Les angles saillants sont arrondis de `arrondi_vif` : un angle vif
    ne rentre pas dans une poche imprimée (la buse arrondit les angles rentrants) et fait moins « découpé ».
    """
    W, H = largeur, hauteur
    rect = box(-W / 2, -H / 2, W / 2, H / 2)
    coins = [(sx * W / 2, sy * H / 2) for sx in (-1, 1) for sy in (-1, 1)]
    decor = Polygon()
    if modele not in MODELES_PLAQUETTE:
        raise ValueError(f"plaquette_modele {modele} inconnu (au choix : {', '.join(map(str, MODELES_PLAQUETTE))})")
    if modele in (9, 10):                                  # ovale : une ellipse qui touche les quatre bords
        contour = affinity.scale(Point(0, 0).buffer(1.0, quad_segs=64), W / 2, H / 2)
    elif modele in (2, 5, 7):                              # coins creusés en quart de rond
        r = 3.5
        contour = rect.difference(unary_union([Point(c).buffer(r, quad_segs=24) for c in coins]))
    elif modele == 3:                                      # coins coupés en biais
        c = 3.5
        contour = Polygon([(-W/2 + c, -H/2), (W/2 - c, -H/2), (W/2, -H/2 + c), (W/2, H/2 - c),
                           (W/2 - c, H/2), (-W/2 + c, H/2), (-W/2, H/2 - c), (-W/2, -H/2 + c)])
    else:                                                  # coins arrondis
        contour = box(-W / 2 + 3.5, -H / 2 + 3.5, W / 2 - 3.5, H / 2 - 3.5).buffer(3.5, quad_segs=24)
    contour = contour.buffer(-arrondi_vif, quad_segs=8).buffer(arrondi_vif, quad_segs=8)
    zone = (W - 2 * 3.0, H - 2 * 2.0)
    if modele in (9, 10):                                  # le texte tient dans le rectangle inscrit dans l'ovale
        zone = (W * 0.78 - 2.0, H * 0.62 - 1.0)
    if modele in (3, 5, 7, 10):                            # filet de 0,8 qui suit le bord, à 1,3 du bord
        joint = "mitre" if modele == 3 else "round"
        decor = contour.buffer(-1.3, join_style=joint).difference(contour.buffer(-2.1, join_style=joint))
        zone = (W - 2 * 4.5, H - 2 * 3.3) if modele != 10 else (W * 0.78 - 5.0, H * 0.62 - 3.0)
    if modele == 4:                                        # 4 clous de 1,8 dans les coins
        decor = unary_union([Point(sx * (W / 2 - 2.8), sy * (H / 2 - 2.8)).buffer(0.9, quad_segs=16)
                             for sx in (-1, 1) for sy in (-1, 1)])
        zone = (W - 2 * 4.9, H - 2 * 2.0)
    if modele == 5:                                        # un clou de 2,2 posé sur le filet, au creux de chaque coin
        d = (3.5 + 1.7) / math.sqrt(2)
        decor = unary_union([decor] + [Point(cx - math.copysign(d, cx), cy - math.copysign(d, cy)).buffer(
            1.1, quad_segs=16) for cx, cy in coins])
    return propre(contour), propre(decor), zone


def tailles_texte_socle(cfg: Config) -> list[dict]:
    """La hauteur de capitale RÉELLE de chaque ligne du socle, une fois le texte réduit pour tenir (largeur de la
    pente, ou de la zone de la plaquette) : [{texte, voulu, reel}] en mm. Sert à prévenir quand un texte long
    devient illisible (« Mariage de Zoé & Hugo — 12.09.2026 » finit à 2 mm)."""
    lignes = [(t, cfg.police_ligne1, cfg.graisse_ligne1, cfg.socle_hauteur_ligne1, cfg.epaississement_ligne1,
               (cfg.lettres_autre_police_ligne1, cfg.autre_police_ligne1)) for t in cfg.socle_ligne1.split("\n")]
    lignes.append((cfg.socle_ligne2, cfg.police_ligne2, cfg.graisse_ligne2, cfg.socle_hauteur_ligne2,
                   cfg.epaississement_ligne2, None))
    lignes = [l for l in lignes if l[0].strip()]
    if not lignes:
        return []
    k, c = 1.0, cfg
    if cfg.socle_decor == "plaquette":                   # même réduction que gravure_dans_zone (hauteur de la zone)
        zone = forme_plaquette(cfg.plaquette_modele, cfg.plaquette_largeur, cfg.plaquette_hauteur)[2]
        largeur = zone[0]
        for _ in range(12):
            c = replace(cfg, socle_largeur=zone[0], socle_marge=0.0, socle_hauteur_ligne1=cfg.socle_hauteur_ligne1 * k,
                        socle_hauteur_ligne2=cfg.socle_hauteur_ligne2 * k, coeur_hauteur=cfg.coeur_hauteur * k,
                        socle_interligne=cfg.socle_interligne * k)
            g = forme_gravure(c)
            h = g.bounds[3] - g.bounds[1] if not g.is_empty else 0
            if h <= zone[1] + 0.01:
                break
            k *= zone[1] / h * 0.995
    else:
        largeur = cfg.socle_largeur - 2 * cfg.socle_marge
    res = []
    for t, pol, gr, h, ep, aut in lignes:
        brut = forme_ligne(t, pol, gr, h * k, 0.0, 1e6, c, aut if aut and aut[0] and aut[1] else None)
        w = brut.bounds[2] - brut.bounds[0] if not brut.is_empty else 0
        s = min(1.0, (largeur - 2 * ep) / w) if w else 1.0
        res.append(dict(texte=t.strip(), voulu=round(h, 2), reel=round(h * k * s, 2)))
    return res


def gravure_dans_zone(cfg: Config, zone: tuple[float, float]):
    """Le texte du socle réduit pour tenir dans la zone (largeur, hauteur). On réduit les TAILLES de la config
    (puis la gravure est recalculée et épaissie) : réduire le tracé fini amincirait le trait.
    Si le texte réduit passe sous gravure_trait_min, les deux lignes sont épaissies un peu plus, par pas de 0,02."""
    k, ep, g = 1.0, 0.0, Polygon()
    for _ in range(12):
        c = replace(cfg, socle_largeur=zone[0], socle_marge=0.0, epaississement_ligne1=cfg.epaississement_ligne1 + ep,
                    epaississement_ligne2=cfg.epaississement_ligne2 + ep,
                    socle_hauteur_ligne1=cfg.socle_hauteur_ligne1 * k, socle_hauteur_ligne2=cfg.socle_hauteur_ligne2 * k,
                    coeur_hauteur=cfg.coeur_hauteur * k, socle_interligne=cfg.socle_interligne * k)
        g = forme_gravure(c)
        h = g.bounds[3] - g.bounds[1]
        if h > zone[1] + 0.01:
            k *= zone[1] / h * 0.995
        elif trait_le_plus_fin(g) < cfg.gravure_trait_min and ep < 0.1:
            ep = round(ep + 0.02, 3)
        else:
            break
    return g


def solides_essai_poches(cfg: Config, modeles=(2, 3, 4, 5), largeur: float = 64.0, hauteur: float = 23.0,
                         jeu: float = 0.12, fond: float = 1.6, relief: float = 0.6, plancher: float = 0.8,
                         rebord: float = 4.0, colonne: float = 8.0, ecart: float = 6.0,
                         premiere_couche: float = 0.20, hauteur_couche: float = 0.20) -> dict:
    """
    Essai des poches : une plaque plate avec une POCHE par forme de plaquette, et à côté les plaquettes en
    relief (fond blanc, texte + décor en couleur), à la taille définitive qui rentre dans la pente du socle.
    La poche = le contour de la plaquette agrandi de `jeu` (décalage constant), profonde de l'épaisseur du blanc :
    plaquette enfoncée, le blanc arrive au ras de la plaque et seul le relief dépasse. Une encoche au milieu du
    bas de chaque poche, plus profonde que la plaquette, sert à la ressortir avec l'ongle. Numéro gravé à gauche.
    Hauteurs calées sur les couches (buse 0,4, profil 0.20 Standard : 0,20 partout).
    Retourne {"blanc": plaque + fonds des plaquettes, "couleur": reliefs, "textes": {modèle: gravure}}.
    """
    cale = lambda z: caler_sur_couches(z, premiere_couche, hauteur_couche)
    fond, plancher = cale(fond), cale(plancher)
    relief = cale(fond + relief) - fond
    pol_num = police(cfg.police_etiquettes, cfg.graisse_etiquettes)
    pw, ph = largeur + 2 * jeu, hauteur + 2 * jeu
    cases = [(i % 2, i // 2) for i in range(len(modeles))]
    ncol, nlig = 2 if len(modeles) > 1 else 1, (len(modeles) + 1) // 2
    PW = ncol * (colonne + pw) + rebord
    PH = nlig * ph + (nlig - 1) * ecart + 2 * rebord
    plaque = extruder(box(0, 0, PW, PH), 0, plancher + fond)
    creux, blancs, couleurs, textes = [], [], [], {}
    y_plaquettes = -ecart - hauteur / 2
    for m, (col, lig) in zip(modeles, cases):
        cx = col * (colonne + pw) + colonne + pw / 2
        cy = PH - rebord - ph / 2 - lig * (ph + ecart)
        contour = forme_plaquette(m, largeur, hauteur)[0]
        poche =affinity.translate(contour.buffer(jeu, quad_segs=8), cx, cy)
        encoche = Point(cx, cy - ph / 2).buffer(3.0, quad_segs=16)      # au milieu du grand côté du bas
        num = _texte_centre(pol_num, str(m), 5.0, colonne - 3, 0.1)
        num = affinity.translate(num, cx - pw / 2 - colonne / 2, cy)
        creux += [extruder(poche, plancher, plancher + fond + 1), extruder(encoche, plancher / 2, plancher + fond + 1),
                  extruder(num, plancher + fond - 0.6, plancher + fond + 1)]
        # la plaquette, posée devant la plaque, à la même colonne
        px, py = cx, y_plaquettes - lig * (hauteur + ecart)
        p = solides_plaquette_relief(cfg, m, largeur, hauteur, fond, relief)
        textes[m] = p["gravure"]
        blancs.append(p["blanc"].translate((px, py, 0)))
        couleurs += [s.translate((px, py, 0)) for s in (p["texte"], p["decor"]) if s is not None]
    plaque -= sum(creux[1:], creux[0])
    blanc = sum(blancs, plaque)
    return {"blanc": blanc, "couleur": sum(couleurs[1:], couleurs[0]), "textes": textes}


def solides_plaquette_relief(cfg: Config, modele: int, largeur: float = 64.0, hauteur: float = 23.0,
                             fond: float = 1.6, relief: float = 0.6) -> dict:
    """Une plaquette en relief centrée sur l'origine : {"blanc": le fond, "texte": le texte en relief, "decor": filet
    et clous en relief (None s'il n'y en a pas), "gravure": le texte 2D}. Texte et décor sont séparés pour pouvoir
    les imprimer dans deux couleurs (par exemple texte doré, cadre noir).
    Hauteurs telles quelles : les caler sur les couches avant (voir solides_essai_poches)."""
    contour, decor, zone = forme_plaquette(modele, largeur, hauteur)
    texte = gravure_dans_zone(cfg, zone)
    utile = contour.buffer(-0.4)
    d = propre(decor.intersection(utile)) if not decor.is_empty else None
    return {"blanc": extruder(contour, 0, fond),
            "texte": extruder(propre(texte.intersection(utile)), fond, fond + relief),
            "decor": extruder(d, fond, fond + relief) if d is not None and not d.is_empty else None,
            "gravure": texte}


def solides_essai_morceau(prenom: str, cfg: Config, part: float = 0.42, marge: float = 4.0) -> dict[str, Manifold]:
    """
    Mini-essai rapide : seulement la fin du prénom (la dernière `part` de sa largeur) et le morceau de lettre
    qui la porte, avec exactement la poche de la vraie pièce. Sert à valider un réglage de jeu en 15 minutes
    au lieu d'une heure (ex. « lien » de Marcellin : point du i et boucle du e).
    Le prénom est coupé à l'endroit le plus proche où il reste d'un seul tenant ; si le morceau de lettre
    est en plusieurs bouts, une barrette le long du bas les relie (sans effet sur l'emboîtement).
    """
    p = construire(prenom, cfg)
    nx0, ny0, nx1, ny1 = p.nom.bounds
    for k in range(60):
        for signe in (1, -1):
            x0 = nx1 - part * (nx1 - nx0) + signe * 0.5 * k
            bout = propre(p.nom.intersection(box(x0, -1e4, 1e4, 1e4)))
            if bout.geom_type == "Polygon":
                break
        else:
            continue
        break
    else:
        raise ValueError(f"impossible de couper « {prenom} » d'un seul tenant")
    fen = box(x0 - 0.5, ny0 - marge, nx1 + marge, ny1 + marge)
    lettre, dessus = propre(p.lettre.intersection(fen)), propre(p.dessus.intersection(fen))
    if lettre.geom_type != "Polygon":
        lx0, ly0, lx1, _ = lettre.bounds
        barrette = box(lx0, ly0, lx1, ly0 + 3.0)
        lettre, dessus = propre(unary_union([lettre, barrette])), propre(unary_union([dessus, barrette]))
    morceau = replace(p, lettre=lettre, dessus=dessus, nom=bout)
    return {f"{p.fichier}_morceau_lettre": solide_lettre(morceau, cfg),
            f"{p.fichier}_morceau_prenom": solide_prenom(morceau, cfg)}


# =============================================================================
# 8. CONTRÔLES AUTOMATIQUES
# =============================================================================
def controler(p: Piece, cfg: Config, socle: Manifold) -> list[str]:
    """Vérifie qu'un marque-place est imprimable et s'assemble. Retourne les problèmes trouvés."""
    pb = []
    lettre, nom = solide_lettre(p, cfg), solide_prenom(p, cfg)
    for libelle, m in (("lettre", lettre), ("prénom", nom)):
        if m.is_empty() or m.volume() <= 0:
            pb.append(f"{libelle} : solide vide")
        elif len(m.decompose()) != 1:
            pb.append(f"{libelle} : {len(m.decompose())} morceaux au lieu d'un seul")
    # la poche doit laisser 70 % d'épaisseur : on vérifie le volume retiré
    retire = extruder(p.lettre, 0, cfg.epaisseur_lettre).volume() - lettre.volume()
    attendu = (p.lettre.area - p.dessus.area) * cfg.profondeur_poche
    if abs(retire - attendu) > 0.02 * max(attendu, 1):
        pb.append("poche : volume creusé inattendu")
    # la poche ne doit toucher ni la plinthe ni le tenon
    if not p.poche.is_empty and p.poche.bounds[1] < p.infos.get("plinthe", cfg.plinthe_hauteur) - 0.01:
        pb.append("poche : elle entame la plinthe ou le tenon")
    # assemblage : aucune matière ne doit se chevaucher
    a_lettre, a_nom = assembler(p, cfg)
    if (a_lettre ^ a_nom).volume() > 0.05:
        pb.append(f"le prénom n'entre pas dans sa poche (interférence {(a_lettre ^ a_nom).volume():.2f} mm³)")
    if (a_lettre ^ socle).volume() > 0.05:
        pb.append(f"le tenon n'entre pas dans la mortaise (interférence {(a_lettre ^ socle).volume():.2f} mm³)")
    if (a_nom ^ socle).volume() > 0.05:
        pb.append("le prénom touche le socle")
    # tient debout ? le centre de gravité doit tomber largement dans l'empreinte du socle
    v = [(m.volume(), _centre_gravite(m)) for m in (a_lettre, a_nom, socle)]
    vt = sum(a for a, _ in v)
    gx = sum(a * c[0] for a, c in v) / vt
    gy = sum(a * c[1] for a, c in v) / vt
    if abs(gx) > cfg.socle_largeur * 0.25 or not cfg.socle_profondeur * 0.2 < gy < cfg.socle_profondeur * 0.8:
        pb.append(f"équilibre limite (centre de gravité à x = {gx:.1f}, y = {gy:.1f} mm)")
    p.infos["cg_x"], p.infos["cg_y"] = round(gx, 1), round(gy, 1)
    return pb


def estimer_grammes(m: Manifold, densite: float = 1.24, coque: float = 0.85, remplissage: float = 0.15) -> float:
    """
    Masse approximative d'une pièce imprimée en PLA : une coque pleine d'environ 0,85 mm
    (2 parois + dessus/dessous) et 15 % de remplissage à l'intérieur. Ordre de grandeur seulement.
    """
    v = m.volume()
    v_coque = min(v, m.surface_area() * coque)
    return (v_coque + (v - v_coque) * remplissage) * densite / 1000


def _centre_gravite(m: Manifold) -> np.ndarray:
    """Centre de gravité d'un solide plein (somme des tétraèdres signés)."""
    mesh = m.to_mesh()
    v = np.asarray(mesh.vert_properties)[:, :3].astype(np.float64)
    t = np.asarray(mesh.tri_verts)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    vol = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
    return ((a + b + c) / 4 * vol[:, None]).sum(axis=0) / vol.sum()


# =============================================================================
# 9. FICHIERS : STL, CSV
# =============================================================================
def triangles_propres(m: Manifold) -> np.ndarray:
    """
    Triangles du solide (n, 3, 3) en simple précision, comme dans un STL.
    Les sommets confondus sont fusionnés et les triangles aplatis (deux sommets identiques)
    retirés : le maillage relu par un trancheur est alors parfaitement fermé.
    """
    mesh = m.to_mesh()
    v = np.asarray(mesh.vert_properties)[:, :3].astype(np.float32)
    t = np.asarray(mesh.tri_verts)
    _, indice = np.unique(v, axis=0, return_inverse=True)
    i = indice.reshape(-1)[t]
    garde = (i[:, 0] != i[:, 1]) & (i[:, 1] != i[:, 2]) & (i[:, 0] != i[:, 2])
    return v[t[garde]]


def ecrire_stl(m: Manifold, chemin: Path) -> None:
    """Écrit un STL binaire (aucune dépendance supplémentaire)."""
    tri = triangles_propres(m)
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    n = np.cross(b - a, c - a)
    norme = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, norme, out=np.zeros_like(n), where=norme > 0)
    enr = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("a", "<f4", 3), ("b", "<f4", 3), ("c", "<f4", 3), ("x", "<u2")])
    enr["n"], enr["a"], enr["b"], enr["c"] = n, a, b, c
    with open(chemin, "wb") as f:
        f.write(b"marque-place".ljust(80, b" "))
        f.write(struct.pack("<I", len(tri)))
        f.write(enr.tobytes())


def texte_des_octets(brut: bytes) -> str:
    """Un fichier texte quel que soit son encodage : UTF-16 / UTF-32 (Excel « Texte Unicode », avec BOM, ou sans BOM
    mais un octet nul sur deux), UTF-8 avec ou sans BOM, à défaut Windows (cp1252)."""
    for bom, enc in ((b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"),
                     (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if brut.startswith(bom):
            return brut[len(bom):].decode(enc, errors="replace")
    if len(brut) >= 4 and brut.count(b"\x00") > len(brut) // 4:      # UTF-16 sans BOM
        enc = "utf-16-le" if brut[1::2].count(b"\x00") > brut[0::2].count(b"\x00") else "utf-16-be"
        return brut.decode(enc, errors="replace")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return brut.decode(enc)
        except UnicodeDecodeError:
            continue
    return brut.decode("utf-8", errors="replace")


def _texte_fichier(chemin: Path) -> str:
    """Le contenu d'un fichier texte (voir texte_des_octets)."""
    return texte_des_octets(chemin.read_bytes())


def _entier(valeur, defaut: int = 1) -> int:
    """« 3 », 3 ou 3.0 -> 3 ; vide ou illisible -> defaut."""
    try:
        q = int(float(str(valeur).strip()))
    except (TypeError, ValueError):
        return defaut
    return q if q > 0 else defaut


def _lignes_json(texte: str, nom: str) -> list[dict]:
    """
    Liste JSON : soit des prénoms seuls (["Agathe", "Gaspard"]), soit des objets
    ([{"prenom": "Agathe", "categorie": "femme", "quantite": 2}]) ; « categorie » et « quantite » sont facultatifs.
    Un objet {"invites": [...]} est aussi accepté.
    """
    import json
    try:
        donnees = json.loads(texte)
    except json.JSONDecodeError as e:
        raise ValueError(f"{nom} : JSON illisible (ligne {e.lineno}, colonne {e.colno}) : {e.msg}") from None
    if isinstance(donnees, dict):
        donnees = donnees.get("invites", donnees.get("prenoms"))
    if not isinstance(donnees, list):
        raise ValueError(f"{nom} : il faut une liste JSON de prénoms, par exemple [\"Agathe\", \"Gaspard\"]")
    lignes = []
    for i, d in enumerate(donnees, 1):
        if isinstance(d, str):
            d = {"prenom": d}
        if not isinstance(d, dict):
            raise ValueError(f"{nom} : élément n° {i} ni texte ni objet : {d!r}")
        col = _colonnes(list(d))
        cles = list(d.values())
        val = lambda role: cles[col[role]] if role in col else None   # noqa: E731
        lignes.append(dict(prenom=str(val("prenom") or ""), categorie=str(val("categorie") or ""),
                           quantite=_entier(val("quantite"))))
    return lignes


# Titres de colonne reconnus (comparés sans accents, sans casse, au singulier, espaces et tirets ignorés).
# « nom » et « name » ne servent que s'il n'y a pas de colonne prénom (dans « Nom;Prénom », Nom = nom de famille).
ENTETES = {
    "prenom": ("prenom", "firstname", "givenname", "forename", "vorname"),
    "nom": ("nom", "name", "invite", "guest", "personne", "nomcomplet", "fullname"),
    "quantite": ("quantite", "qte", "quantity", "qty", "nb", "nombredexemplaire", "exemplaire", "count", "copie"),
    "categorie": ("categorie", "category", "cat", "groupe", "group", "genre", "gender", "sexe", "sex", "type"),
}


def nom_de_colonne(titre: str) -> str:
    """« Prénoms » -> prenom ; « First name » -> firstname ; « Quantité » -> quantite (au singulier, sans accents)."""
    t = re.sub(r"[\s_\-'’.()]+", "", sans_accents(str(titre)).strip().lower())
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def _colonnes(entete: list[str]) -> dict[str, int]:
    """{prenom, quantite, categorie: n° de colonne} d'après la première ligne ; vide si ce n'est pas un en-tête."""
    noms = [nom_de_colonne(c) for c in entete]
    res = {}
    for role, mots in ENTETES.items():
        for i, n in enumerate(noms):
            if n in mots and i not in res.values():
                res[role] = i
                break
    if "prenom" not in res and "nom" in res:
        res["prenom"] = res["nom"]
    res.pop("nom", None)
    return res if "prenom" in res else {}


def _lignes_tableau(rangs: list[list[str]]) -> list[dict]:
    """Lignes d'un tableau (CSV, Excel) : avec un en-tête reconnu (voir ENTETES) on prend ces colonnes, sinon la
    première colonne de chaque ligne est un prénom."""
    rangs = [[str(c if c is not None else "").strip() for c in r] for r in rangs]
    rangs = [r for r in rangs if any(r)]
    if not rangs:
        return []
    col = _colonnes(rangs[0])
    if not col:
        return [dict(prenom=r[0], categorie="", quantite=1) for r in rangs]
    ip, iq, ic = col["prenom"], col.get("quantite"), col.get("categorie")
    res = []
    for r in rangs[1:]:
        if len(r) <= ip:
            continue
        q = _entier(r[iq]) if iq is not None and len(r) > iq else 1
        cat = r[ic] if ic is not None and len(r) > ic else ""
        res.append(dict(prenom=r[ip], categorie=cat, quantite=q))
    return res


def _lignes_csv(texte: str) -> list[dict]:
    """CSV (séparateur « ; », « , » ou tabulation, export Excel accepté) avec un en-tête reconnu, sinon un prénom
    par ligne."""
    lignes = [l for l in texte.splitlines() if l.strip()]
    if not lignes:
        return []
    tete = lignes[0]
    sep = max(";,\t", key=lambda s: tete.count(s)) if any(s in tete for s in ";,\t") else ";"
    return _lignes_tableau(list(csv.reader(lignes, delimiter=sep)))


def _lignes_xlsx(chemin: Path) -> list[dict]:
    """Un classeur Excel (.xlsx / .xlsm) : la première feuille, lue comme un CSV."""
    try:
        import openpyxl
    except ImportError:
        raise ValueError(f"{chemin.name} : pour lire un fichier Excel, il manque la bibliothèque openpyxl. "
                         "Dans Excel : Fichier > Enregistrer sous > « CSV UTF-8 », puis ouvre ce fichier .csv.") from None
    try:
        classeur = openpyxl.load_workbook(chemin, read_only=True, data_only=True)
    except Exception:                                          # noqa: BLE001 (zip abîmé, faux .xlsx...)
        raise ValueError(f"{chemin.name} : fichier Excel illisible. Dans Excel : Fichier > Enregistrer sous > "
                         "« CSV UTF-8 », puis ouvre ce fichier .csv.") from None
    try:
        feuille = classeur.worksheets[0]
        rangs = [["" if c is None else (str(int(c)) if isinstance(c, float) and c.is_integer() else str(c))
                  for c in r] for r in feuille.iter_rows(values_only=True)]
    finally:
        classeur.close()
    return _lignes_tableau(rangs)


FORMATS_LISTE = (".csv", ".txt", ".tsv", ".json", ".xlsx", ".xlsm")
CONVERTIR_EN_CSV = ("Dans Excel (ou LibreOffice) : Fichier > Enregistrer sous > « CSV UTF-8 », puis ouvre ce "
                    "fichier .csv. Ou copie la colonne des prénoms dans le Bloc-notes et enregistre-la en .txt.")


def lire_liste(chemin: Path) -> list[dict]:
    """
    Lit la liste des invités, dans l'ordre du fichier : [{prenom, categorie, quantite}].
    Formats acceptés (choisis d'après l'extension) :
      - .json : ["Agathe", ...] ou [{"prenom": "Agathe", "categorie": "femme"}, ...] ;
      - .csv / .txt / .tsv : CSV avec une colonne prénom (titres reconnus : voir ENTETES, « Prénoms »,
        « First name »...), et éventuellement catégorie et quantité ; ou un simple texte, un prénom par ligne ;
        encodage UTF-8, UTF-16 (Excel « Texte Unicode ») ou Windows ;
      - .xlsx : la première feuille d'un classeur Excel, lue comme un CSV (bibliothèque openpyxl).
    Les espaces en trop et les caractères invisibles sont retirés, les lignes sans prénom ignorées.
    """
    suffixe = chemin.suffix.lower()
    if suffixe in (".xls", ".ods", ".numbers", ".xlsb", ".docx", ".doc", ".pdf"):
        raise ValueError(f"{chemin.name} : format non pris en charge. {CONVERTIR_EN_CSV}")
    if suffixe in (".xlsx", ".xlsm"):
        lignes = _lignes_xlsx(chemin)
    else:
        texte = _texte_fichier(chemin)
        lignes = _lignes_json(texte, chemin.name) if suffixe == ".json" else _lignes_csv(texte)
    res = []
    for l in lignes:
        nom = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u2060\ufeff]", "", l["prenom"])
        nom = re.sub(r"\s+", " ", nom.strip())
        if nom:
            res.append(dict(prenom=nom, categorie=l["categorie"].strip(), quantite=l["quantite"]))
    return res


def lire_prenoms(chemin: Path) -> list[tuple[str, int]]:
    """
    La liste des invités pour le générateur (CSV, texte ou JSON, voir lire_liste).
    Les prénoms identiques sont regroupés : (prénom, nombre d'exemplaires).
    """
    compte: dict[str, int] = {}
    for l in lire_liste(chemin):
        compte[l["prenom"]] = compte.get(l["prenom"], 0) + l["quantite"]
    return list(compte.items())


COLONNES = ["prenom", "quantite", "initiales", "fichier", "em", "reduction", "largeur_prenom",
            "largeur_lettre", "hauteur_totale", "nb_ilots", "epaississement", "col_min",
            "recouvrement", "decalage_y", "cg_x", "cg_y", "g_lettre", "g_prenom", "alertes"]


# =============================================================================
# 10. PROGRAMME PRINCIPAL
# =============================================================================
def generer(invites: list[tuple[str, int]], cfg: Config, sortie: Path, apercus: bool = True,
            calibration: bool = True, silencieux: bool = False, lisere: bool = False,
            progression=None) -> list[dict]:
    """Génère tous les fichiers. Retourne les lignes du rapport.
    lisere : écrit aussi le liseré de chaque prénom (<fichier>_lisere.stl, à charger avec le prénom comme un seul
    objet, une bobine chacun). progression(i, n, prénom) est appelée avant chaque prénom (pour l'interface) ;
    si elle renvoie False, la génération s'arrête là (le rapport contient les prénoms déjà faits)."""
    stl = sortie / "stl"
    stl.mkdir(parents=True, exist_ok=True)
    dit = (lambda *a: None) if silencieux else print

    socle, alertes_socle = solide_socle(cfg)
    ecrire_stl(socle, stl / "socle.stl")
    dit(f"socle.stl  (pente {cfg.angle_chanfrein:.0f}°, à imprimer {sum(q for _, q in invites)} fois)")
    for a in alertes_socle:
        dit(f"   ⚠ {a}")
    if cfg.socle_decor == "plaquette":
        for nom in ecrire_plaquette(cfg, stl):
            dit(f"{nom}  (à imprimer {sum(q for _, q in invites)} fois, couleurs au choix)")
    if calibration:
        for nom, m in solides_calibration(cfg).items():
            ecrire_stl(m, stl / f"{nom}.stl")
        dit("calibration_*.stl  (4 pièces de test du jeu)")

    rapport, pieces = [], []
    for i, (prenom, quantite) in enumerate(invites):
        if progression is not None and progression(i, len(invites), prenom) is False:
            dit("(arrêté)")
            break
        ligne = dict(prenom=prenom, quantite=quantite)
        try:
            p = construire(prenom, cfg)
            problemes = controler(p, cfg, socle)
            s_lettre, s_prenom = solide_lettre(p, cfg), solide_prenom(p, cfg)
            ecrire_stl(s_lettre, stl / f"{p.fichier}_lettre.stl")
            ecrire_stl(s_prenom, stl / f"{p.fichier}_prenom.stl")
            if lisere:
                ecrire_stl(solide_lisere(p, cfg), stl / f"{p.fichier}_lisere.stl")
            p.infos["g_lettre"] = round(estimer_grammes(s_lettre), 1)
            p.infos["g_prenom"] = round(estimer_grammes(s_prenom), 1)
            ligne.update(p.infos, fichier=p.fichier,
                         alertes=" | ".join(["ERREUR " + x for x in problemes] + p.alertes))
            pieces.append(p)
            etat = "✗" if problemes else ("⚠" if p.alertes else "✓")
            dit(f"{etat} {prenom:<22} {p.initiales:<5} prénom {p.infos['largeur_prenom']:>5.1f} mm"
                f"  îlots {p.infos['nb_ilots']}  accroche {p.infos['recouvrement']:>5.0f} mm²"
                + (f"  x{quantite}" if quantite > 1 else ""))
            for a in problemes:
                dit(f"   ✗ {a}")
            for a in p.alertes:
                dit(f"   ⚠ {a}")
        except Exception as e:  # un prénom en échec n'arrête pas le lot
            ligne.update(alertes=f"ERREUR {e}")
            dit(f"✗ {prenom:<22} ERREUR : {e}")
        rapport.append(ligne)

    with open(sortie / "rapport.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLONNES, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rapport)

    if apercus and pieces:
        try:
            import apercus as ap
            ap.planche_invites(pieces, cfg, sortie / "apercus")
        except ImportError as e:
            dit(f"(aperçus ignorés : {e})")

    # --- estimation de matière ------------------------------------------------
    g_socle = estimer_grammes(socle)
    nb = sum(int(r["quantite"]) for r in rapport if "g_lettre" in r)
    g_l = sum(r["g_lettre"] * int(r["quantite"]) for r in rapport if "g_lettre" in r)
    g_p = sum(r["g_prenom"] * int(r["quantite"]) for r in rapport if "g_lettre" in r)
    dit(f"\nMatière estimée pour {nb} marque-places (PLA, 2 parois, 15 % de remplissage) :")
    dit(f"   lettres {g_l:.0f} g  |  prénoms {g_p:.0f} g  |  socles {g_socle * nb:.0f} g   (une couleur par famille de pièces)")
    return rapport


def ecrire_plaquette(cfg: Config, dossier: Path, premiere: float = 0.20, couche: float = 0.20) -> list[str]:
    """
    La plaquette en relief qui entre dans la poche de la pente du socle (socle_decor = "plaquette"), en trois STL à
    charger ensemble comme UN objet dans le trancheur : plaquette_fond (le blanc), plaquette_texte et plaquette_cadre
    (filet et coins, absent selon le modèle), pour donner une couleur à chacun (AMS, ou changement de filament à la
    hauteur du relief). Hauteurs calées sur les couches d'un profil 0,20 mm, comme pour la production.
    """
    fond = caler_sur_couches(cfg.plaquette_fond, premiere, couche)
    relief = caler_sur_couches(fond + cfg.plaquette_relief, premiere, couche) - fond
    p = solides_plaquette_relief(cfg, cfg.plaquette_modele, cfg.plaquette_largeur, cfg.plaquette_hauteur, fond, relief)
    noms = []
    for nom, cle in (("plaquette_fond", "blanc"), ("plaquette_texte", "texte"), ("plaquette_cadre", "decor")):
        if p[cle] is not None:
            ecrire_stl(p[cle], dossier / f"{nom}.stl")
            noms.append(f"{nom}.stl")
    return noms


def console_utf8() -> None:
    """Windows : la console n'est pas en UTF-8 par défaut. Sans ça, « é » sort en « � »
    et un ✓ peut faire planter le script. Appelée par les trois scripts (générateur, aperçus, bambu)."""
    for flux in (sys.stdout, sys.stderr):
        try:
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Génère les STL des marque-places à partir d'une liste de prénoms.")
    ap.add_argument("csv", nargs="?", help="liste des invités : CSV (colonne « prenom »), JSON, ou texte (un prénom par ligne)")
    ap.add_argument("--prenom", action="append", default=[], help="un prénom à générer (répétable)")
    ap.add_argument("--config", default=None, help="fichier de réglages (défaut : config.toml s'il existe)")
    ap.add_argument("--sortie", default="sortie", help="dossier de sortie (défaut : sortie)")
    ap.add_argument("--jeu-poche", type=float, default=None, help="remplace jeu_poche de config.toml")
    ap.add_argument("--jeu-mortaise", type=float, default=None, help="remplace jeu_mortaise de config.toml")
    ap.add_argument("--sans-apercus", action="store_true", help="ne pas produire les images d'aperçu")
    ap.add_argument("--sans-calibration", action="store_true", help="ne pas produire les pièces de calibration")
    args = ap.parse_args(argv)
    console_utf8()

    chemin_cfg = Path(args.config) if args.config else (DOSSIER / "config.toml")
    try:
        cfg = charger_config(chemin_cfg if chemin_cfg.exists() else None)
        if args.jeu_poche is not None:
            cfg.jeu_poche = args.jeu_poche
        if args.jeu_mortaise is not None:
            cfg.jeu_mortaise = args.jeu_mortaise
        cfg.verifier()
    except (ValueError, RuntimeError) as e:
        print(e, file=sys.stderr)
        return 2

    invites = [(p, 1) for p in args.prenom]
    if args.csv:
        invites += lire_prenoms(Path(args.csv))
    if not invites:
        ap.print_help()
        return 2

    t0 = time.time()
    rapport = generer(invites, cfg, Path(args.sortie), not args.sans_apercus, not args.sans_calibration)
    erreurs = sum(1 for r in rapport if "ERREUR" in str(r.get("alertes", "")))
    alertes = sum(1 for r in rapport if r.get("alertes") and "ERREUR" not in str(r["alertes"]))
    print(f"\n{len(rapport)} prénoms traités en {time.time() - t0:.1f} s : "
          f"{len(rapport) - erreurs - alertes} sans remarque, {alertes} avec alerte, {erreurs} en erreur.")
    print(f"Fichiers dans : {Path(args.sortie).resolve()}")
    return 1 if erreurs else 0


if __name__ == "__main__":
    sys.exit(main())
