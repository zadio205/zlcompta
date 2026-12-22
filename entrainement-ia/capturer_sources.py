"""
Capture un corpus RÉEL de veille et de pages officielles pour fabriquer les exemples d'entraînement.

- collecte toutes les sources de veille ZLCompta dans une base temporaire ;
- exécute un jeu de recherches web officielles et lit la première page de chaque résultat ;
- écrit `donnees/corpus_veille.json` et `donnees/cache_web.json`.

À relancer avant chaque réentraînement pour que le modèle apprenne sur des actualités récentes :
    cd backend && .venv/bin/python ../entrainement-ia/capturer_sources.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ICI = Path(__file__).resolve().parent
BACKEND = ICI.parent / "backend"
SORTIE = ICI / "donnees"

os.environ.setdefault("ZLCOMPTA_DATA_DIR", tempfile.mkdtemp(prefix="zl_capture_"))
os.environ["ZLCOMPTA_VEILLE_AUTO"] = "0"
sys.path.insert(0, str(BACKEND))

from app.database import Base, SessionLocal, engine  # noqa: E402
import app.services.veille  # noqa: E402,F401
from app.services.veille.fetcher import refresh_veille  # noqa: E402
from app.services.veille.models import VeilleArticle  # noqa: E402
from app.services.veille.web import read_web_page, web_search  # noqa: E402

# Questions types des cabinets, par domaine : servent aux exemples « recherche_web » + « lire_page_web ».
REQUETES_WEB = [
    ("taux de TVA applicables en France", "fiscal"),
    ("taux réduit TVA travaux de rénovation logement", "fiscal"),
    ("TVA non récupérable véhicules de tourisme", "fiscal"),
    ("récupération TVA carburant gazole essence véhicule", "fiscal"),
    ("cadeaux d'affaires TVA déductible plafond", "fiscal"),
    ("taux impôt sur les sociétés taux réduit PME", "fiscal"),
    ("suppression régime simplifié TVA 2027", "fiscal"),
    ("facturation électronique calendrier obligation", "fiscal"),
    ("cotisation foncière des entreprises base minimum", "fiscal"),
    ("amortissement dégressif coefficients", "fiscal"),
    ("crédit d'impôt recherche taux", "fiscal"),
    ("TVA DOM Guadeloupe Martinique Réunion taux", "fiscal"),
    ("plafond annuel de la sécurité sociale 2027", "social"),
    ("montant du SMIC horaire brut", "social"),
    ("barème indemnités kilométriques", "social"),
    ("titres-restaurant exonération plafond", "social"),
    ("rupture conventionnelle indemnité", "social"),
    ("déclaration sociale nominative DSN échéance", "social"),
    ("dépôt des comptes annuels greffe délai", "juridique"),
    ("approbation des comptes assemblée générale délai SARL", "juridique"),
    ("registre des bénéficiaires effectifs obligation", "juridique"),
    ("délais de paiement entre entreprises loi LME", "juridique"),
    ("conservation des documents comptables durée", "juridique"),
    ("règlement ANC 2022-06 plan comptable général", "comptable"),
    ("fichier des écritures comptables FEC obligations", "comptable"),
    ("seuils comptes annuels petites entreprises", "comptable"),
    ("prêt garanti Bpifrance création entreprise", "gestion"),
    ("aide embauche apprenti montant", "gestion"),
    ("seuil de rentabilité calcul entreprise", "analytique"),
    ("micro-entrepreneur seuils chiffre d'affaires", "gestion"),
]


def main() -> None:
    SORTIE.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    rep = refresh_veille(db)
    print(f"Veille : {rep['new_total']} articles", [(s["source"], s["status"], s.get("new")) for s in rep["sources"]])
    articles = []
    for a in db.query(VeilleArticle).order_by(VeilleArticle.published_at.desc()).all():
        articles.append({
            "source_id": a.source_id,
            "source_name": a.source_name,
            "domaines": a.domaines,
            "title": a.title,
            "url": a.url,
            "published_at": a.published_at.isoformat() if a.published_at else None,
            "summary": a.summary,
            "content": a.content,
            "content_fetched": a.content_fetched,
        })
    (SORTIE / "corpus_veille.json").write_text(json.dumps(articles, ensure_ascii=False, indent=1), encoding="utf-8")
    db.close()

    cache = []
    for q, dom in REQUETES_WEB:
        res = web_search(q, domaine=dom, limite=5)
        page = None
        for r in res.get("resultats", [])[:2]:
            page = read_web_page(r["url"])
            if not page.get("error") and len(page.get("texte", "")) > 300:
                break
        cache.append({"query": q, "domaine": dom, "search": res, "page": page})
        print(f"- {q}: {res.get('nb_resultats', 0)} résultat(s), page {'ok' if page and not page.get('error') else 'non lue'}")
        time.sleep(1.5)  # politesse envers le moteur de recherche
    (SORTIE / "cache_web.json").write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Écrit : {SORTIE}/corpus_veille.json ({len(articles)} articles), cache_web.json ({len(cache)} requêtes)")


if __name__ == "__main__":
    main()
