# Lettrine

**[English below](#english)** · Français

![L'interface de Lettrine](docs/images/interface.png)

Lettrine fabrique, à partir d'une simple liste de prénoms, des **marque-places imprimés en 3D** : pour chaque invité,
une grosse initiale debout, avec son prénom en écriture manuscrite incrusté dedans, plantée dans un socle en pupitre
qui porte votre texte (« Camille & Antoine », une date…). Tout est généré en fichiers STL prêts à trancher, s'imprime
à plat, sans support, et s'emboîte sans colle.

![Un marque-place assemblé](docs/images/J_josephine_rendu.png)

| Les pièces à plat, telles qu'elles s'impriment | Un prénom composé : initiales « J-A » |
|---|---|
| ![Pièces à plat](docs/images/J_josephine_pieces.png) | ![Jacques-Antoine](docs/images/J-A_jacques-antoine_rendu.png) |

La planche d'aperçu produite à chaque génération (tous à la même échelle, pour tout relire d'un coup d'œil) :

![Planche de prénoms d'exemple](docs/images/planche_exemple.png)

Et un plateau de production rangé par `production.py` (prénoms imbriqués au plus serré, 1 mm d'écart) :

![Plateau de prénoms](docs/images/plateau_prenoms.png)

## Ce que fait Lettrine

Pour chaque prénom de la liste :

| Pièce | Fichier | Combien |
|---|---|---|
| L'initiale (lettre + plinthe + tenon), avec la poche du prénom | `J_josephine_lettre.stl` | 1 par invité |
| Le prénom manuscrit, **d'une seule pièce** (points, accents, trémas, tirets raccordés) | `J_josephine_prenom.stl` | 1 par invité |
| Le socle en pupitre (mortaise + poche de la plaquette), le même pour tous | `socle.stl` | 1 par invité |
| La plaquette du socle, avec votre texte en relief (3 fichiers, une couleur chacun) | `plaquette_fond.stl`, `plaquette_texte.stl`, `plaquette_cadre.stl` | 1 par invité |
| Les pièces de calibration du jeu d'emboîtement | `calibration_*.stl` | 1 fois |

Ce que le générateur gère tout seul :

- **initiales** : « Joséphine » → J ; « Jacques-Antoine » → J-A (tiret dessiné entre les lettres) ; « Éloïse » → E ;
  « Ana Sofia » → A (ou A-S, réglable) ;
- **un prénom = une pièce** : points des i, accents, trémas (Héloïse, Ismaël), tirets et capitales détachées sont
  raccordés automatiquement ;
- **prénoms longs** réduits pour ne pas trop déborder du socle, liaisons trop fines épaissies, initiales trop larges
  réduites ; les lettres à jambage (J, Q, g, y, p) et à queue restent alignées sur la plinthe ;
- **contrôles avant écriture** : pièces d'un seul tenant, poche à la bonne profondeur, assemblage virtuel sans
  chevauchement, centre de gravité au-dessus du socle, maillages fermés ;
- un **rapport** (`rapport.csv`, s'ouvre dans Excel) avec les mesures et les alertes de chaque prénom.

En option :

- `production.py` range toutes les pièces sur **le moins de plateaux possible** (une couleur par plateau, rangement
  sur le vrai contour des pièces, prénoms imbriqués par [sparrow](https://github.com/JeroenGar/sparrow)), les tranche
  avec la ligne de commande de Bambu Studio, et écrit un plan par plateau et des fichiers de suivi ;
- `tableau_de_bord.py` ouvre un tableau de bord local des plateaux produits (plan, durée, poids, bobines, état,
  notes, ouverture dans Bambu Studio d'un clic).

**Rien n'est jamais envoyé à l'imprimante** : Lettrine prépare des fichiers, vous les ouvrez et lancez vous-même.

## Démarrage rapide : l'interface

Pas besoin de toucher au code ni à `config.toml` : **double-cliquez sur `Lancer Lettrine.bat`**. Une fenêtre s'ouvre.

0. **Mon imprimante** (première question, en haut à droite) : *Plusieurs couleurs (AMS)* — prénom bordé d'un
   liseré, plaquette en relief en 3 couleurs — ou *Une seule couleur* — prénom d'une couleur, texte gravé dans le
   socle, une pièce = une bobine. Le choix est retenu et se change à tout moment.
1. **La liste** (à gauche) : glissez votre liste d'invités (Excel `.xlsx`, CSV, TXT un prénom par ligne, ou JSON —
   voir [La liste des invités](#la-liste-des-invités)), ou tapez les prénoms un par un, ou « Essayer avec la liste
   d'exemple ». Chaque prénom reçoit une pastille : ✓ rien à signaler, un chiffre = nombre de remarques, ! = à corriger ;
   le compteur « vérification n/N » suit l'analyse de toute la liste. **La liste est gardée** : fermer la fenêtre puis
   la rouvrir la retrouve telle quelle (Lettrine prévient aussi avant de fermer avec des changements non enregistrés).
2. **L'aperçu** (au centre) : cliquez un prénom, il apparaît en 3D (clic gauche pour tourner, molette pour zoomer).
   Onglets *Assemblé*, *Pièces à plat* (sur un plateau de 256 mm), **Toute la liste** (tous les marque-places de face,
   à la même échelle, ceux avec une remarque encadrés) et *Plateaux* (les plans de la dernière génération de la
   séance, s'il y en a). Sous l'aperçu : le prénom (modifiable), sa catégorie (facultative), la quantité, ses mesures
   et ses remarques en clair, avec un **bouton de correction** quand il y en a une simple : « Écrire « Paul-Martin » »
   pour un prénom en deux mots, « Une initiale : M » quand « M-A » rétrécit trop le marque-place, « Remonter le
   prénom », « Passer sur deux lignes » pour un texte de socle trop petit pour être lisible…
3. **Les réglages** (à droite), avec l'aperçu mis à jour à chaque changement :
   - *Texte du socle* : votre texte sur une ou deux lignes, la date (bouton ♥ pour un cœur), plaquette en relief ou
     texte gravé, **forme de la plaquette** (8 formes dont ovale et arrondie), polices et tailles ; le texte d'exemple
     est surligné tant qu'il n'est pas remplacé ;
   - *Grande initiale* : police, hauteur, épaisseur, profondeur de la poche, initiales des prénoms composés ;
   - *Prénom* : police, majuscules, taille, épaisseur, hauteur sur la lettre, **liseré** (2 couleurs) ou une couleur ;
   - *Socle* : largeur, profondeur, hauteurs avant / arrière (donc la pente), arrondi, congé, chanfrein ;
   - *Emboîtement* : jeux de la poche, de la mortaise et de la plaquette, tenon renforcé, taille du tenon ;
   - *Couleurs* : une couleur par pièce ; la même couleur de lettre pour tous par défaut, ou une couleur femmes /
     hommes si la liste a des catégories ;
   - *Réglages avancés* : tous les autres réglages de `config.toml`, avec leur commentaire comme aide.

   Les curseurs s'arrêtent aux valeurs que le générateur accepte, et les termes techniques (congé, chanfrein, tenon,
   mortaise, débord…) s'expliquent au survol.

   Les polices s'affichent écrites dans leur propre style ; **« Ajouter une police… »** (ou glisser un `.ttf` / `.otf`
   sur la fenêtre) la copie dans `fonts/`. Si une police n'a pas un caractère d'un prénom (un accent, un « ł »…),
   Lettrine le dit avant de fabriquer quoi que ce soit.
4. **« Enregistrer les réglages »** écrit dans `config.toml` (les commentaires sont gardés, seules les valeurs
   changent) ; « Enregistrer sous… » / « Ouvrir des réglages… » pour garder un fichier par fête ; « Revenir aux
   réglages d'origine » remet tout comme au départ.
5. **« Tout générer »** : le dossier proposé est neuf et daté (`Documents\Lettrine\2026-09-12 ma liste`) ; si le
   dossier choisi contient déjà des STL, Lettrine le signale et propose un dossier neuf. Lettrine fabrique toutes les
   pièces (avec progression et bouton Arrêter), puis **ouvre le mode d'emploi `A_LIRE_EN_PREMIER.html`** du dossier :
   combien de pièces de chaque sorte, dans quelle couleur, comment les imprimer (Bambu Studio ou autre trancheur, avec
   ou sans AMS), comment les assembler, avec images. Les pièces sont rangées par dossier :

   ```
   A_LIRE_EN_PREMIER.html        le mode d'emploi (FR ou EN, selon la langue de l'interface)
   0_ESSAI_a_imprimer_en_premier un marque-place complet + les 4 pièces de calibration
   1_SOCLES/                     socle.stl
   2_PLAQUETTES/                 plaquette.3mf (3 pièces déjà assemblées) + les 3 STL séparés
   3_INITIALES_<couleur>/        une lettre par prénom (un dossier par couleur s'il y a des catégories)
   4_PRENOMS/                    un prénom par invité (avec liseré : un .3mf prénom + liseré par invité)
   apercus/ rapport.csv liste.csv reglages_utilises.toml
   ```

   Si Bambu Studio est installé, une case propose aussi de préparer les plateaux `.3mf` rangés et tranchés
   (`production.py`, dossier `plateaux_bambu/`) ; sinon, ouvrez les fichiers dans votre trancheur.

Le bouton FR / EN en haut à droite passe l'interface en anglais (choix mémorisé). Relancer `Lancer Lettrine.bat`
alors que Lettrine est déjà ouvert ne crée pas de deuxième fenêtre : la liste glissée sur le `.bat` est envoyée à la
fenêtre ouverte (qui demande avant de remplacer la liste en cours). Tout reste sur votre ordinateur :
l'interface est une page servie par un petit serveur local (`127.0.0.1`), sans aucun accès à internet, et le
programme s'arrête tout seul après la fermeture de la fenêtre.

| Pièces à plat | Toute la liste | Choisir une police (en anglais) | Tout générer |
|---|---|---|---|
| ![Pièces à plat](docs/images/interface_pieces.png) | ![Toute la liste](docs/images/interface_liste.png) | ![Polices](docs/images/interface_polices.png) | ![Tout générer](docs/images/interface_generer.png) |

## Installation pour débutant (Windows)

1. **Récupérer Lettrine** : télécharger `Lettrine-….zip` sur la page
   [Releases](https://github.com/urattems/lettrine/releases/latest) (ou bouton vert « Code » > « Download ZIP »).
2. **Extraire le ZIP** (indispensable) : clic droit sur le fichier `.zip` téléchargé > **« Extraire tout… »** >
   « Extraire » (par exemple dans *Documents*). Ne lancez pas le `.bat` depuis l'intérieur du ZIP : Windows n'en
   sort qu'un morceau, et le `.bat` vous le dira (« extrais d'abord le dossier »).
3. **Double-cliquer sur `Lancer Lettrine.bat`** dans le dossier extrait.
   - Si Windows affiche **« Windows a protégé votre ordinateur »** (SmartScreen, normal pour un fichier téléchargé
     qui n'est pas signé) : cliquez **« Informations complémentaires »**, puis **« Exécuter quand même »**.
   - La première fois, il cherche **Python 3.11 ou plus récent** (3.13, 3.14 et 3.15 marchent : toutes les
     bibliothèques existent pour eux en 64 bits). S'il n'est pas installé, il propose de l'installer avec la commande
     officielle de Windows et **attend votre accord** (tapez `o` puis Entrée) :
     ```
     winget install -e --id Python.Python.3.13
     ```
     Ou installez-le vous-même : [python.org/downloads/windows](https://www.python.org/downloads/windows/) >
     dernière version de Python 3.13 > « Windows installer (64-bit) », en cochant **« Add python.exe to PATH »** sur le
     premier écran, puis relancez le `.bat` ;
   - il prépare ensuite l'environnement de Lettrine (un dossier `.venv` dans Lettrine) et télécharge les
     bibliothèques (quelques minutes, une seule fois, connexion internet nécessaire). En cas d'échec, l'erreur exacte
     reste affichée (et notée dans `.venv\pip_installation.log`) avec les causes fréquentes ; relancer le `.bat`
     reprend là où il en était.
4. Les fois suivantes, la fenêtre s'ouvre directement (après une mise à jour de Lettrine, le `.bat` met d'abord les
   bibliothèques à jour tout seul). Laissez la petite console noire ouverte pendant l'utilisation : elle se ferme
   toute seule après la fenêtre Lettrine.

Astuce : glisser une liste sur `Lancer Lettrine.bat` ouvre l'interface avec cette liste déjà chargée.

Pour désinstaller : supprimez le dossier Lettrine (Python, s'il a été installé, se retire depuis *Paramètres >
Applications*).

## Prérequis

- **Python 3.13** (3.11 minimum). Développé et testé sous **Windows 11** ; le générateur, les aperçus et les tests
  n'utilisent que Python et devraient marcher sous macOS et Linux (non testé). L'interface s'ouvre dans Edge sous
  Windows, dans le navigateur par défaut ailleurs (`python lettrine_app.py`).
- **Bambu Studio** (facultatif) : seulement pour préparer des plateaux `.3mf` tranchés (`bambu.py`,
  `production.py`, case de « Tout générer »). Les STL, eux, s'ouvrent dans n'importe quel trancheur.
- Réglages par défaut pensés pour une **Bambu Lab A1, buse 0,4, PLA** (plateau 256 × 256 mm).

## Installation à la main (macOS, Linux, ou sans le `.bat`)

```powershell
cd lettrine
py -3.13 -m venv .venv            # macOS / Linux : python3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt     # macOS / Linux : .venv/bin/python -m pip ...
.\.venv\Scripts\python.exe lettrine_app.py                        # l'interface
```

Dans les commandes ci-dessous, `python` désigne `.\.venv\Scripts\python.exe` (ou `.venv/bin/python`).

## Ligne de commande (pour aller plus loin)

Tout ce que fait l'interface existe aussi en ligne de commande (pratique pour automatiser) :

```powershell
# Toute une liste -> dossier sortie/
python marque_places.py prenoms_exemple.csv
python marque_places.py mes_invites.json --sortie mes_marque_places

# Un ou deux prénoms, pour un essai
python marque_places.py --prenom "Joséphine" --prenom "Jacques-Antoine" --sortie essai

# Essayer un autre jeu sans toucher à config.toml
python marque_places.py prenoms_exemple.csv --jeu-poche 0.14 --jeu-mortaise 0.10

# Images 3D (assemblé + pièces à plat), comparatif des polices, variantes de texte du socle
python apercus.py rendu "Joséphine" "Héloïse" --sortie sortie/apercus
python apercus.py polices
python apercus.py gravure

# Avec Bambu Studio : plateau de calibration tranché, mini-test d'emboîtement sur un vrai prénom
python bambu.py calibration
python bambu.py essai-jeu --prenom "Barthélémy" --jeux 0.10 0.12

# Production : tous les plateaux, rangés, tranchés, avec plans et suivi -> IMPRESSION_FINALE/
python production.py                          # liste = production_liste de config.toml
python production.py --liste mes_invites.csv --sans-trancher   # plus rapide, sans tranchage
python lettrine_app.py                        # l'interface (mes_invites.csv en argument : liste préchargée)
python tableau_de_bord.py                     # le tableau de bord (--raccourci : icône sur le bureau Windows)

# Les tests
python tests.py
```

Ce que produit `marque_places.py` :

```
sortie/
  stl/          les fichiers à imprimer (2 par prénom + socle + plaquette + 4 pièces de calibration)
  apercus/      une image par invité + des planches de 30 à la même échelle
  rapport.csv   mesures et alertes de chaque prénom
```

## La liste des invités

Plusieurs formats, au choix. Les prénoms identiques sont regroupés (le rapport indique combien en imprimer), les
espaces et caractères invisibles en trop retirés. La **catégorie est facultative** : sans elle, toutes les lettres
ont la même couleur (`lettre`) ; avec, les lettres des hommes et des femmes ont deux couleurs (`homme`, `garçon`,
`H`, `M`, `monsieur`, `man`, `boy`… → `lettre_hommes` ; `femme`, `fille`, `F`, `Mme`, `woman`, `girl`… → `lettre_femmes`).

**Excel** (`.xlsx`, première feuille) et **CSV** (UTF-8, UTF-8 avec BOM, export Excel « CSV (séparateur : point-virgule) »
en ANSI, UTF-16 ; séparateur `,`, `;` ou tabulation). Les en-têtes sont reconnus sans tenir compte des majuscules,
accents ni pluriels : `prénom`, `Prénoms`, `first name`, `name`, `nom`… ; `catégorie`, `category`, `genre`, `sexe`… ;
`quantité`, `quantity`, `nb`, `qté`… Pour un ancien `.xls`, un `.ods` ou un fichier Numbers : dans le tableur,
*Fichier > Enregistrer sous > CSV UTF-8*. Si une liste a l'air absurde (que des chiffres, des lignes très longues),
Lettrine le signale tout de suite. Voir `prenoms_exemple.csv` :

```csv
prenom,categorie
Joséphine,femme
Jacques-Antoine,homme
```

Une colonne `quantite` est facultative. Un simple fichier texte, un prénom par ligne, marche aussi.

**JSON** — voir `prenoms_exemple.json` :

```json
["Joséphine", "Jacques-Antoine"]
```

ou, avec catégorie et quantité :

```json
[
  {"prenom": "Joséphine", "categorie": "femme"},
  {"prenom": "Jacques-Antoine", "categorie": "homme", "quantite": 2}
]
```

Les deux listes d'exemple contiennent 60 prénoms inventés pour l'occasion (30 masculins, 30 féminins), choisis pour
leurs difficultés : composés (Jacques-Antoine, Charles-Édouard, Claire-Lise), accents et trémas (Éloïse, Héloïse,
Ismaël, Gaëlle, Maëlys, Aloïs), très courts (Lou, Noé, Ève), très longs (Barthélémy, Gwendoline, Bernadette),
jambages (Joachim, Quitterie, Yolande, Gaspard) et un espace (Ana Sofia).

## Les réglages principaux (`config.toml`)

Tout se règle dans l'interface, ou directement dans `config.toml`, commenté ligne à ligne (aucune valeur à modifier
dans le code). Une ligne absente reprend la valeur par défaut. Les plus utiles :

| Réglage | Défaut | Rôle |
|---|---|---|
| `socle_ligne1` | `"Camille & Antoine"` | **Votre texte** sur la plaquette du socle (`\n` = deux lignes) |
| `socle_ligne2` | `"14 ♥ 06 ♥ 2025"` | La deuxième ligne (une date…) ; chaque `♥` devient un cœur dessiné (texte d'exemple, signalé dans l'interface) |
| `prenom_casse` | `"majuscule_initiale"` | Écriture du prénom : majuscule au début (« JOSÉ-luis » → « José-Luis »), telle quelle, tout en minuscules ou en majuscules |
| `initiales_espace` / `initiales_tiret` | `"premiere"` / `"toutes"` | Initiales d'un prénom avec espace (« Ana Sofia ») / avec tiret (« Maud-Ange » → M-A, ou M seule) |
| `plaquette_modele` | `7` | Forme de la plaquette : 2, 3, 4, 5, 7 (historiques), 8 arrondie, 9 ovale, 10 ovale + filet |
| `socle_decor` | `"plaquette"` | `"plaquette"` : texte en relief sur une plaquette encastrée (multicolore) ; `"gravure"` : texte gravé dans le socle (une seule couleur) |
| `police_prenom` / `police_lettre` | Pacifico / Poppins Bold | Polices du prénom et de l'initiale (fichiers de `fonts/`) |
| `police_ligne1` / `police_ligne2` | Parisienne / Playball | Polices du texte du socle |
| `hauteur_lettre` | `65` | Hauteur de l'initiale, en mm |
| `lettre_tient_sur_socle` | `true` | Réduit l'initiale si elle est plus large que le socle ; `false` : elle garde sa taille |
| `lettre_queue_entiere` | `true` | Remonte les lettres à boucle (G, J, Y manuscrits) pour qu'elles ne soient pas coupées par le socle |
| `jeu_poche` | `0.12` | Jeu autour du prénom dans sa poche |
| `jeu_mortaise` | `0.12` | Jeu autour du tenon dans le socle |
| `jeu_plaquette` | `0.12` | Jeu autour de la plaquette dans la pente |
| `prenom_debord_max` | `16.6` | Débord maximal du prénom de chaque côté du socle (au-delà, il est réduit) |
| `socle_largeur` × `socle_profondeur` | `70 × 35` | Taille du socle |
| `socle_arrondi` / `socle_chanfrein_dessous` | `1.0` / `1.0` | Arêtes arrondies, chanfrein du dessous |
| `tenon_epaule` | `true` | Tenon renforcé sous les lettres rondes (O, C, S, D, G) |
| `production_liste` | `"prenoms_exemple.csv"` | La liste utilisée par `production.py` |
| `couleurs` | — | Couleurs affichées sur les plans (c'est la bobine chargée qui décide) |
| `bambu_imprimante`, `bambu_process`, `bambu_filament`, `bambu_plaque` | A1 0,4, 0.20 Standard, Generic PLA, Textured PEI | Profils Bambu Studio utilisés pour trancher (vos profils ne sont jamais modifiés) |

Le jeu d'emboîtement est un **décalage constant du contour** (le même partout, quel que soit le prénom), jamais une
mise à l'échelle.

## Conseils d'impression

Ce qui a été validé à l'impression (Bambu Lab A1, buse 0,4, PLA, profil 0.20 Standard) :

- **Calibrez d'abord** : imprimez les quatre `calibration_*.stl` (ou `python bambu.py calibration`), essayez le
  tenon dans les cinq mortaises et le « Oui » dans les cinq poches (marquées 10 à 30 centièmes), et reportez le plus
  petit jeu qui entre sans forcer dans `config.toml`. Les valeurs ne valent qu'avec votre filament et votre profil.
- **Jeux retenus** : prénom dans sa poche 0,12 mm ; **mortaise 0,12 mm** (0,10 tient déjà sans colle, 0,12 laisse
  un poil de marge) ; plaquette dans la pente 0,12 mm. Les boucles du prénom (e, a, o) et les petits îlots (points,
  accents) reçoivent 0,05 mm de plus, car ils sortent toujours un peu plus petits.
- **Socle arrondi** : arêtes arrondies de 1 mm, congé de 2 mm sous la plaquette, chanfrein à 45° de 1 mm au
  dessous (jamais d'arrondi au contact du plateau, il décollerait).
- **Tenon renforcé** (`tenon_epaule`) : sous une lettre ronde, la matière monte du tenon jusqu'à la lettre sur toute
  sa largeur, sans fente en V aux coins (vérifié sur la géométrie, pas encore confirmé par une longue série
  d'impressions).
- **Tout à plat, sans support, une couleur par plateau** : lettres poche vers le haut ; prénoms tels qu'ils arrivent
  (la face posée sur le plateau est celle qui entre dans la poche) ; socles posés sur leur fond. Les deux premières
  couches du prénom sont rentrées de 0,2 mm contre le « pied d'éléphant ».
- **Remplissage** : 8 % suffit pour ces objets décoratifs (socles, lettres, prénoms).
- **Plaquette** : ouvrez `2_PLAQUETTES/plaquette.3mf` (les trois pièces déjà assemblées en un objet) et donnez un
  filament à chaque pièce (AMS) ; avec les STL séparés, chargez les trois ensemble en répondant **Oui** à « charger
  comme un seul objet ». Sans AMS : *Mon imprimante > Une seule couleur* grave le texte dans le socle (ou changez de
  bobine à une hauteur de couche : le mode d'emploi donne les hauteurs).
- Une goutte de colle cyanoacrylate est conseillée pour les prénoms signalés « peu de surface d'accroche » (I, J, L…).

## Limites connues

- Un prénom avec un espace (« Ana Sofia ») est écrit d'un seul tenant : le second mot vient se coller au premier.
  L'interface le signale et propose « Ana-Sofia » ou « Ana » en un clic.
- Les polices dont les lettres ne se touchent pas donnent de mauvais résultats (le raccord doit trop déplacer les
  lettres). Pour essayer une police : déposer le `.ttf` dans `fonts/`, la nommer dans `config.toml`, puis
  `python apercus.py polices`.
- Les quantités de matière du rapport sont des ordres de grandeur ; le chiffre fiable est celui du trancheur.
- Une police par liste : on ne peut pas (encore) donner une autre police à un seul prénom ; un prénom dont un caractère
  manque dans la police est signalé « à corriger ».
- Le socle reste un pupitre : sa taille, sa pente et ses arrondis se règlent, pas sa forme (un socle rond ou en
  cœur demanderait un nouveau profil dans `solide_socle`, piste ouverte pour qui veut contribuer).
- L'aperçu de l'interface montre la vraie géométrie, mais les couleurs ne sont qu'indicatives (c'est la bobine qui
  décide).

Le fonctionnement interne, les choix et les pièges rencontrés sont décrits dans [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Licence

- **Code et documentation** : [Creative Commons BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.fr)
  (texte complet dans [LICENSE](LICENSE)). Vous pouvez utiliser, modifier et partager Lettrine, et imprimer des
  marque-places pour vous ou vos proches, à condition de **citer l'auteur**, de **ne pas en faire un usage
  commercial** (pas de revente du code ni d'un service payant fondé dessus) et de **partager vos modifications sous
  la même licence**.
- **Polices** (`fonts/`) : chacune reste sous sa propre licence, la [SIL Open Font License 1.1](https://openfontlicense.org)
  (textes dans `fonts/licences/`).

---

## English

Lettrine turns a list of first names into ready-to-print **3D place cards** for a wedding, a christening, a birthday:
for each guest, a large standing initial with the handwritten first name inlaid in it, plugged into a sloped base that
carries your own text (the couple's names, a date…). Everything is generated as STL files, prints flat with no
supports, and snaps together without glue. Code comments and the detailed documentation above are in French; the
**interface is available in English**.

### Quick start: the interface

Double-click **`Lancer Lettrine.bat`** (Windows). A window opens (switch it to English with the FR / EN selector,
top right; the choice is remembered).

0. **My printer** (first question, top right): *Several colours (AMS)* — outlined name, 3-colour raised plaque —
   or *Single colour* — plain name, text engraved in the base. Remembered, can be changed at any time.
1. **List** (left): drop your guest list (Excel `.xlsx`; CSV in UTF-8, ANSI or UTF-16 with a `name` / `first name` /
   `prénom` column and optional `category` = man / woman and `quantity` columns — headers are matched regardless of
   case, accents and plurals; TXT with one name per line; or JSON such as `["Joséphine", "Gaspard"]`), or type names
   one by one, or try the example list. Each name gets a badge: ✓ fine, a number = notes, ! = to fix. The list is kept
   when the window is closed and reopened.
2. **Preview** (centre): click a name to see it in 3D (left click rotates, wheel zooms). *Assembled*, *Flat parts*
   (on a 256 mm plate), **Whole list** (every card from the front, same scale) and *Plates* (plans of this session's
   last generation) views. Below: the name (editable), its category (optional: without it, one colour for all),
   quantity, measurements and plain-language notes, with a **one-click fix** when there is a simple one (“Write
   Paul-Martin”, “One initial: M”, “Raise the name”, “Split over two lines”…).
3. **Settings** (right), the preview updates on every change: base text on one or two lines (♥ button for a heart),
   raised plaque or engraved text, **plaque shape** (8 shapes including oval and rounded), fonts and sizes; initial
   font, height, thickness, pocket depth; name font, case, size, thickness, height, **outline** (2 colours) or plain;
   base width, depth, front / back heights (the slope), rounding, fillet, chamfer; clearances of the pocket, mortise
   and plaque, reinforced tenon; colours per part and per category; and every other `config.toml` setting under
   *Advanced settings*. Fonts are shown in their own style; **“Add a font…”** (or drop a `.ttf` / `.otf` on the window)
   copies it into `fonts/`. If a font lacks a character of a name (an accent…), Lettrine says so before building.
4. **Save settings** writes `config.toml` (comments kept, only the values change); *Save as… / Open settings…* keep
   one file per event; *Back to original settings* resets everything.
5. **Generate all**: the suggested folder is new and dated (`Documents\Lettrine\…`; a folder that already holds STL
   files is flagged). Lettrine builds every part (progress bar, Stop button) then **opens the `A_LIRE_EN_PREMIER.html`
   guide** of the folder (in English when the interface is in English): how many parts of each kind, which colour,
   how to print them (Bambu Studio or another slicer, with or without an AMS) and how to assemble them, with pictures.
   Parts are sorted in folders (`0_TEST_print_this_first`, `1_BASES`, `2_PLAQUES` with a ready-made 3-part
   `plaquette.3mf`, `3_INITIALS_<colour>`, `4_NAMES`). If Bambu Studio is installed, a checkbox also prepares packed
   and sliced `.3mf` plates; otherwise open the files in your slicer.

Everything stays on your computer: the interface is a page served by a small local server (`127.0.0.1` only), with no
internet access, and it stops by itself after the window is closed. Nothing is ever sent to the printer.

### Beginner installation (Windows)

1. Download `Lettrine-….zip` from [Releases](https://github.com/urattems/lettrine/releases/latest), then **right-click the `.zip` > “Extract All…”** (running the
   `.bat` from inside the ZIP does not work, and the `.bat` says so).
2. Double-click `Lancer Lettrine.bat` in the extracted folder. If Windows shows “Windows protected your PC”
   (SmartScreen), click **“More info”** then **“Run anyway”**. The first time it looks for **Python 3.11 or newer**
   (3.13 to 3.15 work); if missing, it offers to
   install it with Windows' official command and **waits for your answer** (type `o` = yes, then Enter):
   ```
   winget install -e --id Python.Python.3.13
   ```
   or install it yourself from [python.org/downloads/windows](https://www.python.org/downloads/windows/) (latest
   Python 3.13, “Windows installer (64-bit)”, tick “Add python.exe to PATH”). It then creates a `.venv` folder and
   downloads the libraries (a few minutes, once, internet needed); if that fails, the exact error stays on screen
   with the usual causes.
3. Next times the window opens directly. Keep the small console open while you use Lettrine; it closes by itself.

macOS / Linux (untested): `python3.13 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, then
`.venv/bin/python lettrine_app.py` (opens your default browser).

### Printing tips (validated on a Bambu Lab A1, 0.4 nozzle, PLA, 0.20 Standard)

- **Calibrate first**: print the four `calibration_*.stl`, find the smallest clearance that fits without forcing,
  and set it in *Fit (clearances)*. Defaults: 0.12 mm for the name pocket, the mortise and the plaque.
- Everything prints flat, no supports, one colour per plate; 8 % infill is enough.
- Plaque: open `2_PLAQUES/plaquette.3mf` (three parts already assembled) and give each part its filament (AMS); with
  the separate STL files, load them together answering **Yes** to “load as a single object”. Same for a name and its
  outline (one `.3mf` per guest in `4_NAMES`). Without an AMS, choose *My printer > Single colour*.

### Licence

Code and documentation: [Creative Commons BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) — use,
modify and share, print place cards for yourself and your loved ones; credit the author, **no commercial use**, share
your changes under the same licence. Bundled fonts: SIL Open Font License 1.1 (`fonts/licences/`). three.js (in
`interface/vendor/three/`): MIT licence.
