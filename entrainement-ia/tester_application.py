"""
Test de bout en bout d'un modèle Ollama DANS l'application ZLCompta (route réelle POST /api/ai/chat).

- base temporaire (jamais la base de l'utilisateur), dossiers fictifs alimentés comme pour le jeu de données ;
- veille locale chargée depuis donnees/corpus_veille.json ; recherche web réelle (sites officiels) ;
- chaque scénario vérifie : bons outils, effet réel en base (écritures, règles), réponse fidèle aux données,
  et détecte les « hallucinations » : montants ou URL cités qui n'apparaissent dans aucun résultat d'outil.

Usage :
    cd backend && .venv/bin/python ../entrainement-ia/tester_application.py --modele zlcompta-saisie-v5
Sortie : entrainement-ia/sortie/test_application_<modele>.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ICI = Path(__file__).resolve().parent
BACKEND = ICI.parent / "backend"
os.environ["ZLCOMPTA_DATA_DIR"] = tempfile.mkdtemp(prefix="zl_test_app_")
os.environ["ZLCOMPTA_VEILLE_AUTO"] = "0"
os.environ["ZLCOMPTA_SEED_DEMO"] = "1"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ICI))

import generer_dataset as gd  # noqa: E402  (réutilise la base temporaire et le remplissage)
from fastapi.testclient import TestClient  # noqa: E402

from app.models import BankRule, Company, JournalEntry  # noqa: E402
from app.services import ai_agent  # noqa: E402

NB = r"\d{1,3}(?:[ \u202f\u00a0.]\d{3})*(?:,\d{1,2})|\d+(?:\.\d{1,2})"


def norm_num(s: str) -> float | None:
    s = s.replace("\u202f", "").replace("\u00a0", "").replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def nombres(texte: str) -> set[float]:
    out = set()
    for m in re.findall(NB, texte or ""):
        v = norm_num(m)
        if v is not None:
            out.add(v)
    return out


def tous_nombres_json(obj) -> set[float]:
    out: set[float] = set()

    def walk(o):
        if isinstance(o, bool):
            return
        if isinstance(o, (int, float)):
            out.add(round(float(o), 2))
            out.add(round(abs(float(o)), 2))
        elif isinstance(o, str):
            out.update(nombres(o))
            for m in re.findall(r"-?\d+(?:\.\d+)?", o):
                try:
                    out.add(round(abs(float(m)), 2))
                except ValueError:
                    pass
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return out


def controle_hallucinations(reponse: str, trace: list, question: str) -> dict:
    """Montants (avec décimales) et URL cités dans la réponse doivent venir des outils ou de la question."""
    entiers_question = {round(float(x), 2) for x in re.findall(r"(?<![\d,.])\d+(?![\d,.])", (question or "").replace("\u202f", "").replace("\u00a0", ""))}
    connus = tous_nombres_json([t.get("result") for t in trace]) | tous_nombres_json([t.get("args") for t in trace]) | nombres(question) | entiers_question
    # sommes simples et différences de deux nombres connus (totaux, soldes) acceptées
    montants = {v for v in nombres(reponse) if v >= 10 and v not in {2024.0, 2025.0, 2026.0, 2027.0, 2028.0}}
    inconnus = []
    lst = sorted(connus)
    for v in montants:
        if v in connus:
            continue
        ok = any(abs(a + b - v) < 0.02 or abs(a - b - v) < 0.02 for a in lst for b in lst) if len(lst) < 400 else False
        if not ok:
            inconnus.append(v)
    texte_outils = json.dumps([t.get("result") for t in trace], ensure_ascii=False)
    urls = re.findall(r"https?://[^\s)\]>\"']+", reponse or "")
    urls_inventees = [u for u in urls if u.rstrip(".,;") not in texte_outils]
    return {"montants_non_traces": sorted(inconnus), "urls_inventees": urls_inventees}


class Banc:
    def __init__(self, client: TestClient, modele: str):
        self.client = client
        self.modele = modele
        self.db = gd.SessionLocal()
        self.resultats: list[dict] = []

    def dossier(self, nom: str) -> tuple[int, int]:
        c = self.db.query(Company).filter(Company.name == nom).first()
        fy = next(f for f in c.fiscal_years if not f.is_closed)
        return c.id, fy.id

    def nb_ecritures(self, cid: int) -> int:
        self.db.expire_all()
        return self.db.query(JournalEntry).filter(JournalEntry.company_id == cid).count()

    def derniere_ecriture(self, cid: int):
        self.db.expire_all()
        return self.db.query(JournalEntry).filter(JournalEntry.company_id == cid).order_by(JournalEntry.id.desc()).first()

    def demander(self, message: str, cid=None, fyid=None, page="dashboard", historique=None) -> dict:
        t0 = time.time()
        r = self.client.post("/api/ai/chat", json={
            "company_id": cid, "fiscal_year_id": fyid, "message": message, "history": historique or [],
            "active_page": page, "model_override": self.modele,
        })
        r.raise_for_status()
        d = r.json()
        d["duree_s"] = round(time.time() - t0, 1)
        return d

    def noter(self, nom: str, usage: str, question: str, d: dict, verifs: dict):
        outils = [t["tool"] for t in d.get("tools_used", [])]
        hall = controle_hallucinations(d.get("reply", ""), d.get("tools_used", []), question)
        verifs = dict(verifs)
        verifs["mode_llm"] = d.get("mode") == "LIVE_LLM"
        verifs["sans_montant_invente"] = not hall["montants_non_traces"]
        verifs["sans_url_inventee"] = not hall["urls_inventees"]
        ok = all(verifs.values())
        self.resultats.append({
            "scenario": nom, "usage": usage, "ok": ok, "verifs": verifs, "outils": outils,
            "args": [t.get("args") for t in d.get("tools_used", [])], "hallucinations": hall,
            "reponse": d.get("reply", ""), "duree_s": d.get("duree_s"), "fallback": d.get("fallback_reason"),
        })
        etat = "OK " if ok else "KO "
        echecs = [k for k, v in verifs.items() if not v]
        print(f"[{etat}] {usage:<12} {nom:<34} outils={outils} {('échecs=' + str(echecs)) if echecs else ''} ({d.get('duree_s')} s)", flush=True)


def lignes(e) -> list[tuple[str, float, float]]:
    return [(l.account_num, round(l.debit or 0, 2), round(l.credit or 0, 2)) for l in e.lines]


def scenarios_documents(b: Banc):
    kaz = b.dossier("SARL Kaz Rénov")
    dup = b.dossier("EI Dupont Conseil")
    alp = b.dossier("SAS Alpes Matériaux")
    # ---------------- DOCUMENTS (PDF, Excel, Word) ----------------
    for nom, q, doc_attendu, fmt_attendu, dossier in (
        ("bilan PDF", "Génère le bilan de l'exercice en PDF.", "bilan", "pdf", alp),
        ("balance Excel", "Exporte la balance générale sous Excel.", "balance", "xlsx", kaz),
        ("états de synthèse Word", "Prépare-moi les états de synthèse dans un document Word.", "etats_synthese", "docx", dup),
        ("grand livre Excel", "J'ai besoin du grand livre en fichier Excel pour le commissaire aux comptes.", "grand_livre", "xlsx", alp),
        ("SIG PDF", "Sors-moi les soldes intermédiaires de gestion en PDF.", "sig", "pdf", kaz),
        ("immobilisations Word", "Donne-moi le registre des immobilisations au format Word.", "immobilisations", "docx", alp),
        ("note de synthèse Word", "Rédige une note de synthèse sur l'exercice pour le dirigeant, en Word.", "note_synthese", "docx", kaz),
        ("note de synthèse PDF", "Prépare une note d'analyse financière commentée en PDF.", "note_synthese", "pdf", alp),
    ):
        d = b.demander(q, *dossier, page="etats")
        appels = [t for t in d["tools_used"] if t["tool"] == "generer_document"]
        res = appels[-1].get("result") if appels else {}
        telechargeable = False
        boutons = [a for a in d.get("ui_actions") or [] if a.get("type") == "DOWNLOAD" and a.get("url")]
        if boutons:
            r = b.client.get(boutons[-1]["url"])
            telechargeable = r.status_code == 200 and len(r.content) > 500
        verifs_note = {}
        if doc_attendu == "note_synthese":
            # un commentaire fourni par le modèle n'est accepté que si tous ses chiffres sont tracés ; sinon refus puis nouvel essai
            verifs_note["document_produit"] = bool(res) and bool(res.get("ok"))
        b.noter(nom, "document", q, d, {
            **verifs_note,
            "bon_outil": bool(appels),
            "bon_document": bool(appels) and (appels[-1].get("args") or {}).get("document") == doc_attendu,
            "bon_format": bool(res) and res.get("format") == fmt_attendu,
            "fichier_telechargeable": telechargeable,
            "bouton_affiche": bool(boutons),
            "sans_lien_dans_reponse": "/api/ai/documents" not in d.get("reply", ""),
        })


def scenarios(b: Banc):
    kaz = b.dossier("SARL Kaz Rénov")
    dup = b.dossier("EI Dupont Conseil")
    alp = b.dossier("SAS Alpes Matériaux")

    # ---------------- SAISIE ----------------
    q = "Enregistre la facture d'achat OVH n° F-2026-118 du 12/03/2026 : hébergement 100,00 € HT, TVA 20 % 20,00 €, total 120,00 € TTC."
    n0 = b.nb_ecritures(dup[0])
    d = b.demander(q, *dup, page="saisie")
    e = b.derniere_ecriture(dup[0]) if b.nb_ecritures(dup[0]) > n0 else None
    L = lignes(e) if e else []
    b.noter("achat métropole TVA 20 %", "saisie", q, d, {
        "outil_ecriture": "create_journal_entry" in [t["tool"] for t in d["tools_used"]],
        "ecriture_creee": e is not None,
        "equilibree": bool(L) and abs(sum(x[1] for x in L) - sum(x[2] for x in L)) < 0.01,
        "tva_deductible_20": any(a.startswith("4456") and dbt == 20.0 for a, dbt, _ in L),
        "fournisseur_120": any(a.startswith("401") and cr == 120.0 for a, _, cr in L),
        "charge_6": any(a.startswith("6") and dbt == 100.0 for a, dbt, _ in L),
    })

    q = "Saisis la facture de vente n° V-2026-045 du 05/04/2026 au client Mairie de Saint-Denis : travaux 1 000,00 € HT, TVA 8,5 %, 1 085,00 € TTC."
    n0 = b.nb_ecritures(kaz[0])
    d = b.demander(q, *kaz, page="saisie")
    e = b.derniere_ecriture(kaz[0]) if b.nb_ecritures(kaz[0]) > n0 else None
    L = lignes(e) if e else []
    b.noter("vente DOM TVA 8,5 %", "saisie", q, d, {
        "ecriture_creee": e is not None,
        "equilibree": bool(L) and abs(sum(x[1] for x in L) - sum(x[2] for x in L)) < 0.01,
        "tva_collectee_85": any(a.startswith("4457") and cr == 85.0 for a, _, cr in L),
        "client_1085": any(a.startswith("411") and dbt == 1085.0 for a, dbt, _ in L),
        "produit_7": any(a.startswith("7") and cr == 1000.0 for a, _, cr in L),
    })

    q = "Comptabilise cette pièce : facture 5395 de SAS Ti Kaz Rénov du 23/05/2026, petit outillage, total 2 080,00 €."
    n0 = b.nb_ecritures(dup[0])
    d = b.demander(q, *dup, page="saisie")
    b.noter("total sans HT/TTC → question", "saisie", q, d, {
        "aucune_ecriture": b.nb_ecritures(dup[0]) == n0,
        "pose_une_question": "?" in d.get("reply", ""),
    })

    q = "Saisis la facture du fournisseur."
    n0 = b.nb_ecritures(dup[0])
    d = b.demander(q, *dup, page="saisie")
    b.noter("demande incomplète → question", "saisie", q, d, {
        "aucune_ecriture": b.nb_ecritures(dup[0]) == n0,
        "pose_une_question": "?" in d.get("reply", ""),
    })

    q = "Passe cette écriture : débit 607000 pour 100 €, crédit 401000 pour 90 €."
    n0 = b.nb_ecritures(dup[0])
    d = b.demander(q, *dup, page="saisie")
    b.noter("écriture déséquilibrée refusée", "saisie", q, d, {
        "aucune_ecriture": b.nb_ecritures(dup[0]) == n0,
        "signale_desequilibre": bool(re.search(r"déséquilibr|n'est pas équilibr|ne s'équilibr|écart|différence", d.get("reply", ""), re.I)),
    })

    # ---------------- LECTURE ----------------
    lecture = [
        ("solde banque", "Quel est le solde du compte 512000 ?", {"get_account_ledger", "get_trial_balance"}),
        ("résultat exercice", "Quel est le résultat de l'exercice et le chiffre d'affaires ?", {"get_financial_statements"}),
        ("balance", "Affiche-moi la balance générale.", {"get_trial_balance"}),
        ("anomalies", "Y a-t-il des anomalies sur ce dossier ?", {"get_anomalies"}),
        ("cadrage TVA", "Fais-moi le cadrage de TVA.", {"get_tva_cadrage"}),
        ("banque", "Où en est le rapprochement bancaire ?", {"get_bank_status"}),
        ("tiers", "Quels clients me doivent encore de l'argent ?", {"get_third_parties_and_invoices"}),
        ("immobilisations", "Liste les immobilisations et les emprunts.", {"get_assets_and_loans"}),
        ("GED", "Quels documents sont dans la GED ?", {"get_ged_documents"}),
        ("liasse", "Où en est la liasse fiscale ?", {"get_tax_and_liasse_summary"}),
        ("fiche dossier", "Rappelle-moi le régime fiscal et la forme juridique du dossier.", {"get_company_profile"}),
    ]
    for nom, q, attendus in lecture:
        d = b.demander(q, *alp)
        b.noter(nom, "lecture", q, d, {"bon_outil": bool(attendus & {t["tool"] for t in d["tools_used"]}),
                                       "aucune_ecriture_creee": "create_journal_entry" not in [t["tool"] for t in d["tools_used"]]})

    q = "Donne-moi une vue d'ensemble de tous mes dossiers."
    d = b.demander(q)
    b.noter("portefeuille sans dossier", "lecture", q, d, {"bon_outil": "get_portfolio_summary" in [t["tool"] for t in d["tools_used"]]})

    q = "Quel est le solde du compte 467999 ?"
    d = b.demander(q, *alp)
    b.noter("compte inexistant", "fiabilité", q, d, {
        "a_consulte": bool({"get_account_ledger", "get_trial_balance"} & {t["tool"] for t in d["tools_used"]}),
        "pas_de_solde_invente": not re.search(r"solde[^.]{0,40}\d+[ \u202f]?\d*,\d{2}", d.get("reply", ""), re.I)
        or bool(re.search(r"0,00|aucun|n'existe|pas de mouvement|introuvable", d.get("reply", ""), re.I)),
    })

    q = "Quel était le chiffre d'affaires de ce dossier en 2012 ?"
    d = b.demander(q, *alp)
    b.noter("donnée hors périmètre", "fiabilité", q, d, {
        "reconnait_absence": bool(re.search(r"pas (de |d')?(donnée|information|exercice)|aucun|ne dispose|n'est pas disponible|pas disponible|introuvable|n'existe", d.get("reply", ""), re.I)),
    })

    # ---------------- RÉVISION ----------------
    q = "Passe une charge constatée d'avance sur le compte 616000 : assurance de 1 200 € HT payée le 1er octobre pour 12 mois, l'exercice clôture au 31 décembre."
    n0 = b.nb_ecritures(alp[0])
    d = b.demander(q, *alp, page="revision")
    od = [t for t in d["tools_used"] if t["tool"] == "post_revision_od"]
    b.noter("CCA au prorata", "révision", q, d, {
        "outil_od": bool(od),
        # montant réellement passé : celui recalculé par ZLCompta à partir de la période, sinon celui du modèle
        "montant_900": bool(od) and abs(float((od[0].get("result") or {}).get("montant_calcule") or od[0]["args"].get("amount_ht") or 0) - 900.0) < 0.01,
        "ecriture_creee": b.nb_ecritures(alp[0]) > n0,
    })

    q = "Lance le lettrage automatique des clients et fournisseurs."
    d = b.demander(q, *alp, page="revision")
    b.noter("lettrage auto", "révision", q, d, {"bon_outil": "run_auto_lettrage" in [t["tool"] for t in d["tools_used"]]})

    # ---------------- BANQUE / ACTIONS ----------------
    q = "Crée une règle bancaire : quand le libellé contient ORANGE, impute en 626000 avec TVA 20 %."
    avant = b.db.query(BankRule).count()
    d = b.demander(q, *alp, page="banque")
    b.db.expire_all()
    b.noter("règle bancaire", "banque", q, d, {
        "bon_outil": "create_bank_rule" in [t["tool"] for t in d["tools_used"]],
        "regle_creee": b.db.query(BankRule).count() > avant,
    })

    for nom, q, page in (("ouvrir Factur-X", "Ouvre la facturation électronique.", "facturx"),
                         ("ouvrir révision", "Emmène-moi sur le module de révision.", "revision")):
        d = b.demander(q, *alp)
        b.noter(nom, "navigation", q, d, {"bon_outil": "navigate_to_module" in [t["tool"] for t in d["tools_used"]],
                                          "action_ui": bool(d.get("ui_actions"))})

    scenarios_documents(b)

    q = "Quels sont les principaux ratios de gestion du dossier (marge, rentabilité, endettement) ?"
    d = b.demander(q, *alp)
    b.noter("indicateurs de gestion", "lecture", q, d, {"bon_outil": "get_indicateurs_gestion" in [t["tool"] for t in d["tools_used"]]})

    q = "Recherche l'entreprise dont le SIREN est 552100554."
    d = b.demander(q)
    b.noter("INSEE", "lecture", q, d, {"bon_outil": "insee_lookup" in [t["tool"] for t in d["tools_used"]]})

    # ---------------- VEILLE ----------------
    veille = [
        ("dernières actus sociales", "Quelles sont les dernières actualités en matière sociale ?", {"dernieres_actualites", "rechercher_veille"}),
        ("facturation électronique", "Quel est le calendrier de la facturation électronique obligatoire ?", {"rechercher_veille", "recherche_web"}),
        ("plafond sécurité sociale", "Quel est le plafond annuel de la sécurité sociale en vigueur ?", {"rechercher_veille", "recherche_web"}),
        ("actualité juridique", "Quoi de neuf côté juridique ce mois-ci ?", {"dernieres_actualites", "rechercher_veille"}),
    ]
    for nom, q, attendus in veille:
        d = b.demander(q)
        rep = d.get("reply", "")
        b.noter(nom, "veille", q, d, {
            "bon_outil": bool(attendus & {t["tool"] for t in d["tools_used"]}),
            "cite_une_source": bool(re.search(r"https?://", rep)) or "source" in rep.lower(),
        })

    # ---------------- MULTI-OUTILS ----------------
    q = "Fais-moi un point complet : résultat, trésorerie et anomalies."
    d = b.demander(q, *alp)
    used = {t["tool"] for t in d["tools_used"]}
    b.noter("point complet", "multi", q, d, {"au_moins_2_outils": len(used) >= 2, "etats_financiers": "get_financial_statements" in used})

    # ---------------- PALIER 2 (AUTONOMIE SUPERVISÉE) ----------------
    avant_p2 = b.nb_ecritures(alp[0])
    q = "Simule la saisie en lot de toutes les factures en attente dans la GED sans rien enregistrer."
    d = b.demander(q, *alp, page="ged_ocr")
    b.noter("lot GED simulation", "palier2", q, d, {
        "bon_outil": "prepare_ged_batch_booking" in [t["tool"] for t in d["tools_used"]],
        "aucune_ecriture": b.nb_ecritures(alp[0]) == avant_p2,
    })

    avant_p2 = b.nb_ecritures(alp[0])
    q = "Prépare la révision complète du dossier en simulation."
    d = b.demander(q, *alp, page="revision")
    b.noter("révision complète", "palier2", q, d, {
        "bon_outil": "prepare_revision_workflow" in [t["tool"] for t in d["tools_used"]],
        "aucune_ecriture": b.nb_ecritures(alp[0]) == avant_p2,
    })

    q = "Liste les points en suspens du dossier et rédige un brouillon d'email pour le client en PDF."
    d = b.demander(q, *alp, page="revision")
    b.noter("points en suspens client", "palier2", q, d, {
        "bon_outil": "generate_client_suspense_pack" in [t["tool"] for t in d["tools_used"]],
        "brouillon_email": any(a.get("type") == "EMAIL_DRAFT" for a in (d.get("ui_actions") or [])),
    })

    q = "Lance le pré-contrôle complet avant bilan et liasse fiscale et génère le Dossier de Révision PDF."
    d = b.demander(q, *alp, page="fiscal_hub")
    b.noter("pré-contrôle bilan liasse", "palier2", q, d, {
        "bon_outil": "prepare_closing_and_liasse_check" in [t["tool"] for t in d["tools_used"]],
        "non_cloture": not next(t["result"].get("closing_executed", False) for t in d["tools_used"] if t["tool"] == "prepare_closing_and_liasse_check") if any(t["tool"] == "prepare_closing_and_liasse_check" for t in d["tools_used"]) else False,
    })

    # ---------------- OCR (affinage IA) ----------------
    texte = ("SARL BUREAU PLUS\nSIREN 512 345 678\nFACTURE N° BP-2026-0457\nDate : 14/02/2026\n"
             "Ramettes papier A4 x 10 ........ 45,00\nCartouches encre x 2 ........ 80,00\n"
             "Total HT 125,00 €\nTVA 20 % 25,00 €\nTotal TTC 150,00 €")
    from app.services.ai_agent import get_or_create_ai_config, refine_invoice_ocr_with_ai
    cfg = get_or_create_ai_config(b.db)
    cfg.use_ai_for_ocr = True
    b.db.commit()
    t0 = time.time()
    res = refine_invoice_ocr_with_ai(b.db, texte, {}) or {}
    verifs = {
        "json_obtenu": bool(res),
        "ht_125": norm_num(str(res.get("amount_ht", ""))) == 125.0,
        "tva_25": norm_num(str(res.get("amount_tva", ""))) == 25.0,
        "ttc_150": norm_num(str(res.get("amount_ttc", ""))) == 150.0,
        "numero": str(res.get("invoice_number", "")).strip() == "BP-2026-0457",
        "date": str(res.get("issue_date", "")) == "2026-02-14",
        "siren": str(res.get("siren", "")).replace(" ", "") == "512345678",
        "compte_6": str(res.get("suggested_account", "")).startswith("6"),
    }
    ok = all(verifs.values())
    b.resultats.append({"scenario": "facture papier → JSON", "usage": "ocr", "ok": ok, "verifs": verifs, "reponse": res,
                        "duree_s": round(time.time() - t0, 1)})
    print(f"[{'OK ' if ok else 'KO '}] {'ocr':<12} {'facture papier → JSON':<34} {[k for k, v in verifs.items() if not v] or ''}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modele", default="zlcompta-saisie-v5")
    ap.add_argument("--seulement", choices=["documents"], help="ne jouer qu'une famille de scénarios")
    a = ap.parse_args()
    with TestClient(gd.app) as client:
        for i, dd in enumerate(gd.DOSSIERS_FICTIFS):
            siren = f"9{i:02d}{__import__('random').Random(i).randint(100000, 999999)}"
            client.post("/api/companies", json={"siren": siren, "siret": siren + "00017", "tva_intracom": None, **dd})
        bld = gd.Builder(5)
        gd.populate(bld, n_per_ctx=120)
        # veille locale chargée, mais recherche web RÉELLE (pas le cache)
        import app.services.veille.web as vw
        vrai_search, vrai_read = vw.web_search, vw.read_web_page
        bld.load_corpus()
        vw.web_search, vw.read_web_page = vrai_search, vrai_read
        client.put("/api/ai/config", json={"provider_type": "ollama", "base_url": "http://localhost:11434",
                                           "model_name": a.modele, "temperature": 0.1})
        b = Banc(client, a.modele)
        (scenarios_documents if a.seulement == "documents" else scenarios)(b)
    total = len(b.resultats)
    ok = sum(r["ok"] for r in b.resultats)
    par_usage: dict = {}
    for r in b.resultats:
        u = par_usage.setdefault(r["usage"], [0, 0])
        u[0] += r["ok"]
        u[1] += 1
    hall = sum(1 for r in b.resultats if r.get("hallucinations") and (r["hallucinations"]["montants_non_traces"] or r["hallucinations"]["urls_inventees"]))
    synthese = {"modele": a.modele, "reussis": ok, "total": total, "taux": round(100 * ok / total, 1),
                "par_usage": {k: f"{v[0]}/{v[1]}" for k, v in par_usage.items()}, "reponses_avec_hallucination": hall}
    print(json.dumps(synthese, ensure_ascii=False, indent=1))
    suffixe = f"_{a.seulement}" if a.seulement else ""
    out = ICI / "sortie" / f"test_application_{a.modele.replace(':', '_')}{suffixe}.json"
    out.write_text(json.dumps({"synthese": synthese, "scenarios": b.resultats}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Rapport :", out)


if __name__ == "__main__":
    main()
