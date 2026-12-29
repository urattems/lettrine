"""
Regarder sparrow ranger les prénoms, en direct. Lance un calcul sur les prénoms de la liste (bande de
la profondeur utile du plateau, écart et durée de config.toml) et l'affiche dans une fenêtre qui se met à jour toute
seule : chaque prénom à sa place, les limites de plateau tous les 251 mm, la longueur, la densité, la phase.
Rien n'est écrit dans IMPRESSION_FINALE : c'est pour voir.

  .\\.venv\\Scripts\\python.exe sparrow_en_direct.py [secondes]
"""
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import marque_places as mp
import production as pr

PORT = 8766
ETAT = {"phase": "préparation des contours…", "largeur": 0, "densite": 0, "essai": 0, "pieces": [], "fini": False,
        "debut": time.time(), "hauteur": 0, "plateau": 0}

PAGE = """<!doctype html><html lang="fr"><meta charset="utf-8"><title>sparrow en direct</title>
<style>
 body{margin:0;background:#1d1f24;color:#eee;font:15px system-ui,Segoe UI,sans-serif}
 header{padding:14px 22px;display:flex;gap:28px;align-items:baseline;flex-wrap:wrap}
 h1{font-size:19px;margin:0;font-weight:600} .v{font-size:22px;font-weight:700;color:#E8C55A}
 .l{color:#9aa;font-size:13px;margin-right:6px} svg{display:block;margin:0 22px;background:#2a2d34;border-radius:6px}
 .note{color:#889;font-size:12.5px;padding:8px 22px}
</style>
<header><h1>Les prénoms se rangent</h1>
<span><span class="l">phase</span><span id="ph" class="v" style="color:#9fd3a6">…</span></span>
<span><span class="l">longueur</span><span id="lg" class="v">–</span></span>
<span><span class="l">soit</span><span id="pl" class="v">–</span></span>
<span><span class="l">remplissage</span><span id="de" class="v">–</span></span>
<span><span class="l">temps</span><span id="tp" class="v">–</span></span></header>
<svg id="s"></svg>
<div class="note">Bande de la profondeur du plateau (251 mm utiles) ; les traits pointillés dorés = une limite de plateau.
sparrow essaie une bande plus courte, résorbe les chevauchements, recommence : on garde la plus courte sans chevauchement.</div>
<script>
const s=document.getElementById('s');
async function maj(){
  let e; try{ e=await (await fetch('/etat')).json(); }catch(_){ return; }
  document.getElementById('ph').textContent=e.phase;
  document.getElementById('tp').textContent=Math.round(e.temps)+' s';
  if(e.largeur){
    document.getElementById('lg').textContent=e.largeur.toFixed(0)+' mm';
    document.getElementById('pl').textContent=(e.largeur/e.plateau).toFixed(2)+' plateaux';
    document.getElementById('de').textContent=(100*e.densite).toFixed(1)+' %';
  }
  const W=Math.max(e.largeur, e.plateau*2.5), H=e.hauteur, larg=window.innerWidth-44;
  s.setAttribute('viewBox',`-2 -2 ${W+4} ${H+4}`); s.setAttribute('width',larg); s.setAttribute('height',larg*(H+4)/(W+4));
  let h=`<rect x="0" y="0" width="${e.largeur}" height="${H}" fill="#33363e"/>`;
  for(let k=1;k*e.plateau<W;k++) h+=`<line x1="${k*e.plateau}" y1="-2" x2="${k*e.plateau}" y2="${H+2}" stroke="#E8C55A" stroke-width="0.8" stroke-dasharray="3 2"/>`;
  for(const p of e.pieces){
    h+=`<polygon points="${p.pts}" fill="#f4f1ea" stroke="#C9A227" stroke-width="0.6"/>`;
    if(p.nom) h+=`<text x="${p.cx}" y="${p.cy}" font-size="4.2" text-anchor="middle" dominant-baseline="middle" fill="#555" transform="scale(1,-1) translate(0,${-2*p.cy})">${p.nom}</text>`;
  }
  s.innerHTML=`<g transform="translate(0,${H}) scale(1,-1)">${h}</g>`;
}
setInterval(maj,500); maj();
</script></html>"""


class Requetes(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/etat":
            corps = json.dumps(dict(ETAT, temps=time.time() - ETAT["debut"])).encode()
            typ = "application/json"
        else:
            corps, typ = PAGE.encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", typ)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corps)


def afficher(sol, formes, contours, noms):
    """Met la solution reçue dans ETAT : polygones placés (rotation puis translation) et nom au centre."""
    pieces = []
    for pl in sol.placed_items:
        f = formes[int(pl.id[1:])]
        v = pr._tourner_contour(contours[f], pl.rotation)
        v = v + pl.translation
        pieces.append(dict(pts=" ".join(f"{x:.1f},{y:.1f}" for x, y in v), nom=noms[f],
                           cx=round(float(v[:, 0].mean()), 1), cy=round(float(v[:, 1].mean()), 1)))
    ETAT.update(pieces=pieces, largeur=sol.width, densite=sol.density)


def calculer(cfg, secondes):
    import spyrrow
    invites = pr.lire_liste(mp.DOSSIER / cfg.production_liste)
    compte: dict = {}
    for p, _ in invites:
        compte[p] = compte.get(p, 0) + 1
    contours = {}
    for i, p in enumerate(compte, 1):
        ETAT["phase"] = f"contours {i}/{len(compte)}"
        contours[p] = pr.contour_prenom(mp.construire(p, cfg))
    formes = list(compte)
    items = [spyrrow.Item(f"f{i}", contours[f], compte[f], None) for i, f in enumerate(formes)]
    inst = spyrrow.StripPackingInstance("prenoms", ETAT["hauteur"], items)
    q = spyrrow.ProgressQueue(detailed=True)
    res = {}

    def resoudre():
        res["sol"] = inst.solve(spyrrow.StripPackingConfig(min_items_separation=cfg.production_espace_prenoms,
                                                           total_computation_time=secondes, seed=20250614), progress=q)

    ETAT["debut"] = time.time()
    t = threading.Thread(target=resoudre, daemon=True)
    t.start()
    phase = "exploration"
    noms = {f: f for f in formes}
    while True:
        for ev in q.drain_events():
            if isinstance(ev, spyrrow.PhaseEvent):
                phase = "compression" if ev.phase == spyrrow.OptimizationPhase.Compression else "exploration"
            elif isinstance(ev, spyrrow.SeparationProgressEvent):
                ETAT["phase"] = f"{phase} · essai à {ev.strip_width:.0f} mm"
        for _, sol in q.drain():
            afficher(sol, formes, contours, noms)
        if not t.is_alive():
            break
        time.sleep(0.2)
    afficher(res["sol"], formes, contours, noms)
    ETAT.update(phase="terminé", fini=True)
    print(f"terminé : {res['sol'].width:.0f} mm = {res['sol'].width / ETAT['plateau']:.2f} plateaux")


def main() -> int:
    mp.console_utf8()
    cfg = mp.charger_config(mp.DOSSIER / "config.toml")
    secondes = int(sys.argv[1]) if len(sys.argv) > 1 else cfg.production_sparrow_secondes
    ETAT["hauteur"] = ETAT["plateau"] = pr.PLATEAU - 2 * cfg.production_marge
    serveur = ThreadingHTTPServer(("127.0.0.1", PORT), Requetes)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    subprocess.Popen([edge, f"--app=http://127.0.0.1:{PORT}/", "--window-size=1600,900"])
    calculer(cfg, secondes)
    time.sleep(600)            # la fenêtre reste consultable 10 min après la fin
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
