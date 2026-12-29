# Architecture et logique de Lettrine

Ce document explique **comment le code marche et pourquoi il est fait ainsi**. Il est écrit pour quelqu'un qui
reprend le projet sans avoir suivi sa conception. Le code lui-même est commenté en français ; ici on donne la vue
d'ensemble, les raisons des choix et les pièges déjà rencontrés.

---

## 1. Les fichiers

| Fichier | Rôle | Taille |
|---|---|---|
| `marque_places.py` | Le générateur : tout ce qui produit de la géométrie et des fichiers | ~2 000 lignes |
| `apercus.py` | Les images : vues de face 2D, planches, comparatif des polices, rendus 3D. Facultatif : le générateur marche sans | ~450 lignes |
| `bambu.py` | Pilote la ligne de commande de Bambu Studio : plateaux .3mf disposés et tranchés, temps et grammes | ~600 lignes |
| `production.py` | Les plateaux de production : rangement serré par famille et par couleur, tranchage, plans, suivi | ~1 050 lignes |
| `tableau_de_bord.py` / `.html` | Tableau de bord local (127.0.0.1) des plateaux produits : plan, durée, état, notes | ~530 lignes |
| `sparrow_en_direct.py` | Facultatif : regarder sparrow ranger les prénoms en direct | ~150 lignes |
| `notice.py` | Après « Tout générer » : range les pièces par dossier, écrit les .3mf multi-pièces et le mode d'emploi `A_LIRE_EN_PREMIER.html` (FR / EN) | ~500 lignes |
| `lettrine_app.py` + `interface/` | L'interface (voir la dernière section) | ~1 150 + ~1 000 lignes |
| `tests.py` | 69 tests, lançables sans pytest (`python tests.py`) ou avec | ~1 300 lignes |
| `config.toml` | Tous les réglages, commentés | ~140 lignes |
| `prenoms_exemple.csv` / `.json` | 60 prénoms d'exemple (30 hommes, 30 femmes) choisis pour leurs difficultés | — |
| `fonts/` | 18 polices libres (OFL) et leurs licences (`fonts/licences/`) | — |

Dépendances (`requirements.txt`) : `numpy`, `shapely` ≥ 2, `manifold3d` ≥ 3, `uharfbuzz`, `matplotlib`
(aperçus), `pillow` (plans et icône), `spyrrow` (rangement des plateaux de production), `openpyxl` (listes Excel `.xlsx`). Python 3.11 ou plus récent (lecture du TOML intégrée).
Développé avec Python 3.13, shapely 2.2, manifold3d 3.5, uharfbuzz 0.57, numpy 2.5.

Pourquoi ces bibliothèques :

- **uharfbuzz** fait la mise en forme du texte. C'est indispensable pour une écriture manuscrite : c'est lui qui
  applique les ligatures et les variantes de liaison de la police, et qui place les accents. Une simple lecture
  des contours glyphe par glyphe (fontTools seul) donnerait des lettres mal raccordées.
- **shapely** fait toute la géométrie 2D : unions, décalages de contour (`buffer`), mesures.
- **manifold3d** fait le 3D : extrusions et opérations booléennes, avec la garantie de sortir des solides fermés.
- Le STL est écrit à la main avec numpy (30 lignes), pour ne pas dépendre d'une bibliothèque de plus.

Pourquoi Python et pas un script Fusion 360 : cent prénoms à traiter sans clic, des tests automatiques, des
contrôles chiffrés sur chaque pièce, et rien à installer d'autre que Python.

---

## 2. Le principe : tout en 2D, puis une extrusion

Toutes les pièces sont des **formes planes extrudées**. La lettre est un contour extrudé sur 5 mm, avec une poche ;
le prénom est un contour extrudé sur 3 mm. Donc tout ce qui est difficile (le jeu, les raccords, les mesures)
se règle en 2D avec shapely, où c'est simple, fiable et rapide. Le 3D ne fait qu'empiler des tranches.

Seul le socle est vraiment en 3D (profil extrudé, mortaise soustraite, gravure inclinée soustraite).

### Le trajet d'un prénom

```
"Jacques-Antoine"
      │
      ├─ initiales()           -> "J-A"
      ├─ forme_initiales()     -> contour des grosses lettres (réduites si plus larges que le socle)
      ├─ forme_prenom()        -> contour du prénom, d'un seul tenant, à la bonne taille
      ├─ placer_prenom()       -> prénom centré sur la lettre, hauteur ajustée si l'accroche est faible
      │
      └─ construire()          -> objet Piece : lettre + plinthe + tenon, poche, prénom, mesures, alertes
             │
             ├─ solide_lettre()   deux tranches : le fond plein, puis le dessus moins la poche
             ├─ solide_prenom()   deux tranches : les 2 premières couches rentrées, puis le reste
             ├─ controler()       assemblage virtuel dans le socle : rien ne doit se chevaucher
             └─ ecrire_stl()      J-A_jacques-antoine_lettre.stl / _prenom.stl
```

`generer()` fait la boucle sur tous les invités, écrit le socle et les pièces de calibration une fois, puis le
rapport et les aperçus.

---

## 3. Les deux repères

C'est la source d'erreur numéro un quand on modifie le code.

**Repère d'assemblage (2D, objets `Piece`).** On regarde le marque-place de face, comme l'invité.
`x = 0` au centre du tenon, `y = 0` sur le dessus du socle. La lettre monte (`y > 0`), le tenon descend (`y < 0`).
La plinthe occupe `0 ≤ y ≤ 3`.

**Repère d'impression (3D, fichiers STL).** La pièce est couchée sur le plateau, `z = 0` en bas.

- Lettre : la poche est ouverte **vers le haut**. Le fond plein (3,5 mm) est contre le plateau.
- Prénom : la face posée sur le plateau est **celle qui entre dans la poche**. La face visible est donc celle du
  dessus à l'impression. Il n'y a pas d'effet miroir à gérer : on lit le prénom à l'endroit vu de dessus.
- Socle : posé sur son fond, `y = 0` est la face avant (côté invité), la mortaise est sur le plat arrière.

`assembler()` fait passer la lettre et le prénom du repère d'impression à leur position debout dans le socle
(rotation de 90° autour de x). Elle ne sert qu'aux contrôles et aux rendus.

---

## 4. Les mécanismes, un par un

### 4.1 Le jeu d'emboîtement (`construire`, section « poche »)

```python
poche = prenom.buffer(jeu_poche)  ∩  lettre
```

`buffer(jeu_poche)` décale le contour du prénom de 0,12 mm **partout, perpendiculairement au trait**. C'est un choix
délibéré, à la place d'une mise à l'échelle : avec une échelle de 102 %, un prénom de 90 mm gagnerait 0,9 mm de
chaque côté et un point de i presque rien. Avec un décalage, le jeu est le même partout, quel que soit le prénom.

La mortaise a **son propre jeu** `jeu_mortaise` (0,10 calibré, 0,12 par défaut pour un poil de marge) : tenon + jeu de chaque
côté. Les deux réglages sont bornés à 0–0,5 mm dans `verifier()` (au-delà, c'est une faute de frappe), et l'ancien
réglage unique `jeu` est refusé avec un message qui explique quoi écrire à la place. `test_jeux_separes` vérifie
que chacun ne touche qu'à sa pièce.

Pour vérifier un jeu en conditions réelles : `solides_essai_jeu` (et `python bambu.py essai-jeu`) produit la
lettre d'un vrai prénom pour plusieurs `jeu_poche`, chacune marquée « 10 », « 12 »… gravé sur le dessus du tenon
(caché dans le socle), et un seul prénom.

Une poche qui longe le bord de la lettre laisserait une lamelle de moins de 0,8 mm, inimprimable. Ces lamelles
sont retirées, mais **seulement celles qui touchent la poche** : une première version les retirait partout et
arrondissait les coins vifs de la lettre, ce qui faussait le contrôle du volume de la poche sur tous les prénoms.

### 4.2 Le prénom d'un seul tenant (`raccorder_ilots`)

Un prénom sort de la police en plusieurs morceaux : le corps, les points des i, les accents, le tiret, parfois une
capitale non liée. Or il doit être **une pièce** qu'on pose d'un geste dans la poche.

Le plus gros morceau sert de corps. Les autres y sont raccordés un par un, du plus proche au plus lointain :

- mode `deplacer` (défaut) : l'îlot **glisse** jusqu'à mordre de 0,8 mm sur le corps. Verticalement s'il est
  au-dessus ou en dessous (un point de i descend sur sa hampe), horizontalement s'il est à côté (une capitale
  se rapproche du reste). Le dessin reste naturel.
- mode `pont` : l'îlot ne bouge pas, une barrette de 1,6 mm le relie au corps. Plus fidèle à la police, moins joli.

Si le glissement n'aboutit pas, la fonction se rabat toute seule sur un pont.

Conséquence pour le choix des polices : une police dont les lettres **ne se touchent pas** (Kaushan Script,
Yellowtail) oblige à trop déplacer les lettres et donne un résultat laid. Les polices retenues sont toutes liées.

### 4.3 Les liaisons trop fines (`col_minimal`)

Entre deux lettres liées, le trait peut être très fin, et le prénom casserait là. `col_minimal` mesure la largeur
du passage le plus étroit entre deux gros morceaux : on érode la forme petit à petit (par pas de 0,1 mm) jusqu'à
ce qu'elle se coupe en deux, puis on affine par dichotomie.

Si ce col fait moins de 1,2 mm, tout le prénom est épaissi (`buffer` positif, 0,5 mm au plus).

Piège rencontré : une première version cherchait directement par dichotomie. Elle se trompait, parce qu'une forme
fine peut **disparaître** entièrement sous l'érosion sans jamais se scinder. D'où le balayage d'abord.

### 4.4 Les initiales composées (`forme_initiales`)

« J-C » n'est pas écrit avec la police d'un bloc : le tiret des polices grasses est très large et flotte entre les
lettres. Les lettres sont posées une par une, espacées de 14 % de la hauteur, et le tiret est **dessiné par le
code** : une barre qui s'allonge de chaque côté jusqu'à mordre de 2 mm dans la matière des lettres, quand elle
existe à cette hauteur. La plinthe relie de toute façon les lettres par le bas.

Si l'ensemble dépasse la largeur limite (celle du socle par défaut), tout est réduit en proportion, en trois
passes au plus.

### 4.5 La taille du prénom (`forme_prenom`)

Taille nominale : corps de 42 % de la hauteur de lettre. Le prénom est réduit s'il dépasse
`max(largeur de la lettre, largeur du socle) + 2 × prenom_debord_max`, soit 103 mm avec les réglages actuels
(16,6 mm par côté, +10 % sur les prénoms longs).

Jeu en plus sur les petites formes (`_poche`) : `jeu_ilots` grossit la poche autour des îlots raccordés
(points des i, accents), dont `raccorder_ilots` rend la position finale via son argument `ilots`. `jeu_trous`
agrandit la poche dans les boucles du prénom. Une pointe de lettre restée dans une boucle et trop fine pour la buse
(moins de 1,6 mm) est creusée en entier. On ne fait qu'agrandir la poche, jamais la rétrécir.

Piège rencontré : la limite a d'abord été calée sur la **lettre seule**. Résultat : « Iphigénie » sur un I de 16 mm
tombait à 44 % de sa taille. La référence est donc le plus large des deux, lettre ou socle.

### 4.6 La plinthe et le tenon (`construire`)

Beaucoup de lettres n'ont presque rien en bas au centre : J, P, V, Y, T, ou le bas arrondi de C, G, O, S. Un
tenon collé directement dessous tiendrait par quelques millimètres. D'où la **plinthe** : une barre de 3 mm sur
toute la largeur de la lettre (30 mm au moins), dans laquelle la lettre s'enfonce de 1,5 mm pour que les bas
arrondis aient une vraie surface de contact. Le tenon part du milieu de la plinthe.

Cas du **Q** : sa queue descend 10 mm sous la ligne de base. Calée sur son point le plus bas, la lettre se posait
sur le bout de sa queue et flottait au-dessus de la plinthe, plus haute que toutes les autres. Désormais, ce qui
descend de plus de 1,5 % sous la ligne de base (`descente_max_ratio`) plonge dans la plinthe : le rond du Q est à la
hauteur de celui du O.

**Mode par défaut : `plinthe_mode = "si_besoin"`** (la barre fermait le M).
`_appui_sans_plinthe` enfonce la lettre dans le socle par pas de 0,1 mm, jusqu'à `plinthe_enfoncement`, et
s'arrête dès qu'elle s'appuie sur au moins `plinthe_contact_min` (10 mm) de tenon. La partie sous le dessus du socle
est coupée : le bas d'un O devient un pied plat. Si l'appui n'est jamais atteint (A, H, K, N, R, W, X, initiales
composées), on retombe sur la barre du mode « lettre ». Les lettres de `plinthe_jambe` (F, P) sont centrées sur
leur plus large appui au sol, la jambe, au lieu du milieu de leur boîte. Sinon la jambe tombe à côté du tenon.
La pointe du M ne fait que 12–13 mm : l'ouverture de la mortaise (16 mm) se voit un peu de chaque côté.
`plinthe_sabot` la cache (désactivé par défaut). `infos["plinthe"]` donne la hauteur de barre réelle (0 sans barre)
et sert aux contrôles de la poche.

Sans plinthe du tout (`plinthe_hauteur = 0`), le code fait monter le tenon jusqu'à trouver assez de matière et
prévient si c'est trop haut. Ce mode existe et il est testé, mais il est déconseillé.

Le bout du tenon est biseauté pour entrer facilement ; l'entrée de la mortaise est chanfreinée ; la mortaise est
0,3 mm plus profonde que le tenon pour que la plinthe plaque bien sur le socle.

### 4.7 Le pied d'éléphant (`solide_prenom`)

Les premières couches d'une impression s'écrasent et débordent un peu. Sur le prénom, c'est justement la face qui
entre dans la poche. Ses deux premières couches (0,4 mm) sont donc rentrées de 0,2 mm. Bambu Studio a aussi un
réglage de compensation ; les deux peuvent se cumuler, à surveiller pendant la calibration.

### 4.8 Le socle (`solide_socle`)

Un profil à cinq points (le pupitre) extrudé sur la largeur, moins la mortaise, moins la gravure. La gravure est
le texte extrudé, **tourné de l'angle de la pente** et enfoncé de 0,9 mm dans celle-ci. La pente de 32° s'imprime
sans support ; elle montre un effet d'escalier, d'où le conseil de couches fines pour cette pièce.

**Les arêtes arrondies** (`_socle_arrondi`, quand `socle_arrondi` > 0 ; 1 mm validé à l'impression) : le profil
(congé avant compris, au rayon `max(socle_conge, socle_arrondi)`) est convexe, donc le socle est la somme de
Minkowski du pupitre rentré de r et d'un noyau convexe = l'enveloppe convexe du noyau posé à chaque sommet
(`hull_points`). Noyau : demi-sphère de rayon r en haut ; en bas un cylindre fini par un cône à 45°, d'où le
chanfrein `socle_chanfrein_dessous` (≤ r) au pourtour du dessous. **Jamais d'arrondi au dessous** : il serait en
porte-à-faux sur le plateau. Mortaise et poche sont creusées après : elles restent vives (emboîtements calibrés).
Contrôle : même volume qu'un modèle de référence fait en CAO à 1,4 mm³ près (33 396 / 33 397,5 mm³, mortaise 0,10).

**La gravure** (`forme_ligne`, `forme_gravure`, `mesures_gravure`) :

- chaque ligne a sa police, sa graisse, sa hauteur (celle d'un H de la police) et son **épaississement** ;
- `socle_ligne1` peut contenir `\n` : il est alors coupé en plusieurs lignes, toutes dans la police de la ligne 1 ;
- chaque `♥` du texte est remplacé par un **cœur dessiné par le code** (`forme_coeur`, courbe en sinus), centré à
  mi-hauteur des chiffres. Pas de police de symboles, pas d'emoji ;
- les lignes s'empilent sur leur **vrai tracé** (boucles et jambages de Great Vibes compris) : `socle_interligne`
  est le blanc réel entre deux lignes. Le bloc est centré sur la pente ;
- **épaississement** : Great Vibes a des déliés de 0,12 à 0,14 mm, infaisables en creux avec une buse de 0,4. Le
  tracé est décalé vers l'extérieur (`buffer`) de `epaississement_ligne1` ; chaque trait gagne deux fois cette
  valeur. La ligne est réduite si, épaissie, elle dépasse la largeur utile ;
- `trait_le_plus_fin` mesure la largeur du trait le plus fin : la plus petite ouverture morphologique qui efface
  un bout de trait d'au moins 1 mm (les coins vifs ne perdent que des miettes plus courtes et ne comptent pas).
  Alerte sous `gravure_trait_min` (0,45). Avec les réglages par défaut, environ 0,48 mm pour la ligne 1
  (Parisienne épaissie de 0,17 mm) ;
- alerte aussi si le blanc en haut ou en bas de la pente descend sous `socle_marge_pente` (2 mm).

Les chiffres des pièces de calibration et d'essai utilisent `police_etiquettes` (Montserrat 700).

### 4.9 Les contrôles (`controler`)

Avant d'écrire les fichiers d'un invité :

1. la lettre et le prénom sont chacun **un seul solide**, non vide ;
2. le volume creusé correspond bien à une poche de 30 % ;
3. la poche n'entame ni la plinthe ni le tenon ;
4. **assemblage virtuel** : prénom dans la lettre, lettre dans le socle, et aucun volume ne se chevauche
   (intersection inférieure à 0,05 mm³). C'est la preuve géométrique que ça s'emboîte ;
5. le centre de gravité de l'ensemble tombe bien à l'intérieur de l'empreinte du socle.

Un contrôle raté donne une ligne `ERREUR` dans le rapport ; le fichier est quand même écrit, pour pouvoir l'examiner.

Les **alertes** sont différentes : ce sont des avertissements (prénom réduit, peu d'accroche, liaison fine).
La pièce est bonne, mais mérite un coup d'œil.

### 4.10 Des STL vraiment fermés (`triangles_propres`)

manifold calcule en double précision, le STL stocke en simple précision. À l'arrondi, deux sommets très proches
peuvent se confondre et donner des triangles plats : le trancheur voit alors un maillage troué. Avant écriture,
les sommets identiques sont fusionnés et les triangles dégénérés retirés. Les tests relisent les STL écrits et
vérifient que chaque arête appartient à exactement deux triangles.

### 4.11 Le poids des fichiers

La première version sortait 158 Mo pour 100 invités. Trois réglages ont ramené ça à 53 Mo sans effet visible :
`pas_courbe = 0.2` (longueur maximale d'un segment de courbe), `simplify(0.01)` après chaque opération qui crée
des points inutiles, et `quad_segs` réduit dans les `buffer`. Attention : ne pas simplifier plus fort que 0,01 mm
sur la poche, on mangerait le jeu.

---

## 5. Les invariants à ne pas casser

Tout changement doit laisser ces propriétés vraies. Les tests les couvrent.

1. Le prénom est **un seul polygone** ; la lettre avec sa plinthe et son tenon aussi.
2. La poche est le prénom **décalé de `jeu_poche`**, limitée à la lettre ; la mortaise est le tenon décalé de
   `jeu_mortaise`. Jamais une mise à l'échelle.
3. Profondeur de poche = `ratio_poche × epaisseur_lettre` ; le prénom est plus épais que la poche.
4. Aucune pièce n'a de surplomb : tout s'imprime à plat sans support.
5. La poche ne touche pas la plinthe ni le tenon.
6. Les STL sont fermés (chaque arête partagée par deux triangles).
7. Un prénom en échec n'arrête jamais le lot.
8. Aucune cote en dur : tout passe par `Config`.

---

## 6. Les aperçus (`apercus.py`)

- `dessiner_face` : la vue de face d'un marque-place, en couleurs. Le paramètre `cadre` impose le même cadrage à
  plusieurs dessins.
- `planche_invites` : une image par invité (cadrée serré) et des planches de 30 **à échelle commune**. C'est
  volontaire : sans ça, un J-C réduit à 60 % paraît aussi grand que ses voisins et on ne voit pas le problème.
- `planche_variantes` : pour faire trancher une décision. Une ligne par option, un prénom par colonne, même échelle
  partout ; chaque option est une fonction prénom -> `Config`, donc une option peut ne toucher que certains prénoms
  (ex. un socle plus large réservé aux composés). Chaque case passe aussi par `controler()`.
- `planche_polices` : compare les polices présentes dans `fonts/` sur trois prénoms pièges. Pour en essayer une
  nouvelle, déposer le `.ttf` dans `fonts/` et l'ajouter aux listes `POLICES_PRENOM` / `POLICES_LETTRE`.
- `rendre` : un petit moteur de rendu 3D écrit avec numpy (tampon de profondeur), sans carte graphique ni
  dépendance. Il sert à montrer l'objet assemblé. Celui-ci a l'avantage de marcher partout.

Les couleurs des aperçus sont trois constantes en tête de `apercus.py`. Elles n'ont aucun effet sur les STL.

---

## 6 bis. Bambu Studio (`bambu.py`)

Vérifié sous Windows 11 avec Bambu Studio **2.9.1.70**.

- **L'aide ne s'affiche pas** : `bambu-studio.exe --help` ne sort rien en console (exécutable graphique). Les
  options ont été relevées dans `BambuStudio.dll` puis essayées. Présentes et utilisées : `--orient 0`,
  `--arrange 1`, `--slice 0`, `--load-settings "imprimante.json;process.json"`, `--load-filaments`,
  `--curr-bed-type`, `--outputdir`, `--export-3mf`. Présentes, pas encore utilisées : `--export-slicedata`,
  `--skip-objects`, `--allow-rotations`, `--min-save`, `--export-png`, `--info`.
- Chaque appel écrit un **`result.json`** dans `--outputdir` : code retour, temps estimé (`total_predication`, en s),
  grammes par filament, encombrement de chaque objet. C'est là qu'on lit les chiffres, pas dans la console.
- **Piège : les profils en cascade.** Un profil Bambu hérite d'un parent (`"inherits"`), qui hérite d'un autre, etc.
  La ligne de commande ne remonte pas la cascade : avec les fichiers bruts, le plateau sort à 0 g et avec un temps
  faux (5 h au lieu de 1 h 26 pour la calibration). `profil_complet()` fusionne la cascade ; on cherche d'abord dans
  les profils de l'utilisateur (`%APPDATA%\BambuStudio\user\<compte>\`), puis dans les profils système
  (`resources\profiles\BBL\`). Les profils de l'utilisateur ne sont jamais modifiés : on écrit des copies aplaties à côté
  du plateau produit.
- **L'arrangement tourne les pièces autour de l'axe vertical** pour mieux les ranger, même avec `--orient 0`. Sans
  effet sur l'impression (elles restent à plat), mais les largeur/profondeur de `result.json` sont celles de la
  pièce tournée.
- Le .3mf produit avec `--slice 0` contient le G-code : on l'ouvre dans Bambu Studio, on vérifie, et on l'envoie
  soi-même. `bambu.py` n'envoie jamais rien à l'imprimante.
- `_reparations()` lit dans le .3mf ce que Bambu Studio a dû réparer à l'import (`mesh_stat`). Tout à zéro = le
  maillage est entré tel quel.
- La plaque (`bambu_plaque`) se règle dans config.toml (« Textured PEI Plate » par défaut).
- **Positions imposées** : avec `--arrange 0`, Bambu Studio garde exactement la position et la
  rotation des STL (à 0,03 mm près). `poser_stl()` tourne et pose une pièce au point voulu ; `plateau(...,
  arranger=False)` ; `positions_3mf()` relit l'encombrement réel de chaque pièce dans le .3mf (sans « arranger »,
  `result.json` ne donne plus les objets). C'est la base du rangement maison de `production.py`.
- Zone imprimable de l'A1, relue dans son profil : `printable_area` 0–256 × 0–256, `bed_exclude_area` vide.
  `head_wrap_detect_zone` = coin arrière droit (x 226–256, y 224–256), à laisser libre par prudence.
- `--filament-colour "#FFFFFF"` (paramètre `couleur`) ne change que la couleur affichée dans Bambu Studio.
- Le .3mf contient aussi `Metadata/top_1.png`, une **vue de dessus** du plateau.

---

## 6 ter. Les plateaux de production (`production.py`)

`python production.py` refait tout le dossier `IMPRESSION_FINALE/` : pièces (via `generer`), rangement, tranchage
(`bambu.plateau` pour une couleur, `bambu.projet_multicouleur` pour les plaquettes et les tests), plans, suivi.

- **Empreinte** : chaque pièce devient un masque sur une grille (`production_grille`, 0,5 mm) : les triangles non
  verticaux projetés vus de dessus, dessinés avec PIL, grossis de la moitié de l'écart voulu. Même rotation que
  `poser_stl` (`tourner_xy`), sinon la pièce posée ne correspond pas à sa place.
- **Rangement** (`ranger`) : premier plateau où ça rentre ; dans un plateau, la place libre est trouvée par
  corrélation FFT (occupation × masque) ; critère « bas » (rangées) ou « gauche » (colonnes) ; 4 orientations.
  32 ordres × 2 critères essayés **en parallèle** (un processus par cœur, `ProcessPoolExecutor` : sous Windows,
  tout script qui appelle `ranger` doit avoir son `if __name__ == "__main__":`). On garde le moins de plateaux, puis
  le dernier plateau le plus vide.
- **Pièces identiques et rectangulaires** (socles) : `gabarit_rectangles`, quadrillage exact (colonnes droites +
  bande de pièces tournées), `production_espace_identiques` (1 mm). Plaquettes : rangement normal à 1 mm.
- **Multicolore** : la zone `production_zone_tour` reste vide pour la tour de purge (Bambu la met en x 15, y 220).
  « Arranger » de la ligne de commande ne la prend pas en compte (« G-code conflicts » au tranchage).
- **Coin arrière droit** (détection d'enroulement) : utilisé, comme le fait « Arranger » de Bambu Studio.
- **Prénoms** (`production_prenoms`) : « lisere » = un seul lot pour tous les invités, chaque prénom = 2 pièces d'un objet
  (`solide_prenom` en blanc + `solide_lisere` en doré, bande de `lisere_largeur` posée de z 3,0 à 3,6, jamais plus
  large que le prénom : la poche ne change pas), plateaux AMS 2 bobines ; « uni » = un lot d'une couleur ;
  « groupes » = l'ancienne version (prénoms hommes / femmes séparés). Test B à 4 bobines : zone de tour agrandie
  [5, 140, 70, 256] et tour avancée en (15, 150) (`wipe_tower_x/y` en texte simple).
- **Rangement sparrow** (`ranger_sparrow`) : prénoms et majuscules (`production_rangeur_prenoms` /
  `_lettres`, écarts `production_espace_prenoms` / `_lettres`, 1 mm). Contours exacts, rotation libre ; contour
  d'une majuscule = silhouette vue de dessus de son STL (`contour_maillage`, extérieur seul). Les familles de
  lettres restent séparées par couleur (`lettre_femmes`, `lettre_hommes`), sans tour de purge.
- **Suivi** : CSV « ; » + BOM (Excel français). Les colonnes remplies à la main sont relues et gardées.

## 7. Les tests (`tests.py`)

54 tests, en une minute environ (les deux tests Bambu Studio se sautent si le logiciel est absent). Ils portent sur les règles du produit plutôt que sur le détail
du code : initiales, noms de fichiers, raccord des îlots, largeur des liaisons, poche à 30 % et jeu constant,
relief du prénom, tenon dans la mortaise, les 26 lettres, le mode sans plinthe, les polices de rechange, le socle,
maillages fermés, le Q, les débords, calibration, validation de la configuration, lecture des listes, génération complète.

La liste `PIEGES` en tête de fichier regroupe les prénoms difficiles. **Tout prénom qui pose un jour problème
doit y être ajouté.**

Vérification indépendante faite pendant le développement, hors tests : les STL d'un lot d'exemple ont été
relus avec `trimesh` (qui demande aussi `rtree`) et trouvés tous fermés. Ces deux bibliothèques ne sont pas dans
`requirements.txt` ; les installer seulement pour refaire cette vérification.

---

## 8. Ce qui est fragile ou améliorable

- **Windows** : tout tourne (Python 3.13 en `.venv`). Seul défaut trouvé et corrigé : `apercus.py` ne forçait
  pas la console en UTF-8 (« Rendus �crits ») ; les trois scripts appellent désormais `mp.console_utf8()`.
  Le CSV accepte l'UTF-8 et le format d'Excel (cp1252, séparateur `;`). Les noms de police contiennent des
  crochets (`Montserrat[wght].ttf`) : sans effet en Python, mais à mettre entre guillemets dans PowerShell.
- **L'estimation de matière** (`estimer_grammes`) est un ordre de grandeur. Le chiffre fiable sera celui du trancheur.
- **Le centre de gravité** est calculé comme si les pièces étaient pleines.
- **La génération prend environ une minute** pour 100 prénoms, sur un seul cœur. Inutile d'optimiser.
- **Les prénoms sur deux lignes** n'existent pas.
- **Les plateaux de production** demandent Bambu Studio pour le tranchage (`--sans-trancher` pour s'en passer).

## L'interface (lettrine_app.py + interface/)

- `lettrine_app.py` : petit serveur `http.server` sur 127.0.0.1:8766 (le tableau de bord de production est sur 8765),
  fenêtre Edge `--app`, arrêt deux minutes après le dernier signe de la page (sauf génération en cours). Contrôles
  `Host` / `Origin` pour qu'une page web ne puisse pas viser ce port.
- Les réglages voyagent en entier à chaque requête (dictionnaire de `Config`) ; `config_depuis()` convertit les types
  et appelle `Config.verifier()` : un réglage refusé renvoie une erreur 400 avec le message français du générateur,
  que la page traduit (motifs `alertes_en` de `interface/textes.json`).
- Aperçu : `apercu()` renvoie les maillages (sommets float32 + triangles uint32 en base64) de la vue assemblée et
  de la vue à plat. Le socle et la plaquette (≈ 1 s pour le texte) sont mis en cache selon les seuls réglages qui
  les concernent (`_SANS_EFFET_SUR_SOCLE`).
- `texte_toml()` réécrit `config.toml` ligne à ligne : les commentaires restent, une valeur inchangée garde son
  écriture (0.30 ne devient pas 0.3), les `#` à l'intérieur des chaînes (« blanc #FFFFFF ») sont respectés.
- Pastilles de la liste : `Analyse` construit chaque prénom en tâche de fond (sans les contrôles 3D, ~0,15 s par
  prénom) ; une nouvelle demande annule la précédente.
- « Tout générer » : `mp.generer(..., progression=...)` dans un fil ; les plateaux Bambu passent par
  `production.py --config` dans un processus séparé (arrêté avec `taskkill /T` si on clique Arrêter).
- Page : HTML / CSS / JavaScript sans framework ; three.js r170 (module unique) et OrbitControls rangés dans
  `interface/vendor/three/` avec leur licence MIT. Les textes FR / EN sont dans `interface/textes.json` (un test
  vérifie que chaque clé existe dans les deux langues).

### Ce que la deuxième manche (« utilisateur lambda ») a ajouté

- **Listes** (`marque_places.lire_liste`) : `texte_des_octets()` reconnaît UTF-32 / UTF-16 (BOM, ou sans BOM par
  les octets nuls), UTF-8 avec ou sans BOM, sinon cp1252 (export Excel « CSV » en ANSI). Les en-têtes passent par
  `nom_de_colonne()` (minuscules, sans accents, sans espaces ni ponctuation, sans pluriel) puis la table `ENTETES`
  (prenom, nom, quantite, categorie et leurs synonymes FR / EN). `.xlsx` / `.xlsm` : première feuille via openpyxl ;
  `.xls`, `.ods`, `.numbers`, `.docx`, `.pdf` : refusés avec « Fichier > Enregistrer sous > CSV UTF-8 »
  (`CONVERTIR_EN_CSV`). Côté interface, `diagnostic_liste()` signale une liste vide, illisible, faite de chiffres ou
  de lignes trop longues.
- **Catégories facultatives** : groupe `tous` (pas de catégorie) → une seule couleur `lettre` ; `homme`/`femme` et
  leurs synonymes (`_HOMMES`, `_FEMMES`) → `lettre_hommes` / `lettre_femmes`. Même règle dans `production.py`
  (famille « LETTRES TOUS », jamais « LETTRES » seul : le motif de nettoyage `[1-9]_LETTRES_*` effacerait les autres)
  et dans `notice.py`.
- **Réglages** : `prenom_casse = "majuscule_initiale"` par défaut (pièce par pièce : « JOSÉ-luis » → « José-Luis »,
  « McKenzie » gardé) ; `initiales_tiret` (« toutes » : M-A, « premiere » : M). `charger_config` passe par
  `texte_toml_lisible()` (BOM, CRLF, CR seuls : un `.toml` retouché au Bloc-notes se rouvre) et l'interface écrit ses
  `.toml` en `\n`.
- **Remarques pour humains** : `alertes_humaines()` réécrit les alertes du générateur sans nom interne et y joint des
  actions (`{reglage, valeur}`, `{prenom}`, `{couper}`) que la page affiche en boutons ; `alertes_socle()` s'appuie
  sur `mp.tailles_texte_socle()` (hauteur réelle des capitales après réduction, seuil 3,5 mm) et ne propose « Passer
  sur deux lignes » que si `couper_aide()` vérifie que le résultat devient lisible. `POST /api/bornes` balaie les
  valeurs de chaque curseur avec `Config.verifier()` : les curseurs ne proposent que des valeurs acceptées.
- **Mon imprimante** : choix AMS / une couleur dans la page (`localStorage lettrine.imprimante`), qui règle
  `production_prenoms` (liseré ou uni) et `socle_decor` (plaquette ou gravure). Défaut AMS gardé (le rendu de référence), mais la question
  est posée au premier lancement.
- **Liste gardée** : `POST /api/liste_en_cours` écrit `liste_en_cours.json` dans `%APPDATA%\Lettrine` (ou
  `LETTRINE_DONNEES`), relu au démarrage. Deuxième lancement du `.bat` : `deja_lance()` trouve la fenêtre ouverte,
  `transmettre_liste()` lui envoie la liste glissée (`/api/liste_externe`, relevée par le battement `/api/signe?page=1`)
  et une boîte de message prévient ; sans page active, la fenêtre est rouverte.
- **Tout générer** : dossier proposé `Documents\Lettrine\AAAA-MM-JJ nom de la liste` (`dossier_documents()`),
  `/api/dossier_etat` compte les STL déjà présents et propose « (2) ». Après `mp.generer`, `notice.preparer_dossier()`
  déplace les STL de `stl/` vers `0_ESSAI…`, `1_SOCLES`, `2_PLAQUETTES`, `3_INITIALES_<couleur>`, `4_PRENOMS`
  (+ `pieces_separees/`), écrit `plaquette.3mf` (3 pièces), un `.3mf` prénom + liseré par invité, un kit complet
  pour l'essai, les images de montage (`apercus/notice/`) et `A_LIRE_EN_PREMIER.html`, ouvert à la fin. L'onglet
  *Plateaux* et la route `/generation/` ne montrent que `plateaux_bambu/` de la dernière génération de la séance
  (jamais `IMPRESSION_FINALE`).
- **Variables d'environnement** (tests) : `LETTRINE_NE_PAS_OUVRIR` (n'ouvre ni navigateur ni Explorateur),
  `LETTRINE_DONNEES` (dossier de la liste gardée), `LETTRINE_SANS_FENETRE` (pas de boîte de message).
- **`Lancer Lettrine.bat`** : refuse de tourner depuis un ZIP non extrait (`.zip` dans le chemin, dossier sous
  `%TEMP%`, fichiers absents), garde l'erreur de pip à l'écran (+ `.venv\pip_installation.log`) avec les causes
  fréquentes, et réinstalle les bibliothèques quand `requirements.txt` diffère de la copie
  `.venv\requirements_installees.txt`. Toutes les dépendances ont des roues Windows 64 bits pour Python 3.13, 3.14 et
  3.15 (vérifié le 29/12/2026 avec `pip download --only-binary`).
