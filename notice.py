#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lettrine — ce qu'on trouve à la fin de « Tout générer »
=====================================================

Après la génération des STL (marque_places.generer), l'interface appelle `preparer_dossier` :

  * les STL sont rangés dans des sous-dossiers qui se lisent tout seuls (0_ESSAI..., 1_SOCLES, 2_PLAQUETTES,
    3_INITIALES_<couleur>, 4_PRENOMS), une couleur de bobine par dossier d'initiales ;
  * des .3mf « prêts à glisser » dans Bambu Studio / OrcaSlicer, sans tranchage (pas besoin de la ligne de commande
    de Bambu Studio) : chaque prénom avec son liseré en UN objet à deux pièces, la plaquette en un objet à trois
    pièces, et un marque-place complet pour l'essai ; plus de « charger comme un seul objet » à faire à la main ;
  * trois images (marque-place monté, éclaté, pièces à plat) pour l'assemblage ;
  * A_LIRE_EN_PREMIER.html à la racine : quoi imprimer, combien, dans quelle couleur, comment, et comment
    assembler. En français ou en anglais, comme l'interface.
"""
from __future__ import annotations

import html
import re
import shutil
import time
from pathlib import Path

import marque_places as mp

NOTICE = "A_LIRE_EN_PREMIER.html"

DOSSIERS = {
    "fr": dict(essai="0_ESSAI_a_imprimer_en_premier", socles="1_SOCLES", plaquettes="2_PLAQUETTES",
               initiales="3_INITIALES", prenoms="4_PRENOMS", separes="pieces_separees"),
    "en": dict(essai="0_TEST_print_this_first", socles="1_BASES", plaquettes="2_PLAQUES",
               initiales="3_INITIALS", prenoms="4_NAMES", separes="separate_parts"),
}


# =============================================================================
# 1. Les couleurs et les groupes
# =============================================================================
_TEXTES = None


def lisible(alerte: str, langue: str = "fr") -> str:
    """Une remarque du générateur, dite comme dans l'interface : traduite en anglais si besoin, et les noms
    internes (prenom_position_y…) remplacés par le libellé du réglage (« Hauteur du prénom »)."""
    global _TEXTES
    if _TEXTES is None:
        import json
        try:
            _TEXTES = json.loads((Path(__file__).parent / "interface" / "textes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _TEXTES = {}
    textes = _TEXTES.get(langue) or _TEXTES.get("fr") or {}
    if langue == "en":
        for motif, remplacement in _TEXTES.get("alertes_en", []):
            if re.search(motif, alerte):
                alerte = re.sub(motif, re.sub(r"\$(\d)", r"\\\1", remplacement), alerte, count=1)
                break
    def libelle(m):
        cle = m.group(0)
        return f"« {textes[f'champ.{cle}']} »" if f"champ.{cle}" in textes else cle
    return re.sub(r"\b[a-z]+(?:_[a-z0-9]+)+\b", libelle, alerte)


def groupe(categorie: str) -> str:
    import lettrine_app as la                       # (même règle que la page : F, Femmes, woman... -> femmes)
    return la.groupe(categorie)


def cle_couleur(sorte: str, g: str) -> str:
    return sorte if g == "tous" else f"{sorte}_{g}"


def couleur(cfg: mp.Config, cle: str) -> tuple[str, str]:
    """« rose pâle #F2B8C6 » -> ("rose pâle", "#F2B8C6")."""
    nom, hexa = str(cfg.couleurs.get(cle, "gris #CCCCCC")).rsplit(" ", 1)
    return nom.strip(), hexa.upper()


def nom_dossier(texte: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", mp.sans_accents(texte)).strip("-") or "couleur"


# =============================================================================
# 2. Les .3mf multi-pièces (sans tranchage)
# =============================================================================
def _a_plat(m, x: float, y: float):
    b = m.bounding_box()
    return m.translate((x - b[0], y - b[1], -b[2]))


def _objet(nom: str, pieces: list, x: float = 128.0, y: float = 128.0) -> tuple:
    """Un objet 3MF centré en (x, y) : pièces [(nom, Manifold, n° de filament)] gardées l'une par rapport à l'autre."""
    import numpy as np
    boites = np.array([m.bounding_box() for _, m, _ in pieces])
    x0, y0, z0 = boites[:, 0].min(), boites[:, 1].min(), boites[:, 2].min()
    x1, y1 = boites[:, 3].max(), boites[:, 4].max()
    poses = [(n, m.translate((-x0, -y0, -z0)), f) for n, m, f in pieces]
    return nom, (round(x - (x1 - x0) / 2, 3), round(y - (y1 - y0) / 2, 3)), poses


def plaquette_pieces(cfg: mp.Config) -> dict:
    """Les pièces de la plaquette en relief, hauteurs calées sur des couches de 0,20 mm (comme les STL)."""
    fond = mp.caler_sur_couches(cfg.plaquette_fond, 0.20, 0.20)
    relief = mp.caler_sur_couches(fond + cfg.plaquette_relief, 0.20, 0.20) - fond
    p = mp.solides_plaquette_relief(cfg, cfg.plaquette_modele, cfg.plaquette_largeur, cfg.plaquette_hauteur, fond, relief)
    p["fond_reel"] = fond
    return p


def ecrire_3mf(objets: list, chemin: Path) -> Path:
    import bambu
    return bambu.ecrire_3mf_multipieces(objets, chemin)


def kit_complet(p: mp.Piece, cfg: mp.Config, socle, chemin: Path, g: str = "tous") -> list[tuple[str, str]]:
    """Un marque-place entier sur un plateau de 256 mm (essai d'emboîtement). Renvoie les filaments utilisés
    [(nom de couleur, hex)] dans l'ordre des numéros."""
    palette: list[tuple[str, str]] = []

    def filament(cle: str) -> int:
        c = couleur(cfg, cle)
        if c not in palette:
            palette.append(c)
        return palette.index(c) + 1

    g_lettre = cle_couleur("lettre", g)
    lettre, nom = mp.solide_lettre(p, cfg), mp.solide_prenom(p, cfg)
    b = lettre.bounding_box()
    objets = [_objet("lettre", [("lettre", _a_plat(lettre, 0, 0), filament(g_lettre))], 10 + (b[3] - b[0]) / 2,
                     10 + (b[4] - b[1]) / 2)]
    y = 10 + (b[4] - b[1]) + 8
    parties = [("prénom", nom, filament("prenom"))]
    if cfg.production_prenoms == "lisere":
        parties.append(("liseré", mp.solide_lisere(p, cfg), filament("lisere")))
    bn = nom.bounding_box()
    objets.append(_objet("prénom", parties, 10 + (bn[3] - bn[0]) / 2, y + (bn[4] - bn[1]) / 2))
    bs = socle.bounding_box()
    xs = max(10 + (b[3] - b[0]) + 10, 140.0)
    objets.append(_objet("socle", [("socle", socle, filament("socle"))], xs + (bs[3] - bs[0]) / 2, 10 + (bs[4] - bs[1]) / 2))
    if cfg.socle_decor == "plaquette":
        pl = plaquette_pieces(cfg)
        morceaux = [(n, pl[k], filament(c)) for n, k, c in (("fond", "blanc", "plaquette_fond"),
                                                           ("texte", "texte", "plaquette_texte"),
                                                           ("cadre", "decor", "plaquette_cadre")) if pl.get(k) is not None]
        objets.append(_objet("plaquette", morceaux, xs + cfg.plaquette_largeur / 2, 10 + (bs[4] - bs[1]) + 10
                             + cfg.plaquette_hauteur / 2))
    ecrire_3mf(objets, chemin)
    return palette


# =============================================================================
# 3. Les images d'assemblage
# =============================================================================
def images(p: mp.Piece, cfg: mp.Config, socle, dossier: Path, g: str) -> dict[str, str]:
    """monte.png (le marque-place fini), eclate.png (les pièces écartées, dans l'ordre du montage), plat.png."""
    import apercus as ap
    dossier.mkdir(parents=True, exist_ok=True)
    c = lambda cle: couleur(cfg, cle)[1]                                          # noqa: E731
    c_lettre = c(cle_couleur("lettre", g))
    c_prenom = c(cle_couleur("prenom", g)) if cfg.production_prenoms == "groupes" else c("prenom")
    lettre, nom = mp.assembler(p, cfg)
    lisere = None
    if cfg.production_prenoms == "lisere":
        lisere = mp.debout(mp.solide_lisere(p, cfg).translate((0, 0, cfg.epaisseur_lettre - cfg.profondeur_poche)), cfg)
    plaques = []
    if cfg.socle_decor == "plaquette":
        pl = plaquette_pieces(cfg)
        for k, cle in (("blanc", "plaquette_fond"), ("texte", "plaquette_texte"), ("decor", "plaquette_cadre")):
            if pl.get(k) is not None:
                plaques.append((mp.sur_la_pente(pl[k].translate((0, 0, -pl["fond_reel"])), cfg), c(cle)))
    creux = ap._creux_socle(cfg)
    res = {}
    monte = [(socle, c("socle"), creux), (lettre, c_lettre), (nom, c_prenom)] + ([(lisere, c("lisere"))] if lisere else [])
    ap.rendre(monte + plaques, dossier / "monte.png", largeur=760, hauteur=560)
    res["monte"] = "monte.png"
    # éclaté : la lettre monte au-dessus de sa mortaise, le prénom avance vers l'invité, la plaquette se soulève
    import math
    a = math.radians(cfg.angle_chanfrein)
    leve = 22.0
    eclate = [(socle, c("socle"), ap._creux_socle(cfg)), (lettre.translate((0, 0, leve)), c_lettre),
              (nom.translate((0, -18, leve)), c_prenom)]
    if lisere:
        eclate.append((lisere.translate((0, -18, leve)), c("lisere")))
    eclate += [(m.translate((0, -14 * math.sin(a), 14 * math.cos(a))), h) for m, h in plaques]
    ap.rendre(eclate, dossier / "eclate.png", largeur=760, hauteur=620, azimut=-35, elevation=18)
    res["eclate"] = "eclate.png"
    # à plat, comme sur le plateau
    sl, sn = mp.solide_lettre(p, cfg), mp.solide_prenom(p, cfg)
    bl = sl.bounding_box()
    plat = [(_a_plat(sl, 0, 0), c_lettre, ap._creux_dessus(cfg.epaisseur_lettre))]
    bn = sn.bounding_box()
    dx, dy = -bn[0], (bl[4] - bl[1]) + 10 - bn[1]
    plat.append((sn.translate((dx, dy, -bn[2])), c_prenom))
    if cfg.production_prenoms == "lisere":
        plat.append((mp.solide_lisere(p, cfg).translate((dx, dy, -bn[2])), c("lisere")))
    bs = socle.bounding_box()
    xs = (bl[3] - bl[0]) + 14
    plat.append((_a_plat(socle, xs, 0), c("socle")))
    ap.rendre(plat, dossier / "plat.png", largeur=760, hauteur=520, azimut=-15, elevation=55)
    res["plat"] = "plat.png"
    return res


# =============================================================================
# 4. Le rangement des STL et la notice
# =============================================================================
TEXTES = {
    "fr": dict(
        titre="Tes marque-places sont prêts",
        resume="{n} marque-places ({p} prénoms différents) · préparé le {date} avec Lettrine",
        sommaire="Dans l'ordre : 1. un essai · 2. imprimer les pièces · 3. assembler",
        essai_titre="1. D'abord, un essai (20 minutes qui évitent de tout réimprimer)",
        essai_texte="Imprime d'abord le dossier <b>{dossier}</b>, avec les bobines que tu utiliseras vraiment "
                    "(le jeu dépend du filament) :",
        essai_kit="<b>{fichier}</b> : un marque-place complet ({prenom}). Monte-le : le prénom doit entrer dans sa "
                  "lettre et la lettre dans le socle <b>sans forcer et sans flotter</b>.",
        essai_calib="Si ça force ou si ça flotte : les pièces <b>calibration_*.stl</b> testent plusieurs jeux d'un coup. "
                    "Enfonce le tenon témoin dans chaque mortaise et le mot « {mot} » dans chaque poche : le numéro de "
                    "la plus serrée qui entre sans forcer est le bon jeu (12 = 0,12 mm). Reporte-le dans Lettrine, "
                    "réglages « Ajustement des pièces », puis relance « Tout générer ».",
        pieces_titre="2. Ce qu'il faut imprimer",
        col_piece="Pièce", col_dossier="Dossier / fichier", col_combien="Combien", col_couleur="Couleur",
        socle="Socle", plaquette="Plaquette (fond, texte et cadre en un seul objet)", initiales="Initiales",
        prenoms="Prénoms", prenoms_lisere="Prénoms (prénom + liseré en un seul objet)",
        fois="{n} × le même fichier", rab=" (+ 2 de rab conseillés)", un_par="1 fichier par prénom ({n} pièce(s))",
        par_invite="Le détail, invité par invité",
        col_prenom="Prénom", col_qte="Nb", col_init="Initiale", col_fichiers="Fichiers", col_remarques="Remarques",
        aucune="—",
        comment_titre="Comment imprimer",
        comment_bambu="<b>Bambu Studio, OrcaSlicer</b> : glisse plusieurs fichiers sur le plateau (les .3mf gardent "
                      "leurs pièces ensemble : prénom + liseré, plaquette 3 couleurs), puis « Arranger » (touche A). "
                      "Attribue une bobine à chaque numéro de filament (voir le tableau). Pas de support : tout est "
                      "déjà posé à plat. Remplissage 10 à 15 % suffisant.",
        comment_autre="<b>PrusaSlicer, Cura et les autres</b> : ouvre les fichiers du dossier <b>{separes}</b>. Pour "
                      "une pièce en deux couleurs (prénom + liseré, plaquette), sélectionne ses fichiers ensemble et "
                      "accepte « charger comme un seul objet à plusieurs pièces ».",
        comment_mono="<b>Une seule couleur à la fois (sans AMS)</b> : imprime chaque dossier avec sa bobine. Pour une "
                     "pièce en deux couleurs, ajoute un changement de filament à une hauteur de couche (Bambu Studio : "
                     "clic droit sur le curseur des couches > « Ajouter une pause / changement de filament ») : "
                     "{hauteurs}.",
        h_lisere="liseré du prénom à partir de {z} mm", h_plaquette="texte et cadre de la plaquette à partir de {z} mm",
        assembler_titre="3. Assembler",
        etape1="Glisse le <b>prénom</b> dans la poche creusée dans sa lettre (une goutte de colle si le rapport "
               "signale « peu d'accroche »).",
        etape2="Enfonce le <b>tenon</b> sous la lettre dans la fente du dessus du <b>socle</b>.",
        etape3="Pose la <b>plaquette</b> dans le creux de la pente du socle (une goutte de colle si elle bouge).",
        etape3_gravure="Le texte du socle est gravé : rien à poser.",
        img_monte="Le marque-place fini", img_eclate="Les pièces, dans l'ordre du montage",
        img_plat="Comme elles sortent de l'imprimante",
        planche="Tous les marque-places, à la même échelle (un prénom plus petit que les autres s'y voit tout de suite) :",
        bambu_titre="Plateaux Bambu Studio déjà préparés",
        bambu_texte="Lettrine a aussi rangé et tranché des plateaux complets, groupés par bobine : ouvre "
                    "<a href=\"{lien}\">{lien}</a> (ordre d'impression, durées, grammes par couleur).",
        fichiers_titre="Les autres fichiers",
        f_reglages="<b>reglages_utilises.toml</b> : les réglages de cette génération. Pour refaire pareil plus tard : "
                   "Lettrine > « Ouvrir des réglages… ».",
        f_liste="<b>liste.csv</b> : la liste telle qu'elle a été générée (avec tes corrections).",
        f_rapport="<b>rapport.csv</b> : les mesures détaillées de chaque pièce (pour les curieux).",
        f_apercus="<b>apercus/</b> : une image par prénom et les planches.",
        erreurs="{n} prénom(s) n'ont pas pu être fabriqués (voir la colonne Remarques) : {noms}.",
        arrete="Génération arrêtée avant la fin : seuls les prénoms listés ici ont leurs pièces.",
    ),
    "en": dict(
        titre="Your place cards are ready",
        resume="{n} place cards ({p} different names) · prepared on {date} with Lettrine",
        sommaire="In this order: 1. a test print · 2. print the parts · 3. assemble",
        essai_titre="1. First, a test print (20 minutes that save reprinting everything)",
        essai_texte="Print the folder <b>{dossier}</b> first, with the spools you will really use (the fit depends on "
                    "the filament):",
        essai_kit="<b>{fichier}</b>: one complete place card ({prenom}). Put it together: the name must go into its "
                  "letter and the letter into the base <b>without forcing and without wobbling</b>.",
        essai_calib="If it forces or wobbles: the <b>calibration_*.stl</b> parts test several clearances at once. Push "
                    "the test tenon into each slot and the word « {mot} » into each pocket: the number of the tightest "
                    "one that fits without forcing is the right clearance (12 = 0.12 mm). Enter it in Lettrine, "
                    "settings « Fit of the parts », then run « Generate all » again.",
        pieces_titre="2. What to print",
        col_piece="Part", col_dossier="Folder / file", col_combien="How many", col_couleur="Colour",
        socle="Base", plaquette="Plaque (background, text and frame as one object)", initiales="Initials",
        prenoms="Names", prenoms_lisere="Names (name + outline as one object)",
        fois="{n} × the same file", rab=" (+ 2 spares recommended)", un_par="1 file per name ({n} part(s))",
        par_invite="Guest by guest",
        col_prenom="Name", col_qte="Qty", col_init="Initial", col_fichiers="Files", col_remarques="Notes",
        aucune="—",
        comment_titre="How to print",
        comment_bambu="<b>Bambu Studio, OrcaSlicer</b>: drop several files on the plate (the .3mf files keep their parts "
                      "together: name + outline, 3-colour plaque), then « Arrange » (key A). Give a spool to each "
                      "filament number (see the table). No supports: everything already lies flat. 10 to 15 % infill "
                      "is enough.",
        comment_autre="<b>PrusaSlicer, Cura and others</b>: open the files of the folder <b>{separes}</b>. For a "
                      "two-colour part (name + outline, plaque), select its files together and accept « load as a "
                      "single object with multiple parts ».",
        comment_mono="<b>One colour at a time (no AMS)</b>: print each folder with its spool. For a two-colour part, "
                     "add a filament change at a layer height (Bambu Studio: right-click the layer slider > « Add "
                     "pause / filament change »): {hauteurs}.",
        h_lisere="name outline from {z} mm", h_plaquette="plaque text and frame from {z} mm",
        assembler_titre="3. Assemble",
        etape1="Slide the <b>name</b> into the pocket hollowed in its letter (a drop of glue if the report says "
               "« small gluing surface »).",
        etape2="Push the <b>tenon</b> under the letter into the slot on top of the <b>base</b>.",
        etape3="Lay the <b>plaque</b> in the hollow of the base's slope (a drop of glue if it moves).",
        etape3_gravure="The base text is engraved: nothing to add.",
        img_monte="The finished place card", img_eclate="The parts, in assembly order",
        img_plat="As they come off the printer",
        planche="Every place card at the same scale (a name smaller than the others shows at once):",
        bambu_titre="Bambu Studio plates already prepared",
        bambu_texte="Lettrine also packed and sliced complete plates, grouped by spool: open "
                    "<a href=\"{lien}\">{lien}</a> (print order, times, grams per colour; the page is in French).",
        fichiers_titre="The other files",
        f_reglages="<b>reglages_utilises.toml</b>: the settings of this run. To do the same later: Lettrine > "
                   "« Open settings… ».",
        f_liste="<b>liste.csv</b>: the list as it was generated (with your corrections).",
        f_rapport="<b>rapport.csv</b>: detailed measurements of every part (for the curious).",
        f_apercus="<b>apercus/</b>: one picture per name and the overview sheets.",
        erreurs="{n} name(s) could not be built (see the Notes column): {noms}.",
        arrete="Generation stopped before the end: only the names listed here have their parts.",
    ),
}


def _deplacer(source: Path, cible: Path) -> Path:
    cible.parent.mkdir(parents=True, exist_ok=True)
    if cible.exists():
        cible.unlink()
    shutil.move(str(source), str(cible))
    return cible


def preparer_dossier(dossier: Path, rapport: list[dict], invites: list[dict], cfg: mp.Config, langue: str = "fr",
                     plateaux: Path | None = None, arrete: bool = False) -> Path:
    """Range les STL de dossier/stl, écrit les .3mf, les images et A_LIRE_EN_PREMIER.html. Renvoie la notice."""
    langue = langue if langue in TEXTES else "fr"
    T, D = TEXTES[langue], DOSSIERS[langue]
    stl = dossier / "stl"
    e = html.escape
    lisere = cfg.production_prenoms == "lisere"
    plaquette = cfg.socle_decor == "plaquette"

    # --- qui est dans quel groupe de couleur ---------------------------------
    groupes: dict[str, str] = {}
    for l in invites:
        groupes.setdefault(l["prenom"], groupe(l.get("categorie", "")))
    faits = [r for r in rapport if r.get("fichier") and "ERREUR" not in str(r.get("alertes", ""))]
    total = sum(int(r["quantite"]) for r in faits)

    # --- rangement ------------------------------------------------------------
    socle, _ = mp.solide_socle(cfg)
    d_essai, d_socles = dossier / D["essai"], dossier / D["socles"]
    d_plaq, d_prenoms = dossier / D["plaquettes"], dossier / D["prenoms"]
    for f in sorted(stl.glob("calibration_*.stl")):
        _deplacer(f, d_essai / D["separes"] / f.name)
    if (stl / "socle.stl").exists():
        _deplacer(stl / "socle.stl", d_socles / "socle.stl")
    if plaquette:
        for f in sorted(stl.glob("plaquette_*.stl")):
            _deplacer(f, d_plaq / D["separes"] / f.name)
        pl = plaquette_pieces(cfg)
        morceaux = [(n, pl[k], i) for i, (n, k) in enumerate((("fond", "blanc"), ("texte", "texte"), ("cadre", "decor")), 1)
                    if pl.get(k) is not None]
        d_plaq.mkdir(parents=True, exist_ok=True)
        ecrire_3mf([_objet("plaquette", morceaux)], d_plaq / "plaquette.3mf")
    lignes, couleurs_init = [], {}
    for r in faits:
        g = groupes.get(r["prenom"], "tous")
        nom_c, hexa = couleur(cfg, cle_couleur("lettre", g))
        d_init = dossier / f"{D['initiales']}_{nom_dossier(nom_c)}"
        couleurs_init.setdefault(d_init.name, [nom_c, hexa, 0, []])
        couleurs_init[d_init.name][2] += int(r["quantite"])
        couleurs_init[d_init.name][3].append(r["prenom"])
        fichiers = []
        if (stl / f"{r['fichier']}_lettre.stl").exists():
            fichiers.append(_deplacer(stl / f"{r['fichier']}_lettre.stl", d_init / f"{r['fichier']}_lettre.stl"))
        if lisere and (stl / f"{r['fichier']}_prenom.stl").exists():
            p = mp.construire(r["prenom"], cfg)
            d_prenoms.mkdir(parents=True, exist_ok=True)
            ecrire_3mf([_objet(r["prenom"], [("prénom", mp.solide_prenom(p, cfg), 1),
                                             ("liseré", mp.solide_lisere(p, cfg), 2)])],
                       d_prenoms / f"{r['fichier']}_prenom.3mf")
            fichiers.append(d_prenoms / f"{r['fichier']}_prenom.3mf")
            for suffixe in ("prenom", "lisere"):
                if (stl / f"{r['fichier']}_{suffixe}.stl").exists():
                    _deplacer(stl / f"{r['fichier']}_{suffixe}.stl", d_prenoms / D["separes"] / f"{r['fichier']}_{suffixe}.stl")
        elif (stl / f"{r['fichier']}_prenom.stl").exists():
            fichiers.append(_deplacer(stl / f"{r['fichier']}_prenom.stl", d_prenoms / f"{r['fichier']}_prenom.stl"))
        lignes.append((r, g, fichiers))
    try:
        stl.rmdir()                                         # vide : on l'enlève (sinon il reste, avec ce qui n'est pas à nous)
    except OSError:
        pass

    # --- l'essai : le prénom le plus long (le plus dur à emboîter) -------------
    imgs, essai = {}, None
    if faits:
        long = max(faits, key=lambda r: float(r.get("largeur_prenom") or 0))
        p = mp.construire(long["prenom"], cfg)
        d_essai.mkdir(parents=True, exist_ok=True)
        essai = d_essai / f"{long['fichier']}_marque-place_complet.3mf"
        kit_complet(p, cfg, socle, essai, groupes.get(long["prenom"], "tous"))
        try:
            imgs = images(mp.construire(faits[0]["prenom"], cfg), cfg, socle, dossier / "apercus" / "notice",
                          groupes.get(faits[0]["prenom"], "tous"))
        except Exception:                                    # noqa: BLE001 (pas d'images : la notice reste utile)
            imgs = {}

    # --- la notice --------------------------------------------------------------
    rel = lambda chemin: chemin.relative_to(dossier).as_posix()                          # noqa: E731
    pastille = lambda hexa: f'<span class="pastille" style="background:{hexa}"></span>'  # noqa: E731
    c = lambda cle: couleur(cfg, cle)                                                     # noqa: E731
    h = [f"""<!DOCTYPE html><html lang="{langue}"><head><meta charset="utf-8"><title>{e(T['titre'])} — Lettrine</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:28px auto;max-width:1080px;color:#24211d;line-height:1.5;padding:0 18px}}
h1{{margin:0 0 4px}} h2{{margin-top:38px;border-bottom:2px solid #e4ded3;padding-bottom:4px}}
table{{border-collapse:collapse;margin:10px 0;width:100%}} td,th{{border:1px solid #d8d2c6;padding:6px 10px;text-align:left;vertical-align:top}}
th{{background:#f4f0e8}} .note{{color:#5f5a52}} code,.f{{font-family:Consolas,monospace;font-size:.92em}}
.pastille{{display:inline-block;width:14px;height:14px;border-radius:50%;border:1px solid #8a847a;vertical-align:-2px;margin-right:5px}}
.etapes{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}} figure{{margin:0}}
figure img{{width:100%;border:1px solid #e4ded3;border-radius:8px;background:#faf8f4}} figcaption{{color:#5f5a52;font-size:.92em}}
.alerte{{background:#fff4e0;border-left:4px solid #d9962b;padding:8px 12px}} ol li{{margin:6px 0}}
.planche{{max-width:100%;border:1px solid #e4ded3;border-radius:8px;margin:6px 0}}</style></head><body>
<h1>{e(T['titre'])}</h1>
<p class="note">{e(T['resume'].format(n=total, p=len(faits), date=time.strftime('%d/%m/%Y')))}</p>
<p><b>{e(T['sommaire'])}</b></p>"""]
    if arrete:
        h.append(f'<p class="alerte">{e(T["arrete"])}</p>')
    erreurs = [r["prenom"] for r in rapport if "ERREUR" in str(r.get("alertes", ""))]
    if erreurs:
        h.append(f'<p class="alerte">{e(T["erreurs"].format(n=len(erreurs), noms=", ".join(erreurs)))}</p>')

    # 1. essai
    h.append(f"<h2>{e(T['essai_titre'])}</h2><p>{T['essai_texte'].format(dossier=e(D['essai']))}</p><ul>")
    if essai:
        h.append(f"<li>{T['essai_kit'].format(fichier=e(essai.name), prenom=e(long['prenom']))}</li>")
    h.append(f"<li>{T['essai_calib'].format(mot=e(cfg.calibration_mot))}</li></ul>")

    # 2. pièces
    h.append(f"<h2>{e(T['pieces_titre'])}</h2><table><tr><th>{T['col_piece']}</th><th>{T['col_dossier']}</th>"
             f"<th>{T['col_combien']}</th><th>{T['col_couleur']}</th></tr>")
    nc, hx = c("socle")
    h.append(f"<tr><td>{e(T['socle'])}</td><td class='f'>{e(D['socles'])}/socle.stl</td>"
             f"<td>{e(T['fois'].format(n=total))}{e(T['rab'])}</td><td>{pastille(hx)}{e(nc)}</td></tr>")
    if plaquette:
        cles = (("plaquette_fond", 1), ("plaquette_texte", 2), ("plaquette_cadre", 3))
        coul = "<br>".join(f"{n}. {pastille(c(k)[1])}{e(c(k)[0])}" for k, n in cles)
        h.append(f"<tr><td>{e(T['plaquette'])}</td><td class='f'>{e(D['plaquettes'])}/plaquette.3mf</td>"
                 f"<td>{e(T['fois'].format(n=total))}{e(T['rab'])}</td><td>{coul}</td></tr>")
    for nom_d, (nom_c, hexa, n, prenoms) in couleurs_init.items():
        h.append(f"<tr><td>{e(T['initiales'])}</td><td class='f'>{e(nom_d)}/</td>"
                 f"<td>{e(T['un_par'].format(n=n))}</td><td>{pastille(hexa)}{e(nom_c)}</td></tr>")
    if lisere:
        coul = f"1. {pastille(c('prenom')[1])}{e(c('prenom')[0])}<br>2. {pastille(c('lisere')[1])}{e(c('lisere')[0])}"
        titre = T["prenoms_lisere"]
    elif cfg.production_prenoms == "groupes":
        vus = {cle_couleur("prenom", g) for _, g, _ in lignes}
        coul = "<br>".join(f"{pastille(c(k)[1])}{e(c(k)[0])}" for k in sorted(vus))
        titre = T["prenoms"]
    else:
        coul, titre = f"{pastille(c('prenom')[1])}{e(c('prenom')[0])}", T["prenoms"]
    h.append(f"<tr><td>{e(titre)}</td><td class='f'>{e(D['prenoms'])}/</td><td>{e(T['un_par'].format(n=total))}</td>"
             f"<td>{coul}</td></tr></table>")

    # comment imprimer
    hauteurs = []
    if lisere:
        hauteurs.append(T["h_lisere"].format(z=f"{cfg.prenom_epaisseur:g}".replace(".", "," if langue == "fr" else ".")))
    if plaquette:
        z = mp.caler_sur_couches(cfg.plaquette_fond, 0.20, 0.20)
        hauteurs.append(T["h_plaquette"].format(z=f"{z:g}".replace(".", "," if langue == "fr" else ".")))
    h.append(f"<h3>{e(T['comment_titre'])}</h3><ul><li>{T['comment_bambu']}</li>"
             f"<li>{T['comment_autre'].format(separes=e(D['separes']))}</li>")
    if hauteurs:
        h.append(f"<li>{T['comment_mono'].format(hauteurs=e(' ; '.join(hauteurs)))}</li>")
    h.append("</ul>")

    # le détail par invité
    h.append(f"<h3>{e(T['par_invite'])}</h3><table><tr><th>{T['col_prenom']}</th><th>{T['col_qte']}</th>"
             f"<th>{T['col_init']}</th><th>{T['col_fichiers']}</th><th>{T['col_remarques']}</th></tr>")
    for r, g, fichiers in lignes:
        nom_c, hexa = c(cle_couleur("lettre", g))
        alertes = [a for a in str(r.get("alertes") or "").split(" | ") if a]
        h.append(f"<tr><td>{e(r['prenom'])}</td><td>{int(r['quantite'])}</td><td>{pastille(hexa)}{e(str(r.get('initiales', '')))}</td>"
                 f"<td class='f'>{'<br>'.join(e(rel(f)) for f in fichiers)}</td>"
                 f"<td>{'<br>'.join(e(lisible(a, langue)) for a in alertes) or T['aucune']}</td></tr>")
    for r in rapport:
        if r not in faits:
            h.append(f"<tr><td>{e(r['prenom'])}</td><td>{int(r['quantite'])}</td><td></td><td></td>"
                     f"<td>{e(lisible(str(r.get('alertes') or ''), langue))}</td></tr>")
    h.append("</table>")

    # 3. assembler
    h.append(f"<h2>{e(T['assembler_titre'])}</h2><ol><li>{T['etape1']}</li><li>{T['etape2']}</li>"
             f"<li>{T['etape3'] if plaquette else e(T['etape3_gravure'])}</li></ol><div class='etapes'>")
    for cle, legende in (("eclate", "img_eclate"), ("monte", "img_monte"), ("plat", "img_plat")):
        if cle in imgs:
            h.append(f"<figure><img src='apercus/notice/{imgs[cle]}' alt=''><figcaption>{e(T[legende])}</figcaption></figure>")
    h.append("</div>")
    planches = sorted((dossier / "apercus").glob("planche_*.png"))
    if planches:
        h.append(f"<p>{e(T['planche'])}</p>" + "".join(f"<img class='planche' src='{e(rel(f))}' alt=''>" for f in planches))

    if plateaux is not None and (plateaux / "LISEZ-MOI.html").exists():
        lien = rel(plateaux / "LISEZ-MOI.html")
        h.append(f"<h2>{e(T['bambu_titre'])}</h2><p>{T['bambu_texte'].format(lien=e(lien))}</p>")
    h.append(f"<h2>{e(T['fichiers_titre'])}</h2><ul class='note'><li>{T['f_reglages']}</li><li>{T['f_liste']}</li>"
             f"<li>{T['f_rapport']}</li><li>{T['f_apercus']}</li></ul></body></html>")
    notice = dossier / NOTICE
    notice.write_text("\n".join(h), encoding="utf-8", newline="\n")
    return notice
