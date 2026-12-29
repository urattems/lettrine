#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tableau de bord de la production : une page qui montre chaque plateau d'IMPRESSION_FINALE
(plan, durée, poids, bobines), l'ouvre dans Bambu Studio d'un clic, et garde l'état (à imprimer, en cours,
imprimé, à refaire) et des notes par plateau.

  pythonw tableau_de_bord.py            -> ouvre la fenêtre (c'est ce que lance l'icône du bureau)
  python tableau_de_bord.py --raccourci -> crée / refait l'icône « Lettrine » sur le bureau

Tout est relu dans les fichiers à chaque affichage : durée, grammes et bobines viennent du .3mf tranché (donc à jour
si on re-tranche et enregistre dans Bambu Studio). L'état et les notes vivent dans SUIVI_PLATEAUX.csv (lisible dans
Excel ; production.py garde ces colonnes quand on le relance). Le petit serveur n'écoute que sur cet ordinateur
(127.0.0.1) et s'arrête tout seul deux minutes après la fermeture de la fenêtre. Rien n'est envoyé à l'imprimante.
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import threading
import time
import zipfile
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import marque_places as mp

PORT = 8765
ETATS = ("à imprimer", "en cours", "imprimé", "à refaire")
COLONNES_MAIN = ["etat", "imprime_le", "remarques"]
_VERROU = threading.Lock()
_DERNIER_SIGNE = [time.time()]


def racine(cfg: mp.Config) -> Path:
    return mp.DOSSIER / cfg.production_dossier


# -----------------------------------------------------------------------------
# Lire les plateaux
# -----------------------------------------------------------------------------
def lire_3mf(chemin: Path) -> dict:
    """Durée, poids, bobines et pièces d'un plateau, tels que Bambu Studio les a écrits au tranchage."""
    info = dict(minutes=None, grammes=None, bobines=[], pieces=[], tranche=False)
    try:
        with zipfile.ZipFile(chemin) as z:
            noms = z.namelist()
            if "Metadata/slice_info.config" in noms:
                xml = z.read("Metadata/slice_info.config").decode("utf-8")
                m = re.search(r'key="prediction" value="(\d+)"', xml)
                if m:
                    info["tranche"] = True
                    info["minutes"] = round(int(m.group(1)) / 60)
                m = re.search(r'key="weight" value="([\d.]+)"', xml)
                if m:
                    info["grammes"] = round(float(m.group(1)), 1)
                for f in re.finditer(r'<filament ([^>]*)/>', xml):
                    a = dict(re.findall(r'(\w+)="([^"]*)"', f.group(1)))
                    info["bobines"].append(dict(couleur=a.get("color", "#CCCCCC").upper(),
                                                grammes=round(float(a.get("used_g", 0)), 1)))
                info["pieces"] = sorted({n for n in re.findall(r'<object [^>]*name="([^"]*)"', xml)},
                                        key=mp.sans_accents)
            if not info["pieces"] and "Metadata/model_settings.config" in noms:
                xml = z.read("Metadata/model_settings.config").decode("utf-8")
                info["pieces"] = sorted(set(re.findall(r'<object id="\d+">\s*<metadata key="name" value="([^"]*)"',
                                                       xml)), key=mp.sans_accents)
    except (OSError, zipfile.BadZipFile, ValueError):
        info["erreur"] = "fichier illisible"
    info["pieces"] = [re.sub(r"\.stl$", "", p) for p in info["pieces"]]
    return info


def noms_couleurs(cfg: mp.Config) -> dict[str, str]:
    """#RRGGBB -> nom (« blanc », « rose pâle »...), d'après config.toml."""
    res = {}
    for val in cfg.couleurs.values():
        nom, hexa = val.rsplit(" ", 1)
        res.setdefault(hexa.upper(), nom.strip())
    return res


def lire_suivi(chemin: Path) -> tuple[list[str], dict[str, dict]]:
    if not chemin.exists():
        return ["plateau"] + COLONNES_MAIN, {}
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f, delimiter=";")
        lignes = list(r)
        return list(r.fieldnames or []), {l["plateau"]: l for l in lignes}


def plateaux(cfg: mp.Config) -> dict:
    """Tout ce que la page affiche : les dossiers dans l'ordre, et pour chaque plateau ses chiffres et son état."""
    base = racine(cfg)
    _, suivi = lire_suivi(base / "SUIVI_PLATEAUX.csv")
    couleurs = noms_couleurs(cfg)
    dossiers = []
    for d in sorted(p for p in base.iterdir() if p.is_dir() and re.match(r"\d+_", p.name)):
        liste = []
        for f in sorted(d.glob("*.3mf")):
            info = lire_3mf(f)
            for b in info["bobines"]:
                b["nom"] = couleurs.get(b["couleur"], b["couleur"])
            etat = suivi.get(f.stem, {})
            liste.append(dict(info, plateau=f.stem, dossier=d.name,
                              plan=f"{d.name}/{f.stem}_plan.png" if (d / f"{f.stem}_plan.png").exists() else "",
                              vue=f"{d.name}/{f.stem}_vue_bambu.png" if (d / f"{f.stem}_vue_bambu.png").exists() else "",
                              etat=etat.get("etat") or "à imprimer", imprime_le=etat.get("imprime_le", ""),
                              remarques=etat.get("remarques", "")))
        if liste:
            num, _, reste = d.name.partition("_")
            titre = " ".join(w for w in reste.split("_") if w.isupper()).replace("PRENOMS", "PRÉNOMS")
            dossiers.append(dict(nom=d.name, titre=titre, test=num == "0", plateaux=liste))
    return dict(dossiers=dossiers, mise_a_jour=time.strftime("%d/%m/%Y %H:%M"))


def enregistrer(cfg: mp.Config, plateau: str, champs: dict) -> None:
    """Écrit l'état et les notes d'un plateau dans SUIVI_PLATEAUX.csv, sans toucher aux autres colonnes."""
    chemin = racine(cfg) / "SUIVI_PLATEAUX.csv"
    with _VERROU:
        colonnes, suivi = lire_suivi(chemin)
        for c in ["plateau"] + COLONNES_MAIN:
            if c not in colonnes:
                colonnes.append(c)
        ligne = suivi.setdefault(plateau, {"plateau": plateau})
        if "etat" in champs:
            if champs["etat"] not in ETATS:
                raise ValueError("état inconnu")
            ligne["etat"] = champs["etat"]
            if champs["etat"] == "imprimé" and not ligne.get("imprime_le"):
                ligne["imprime_le"] = date.today().strftime("%d/%m/%Y")
            if champs["etat"] in ("à imprimer", "à refaire"):
                ligne["imprime_le"] = ""
        if "remarques" in champs:
            ligne["remarques"] = str(champs["remarques"]).replace("\r", "")
        temporaire = chemin.with_suffix(".tmp")
        with open(temporaire, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=colonnes, delimiter=";", extrasaction="ignore")
            w.writeheader()
            w.writerows(suivi.values())
        temporaire.replace(chemin)          # échoue si Excel garde le fichier ouvert : la page le dit


def ouvrir_bambu(cfg: mp.Config, dossier: str, plateau: str) -> None:
    import bambu
    chemin = (racine(cfg) / dossier / f"{plateau}.3mf").resolve()
    if racine(cfg).resolve() not in chemin.parents or not chemin.exists():
        raise FileNotFoundError(plateau)
    subprocess.Popen([str(bambu.trouver_exe(cfg)), str(chemin)])


# -----------------------------------------------------------------------------
# Le petit serveur
# -----------------------------------------------------------------------------
def serveur(cfg: mp.Config) -> ThreadingHTTPServer:
    page = mp.DOSSIER / "tableau_de_bord.html"
    base = racine(cfg).resolve()

    class Requetes(BaseHTTPRequestHandler):
        def log_message(self, *a):            # pas de console (pythonw)
            pass

        def _envoyer(self, code: int, corps: bytes, type_: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corps)

        def _json(self, code: int, donnees) -> None:
            self._envoyer(code, json.dumps(donnees, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            _DERNIER_SIGNE[0] = time.time()
            chemin = unquote(urlparse(self.path).path)
            if chemin in ("/", "/index.html"):
                return self._envoyer(200, page.read_bytes(), "text/html; charset=utf-8")
            if chemin == "/api/plateaux":
                return self._json(200, plateaux(cfg))
            if chemin == "/api/signe":
                return self._json(200, {"ok": True})
            if chemin.startswith("/fichiers/"):
                f = (base / chemin[len("/fichiers/"):]).resolve()
                if base in f.parents and f.suffix.lower() == ".png" and f.exists():
                    return self._envoyer(200, f.read_bytes(), "image/png")
            self._envoyer(404, b"introuvable", "text/plain")

        def do_POST(self):
            _DERNIER_SIGNE[0] = time.time()
            if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORT}"):
                return self._json(403, {"erreur": "refusé"})
            try:
                donnees = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                chemin = urlparse(self.path).path
                if chemin == "/api/ouvrir":
                    ouvrir_bambu(cfg, donnees["dossier"], donnees["plateau"])
                elif chemin == "/api/etat":
                    enregistrer(cfg, donnees["plateau"], {k: donnees[k] for k in ("etat", "remarques") if k in donnees})
                else:
                    return self._json(404, {"erreur": "introuvable"})
                self._json(200, {"ok": True})
            except PermissionError:
                self._json(409, {"erreur": "SUIVI_PLATEAUX.csv est ouvert dans Excel : ferme-le puis réessaie."})
            except Exception as e:                                   # noqa: BLE001
                self._json(500, {"erreur": str(e)})

    return ThreadingHTTPServer(("127.0.0.1", PORT), Requetes)


def ouvrir_fenetre() -> None:
    """Une fenêtre Edge sans barre d'adresse (mode application)."""
    url = f"http://127.0.0.1:{PORT}/"
    for edge in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                 Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")):
        if edge.exists():
            subprocess.Popen([str(edge), f"--app={url}", "--window-size=1500,1000"])
            return
    import webbrowser
    webbrowser.open(url)


def deja_lance() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/signe", timeout=1):
            return True
    except OSError:
        return False


def creer_icone(chemin: Path) -> Path:
    """L'icône de Lettrine : un grand « L » calligraphique noir sur une plaquette blanche à cadre doré."""
    from PIL import Image, ImageDraw, ImageFont
    t = 256
    img = Image.new("RGBA", (t, t), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, t - 8, t - 8), radius=44, fill="#FFFFFF", outline="#C9A227", width=14)
    d.rounded_rectangle((34, 34, t - 34, t - 34), radius=26, outline="#C9A227", width=4)
    try:
        police = ImageFont.truetype(str(mp.DOSSIER / "fonts" / "Parisienne-Regular.ttf"), 190)
    except OSError:
        police = ImageFont.load_default()
    d.text((t / 2, t / 2 + 10), "L", font=police, fill="#111111", anchor="mm")
    img.save(chemin, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return chemin


def creer_raccourci() -> Path:
    """Icône « Lettrine » sur le bureau : lance ce script avec pythonw (sans fenêtre noire)."""
    icone = creer_icone(mp.DOSSIER / "tableau_de_bord.ico")
    pythonw = mp.DOSSIER / ".venv" / "Scripts" / "pythonw.exe"
    script = (f'$b=[Environment]::GetFolderPath("Desktop"); $s=(New-Object -ComObject WScript.Shell)'
              f'.CreateShortcut("$b\\Lettrine.lnk"); $s.TargetPath="{pythonw}"; '
              f'$s.Arguments=\'"{mp.DOSSIER / "tableau_de_bord.py"}"\'; $s.WorkingDirectory="{mp.DOSSIER}"; '
              f'$s.IconLocation="{icone},0"; $s.Description="Tableau de bord de Lettrine"; $s.Save(); '
              f'Write-Output "$b\\Lettrine.lnk"')
    r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return Path(r.stdout.strip())


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--raccourci" in argv:
        mp.console_utf8()
        print(creer_raccourci())
        return 0
    if deja_lance():
        ouvrir_fenetre()
        return 0
    cfg = mp.charger_config(mp.DOSSIER / "config.toml")
    srv = serveur(cfg)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ouvrir_fenetre()
    while time.time() - _DERNIER_SIGNE[0] < 120:     # la page fait signe toutes les 20 s
        time.sleep(5)
    srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
