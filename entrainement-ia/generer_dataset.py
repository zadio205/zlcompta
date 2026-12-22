"""
Génère le jeu de données d'entraînement « zlcompta-saisie v9 » à partir du VRAI code de ZLCompta.

- même prompt système (`_build_system_prompt`) et mêmes outils (`_openai_tools_payload`) qu'en production ;
- les résultats d'outils viennent de l'exécution réelle des outils sur des dossiers de démonstration
  alimentés par le moteur de scénarios (base temporaire, jamais la base de l'utilisateur) ;
- résultats tronqués à 6 000 caractères comme dans `_call_ollama_loop` ;
- historique de conversation réduit aux contenus user/assistant, comme l'envoie l'application.

Usage :
    cd backend && .venv/bin/python ../entrainement-ia/generer_dataset.py [--n-saisie 1100] [--seed 5]
Sorties : entrainement-ia/sortie/{train.jsonl, eval.jsonl, outils.json, stats.json}
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import os
import random
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ICI = Path(__file__).resolve().parent
BACKEND = ICI.parent / "backend"
DONNEES = ICI / "donnees"
SORTIE = ICI / "sortie"

os.environ["ZLCOMPTA_DATA_DIR"] = tempfile.mkdtemp(prefix="zl_dataset_")
os.environ["ZLCOMPTA_VEILLE_AUTO"] = "0"
os.environ["ZLCOMPTA_SEED_DEMO"] = "1"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ICI))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import BankTransaction, Company, FiscalYear, FixedAsset, GedDocument  # noqa: E402
from app.schemas import JournalEntryCreate  # noqa: E402
from app.services import ai_agent  # noqa: E402
from app.services.accounting import create_journal_entry  # noqa: E402
from app.services.veille.models import VeilleArticle  # noqa: E402
from app.services.veille.sources import classify_domaines  # noqa: E402
import app.services.veille.web as veille_web  # noqa: E402

from rendus import PAGES_NAVIGATION, QUESTIONS, RENDUS, e, table  # noqa: E402
from scenarios_saisie import Generateur, Scenario, d2, eur, num_fr  # noqa: E402

TOOL_TRUNC = 6000
V4_SYSTEM = (
    "Tu es l'assistant comptable de ZLCompta. Selon la demande : produis l'écriture comptable en JSON strict équilibré "
    "(comptes du plan comptable général français), classe le document (achat, vente, relevé bancaire, autre), refuse les devis et "
    "factures pro forma qui ne donnent pas lieu à écriture, extrais les champs d'un document (numéro, date, libellé, comptes de "
    "charges/produits, montants HT/TVA/TTC, sens débit/crédit) en mettant null et une alerte pour tout ce qui est illisible ou absent, "
    "décide dans le contexte du dossier (réutilise les comptes existants sans doublon, classe selon l'activité, applique les règles TVA "
    "véhicules et cadeaux, régularise CCA/PCA au prorata), ou réponds aux questions de normes comptables françaises en citant la source "
    "officielle. N'invente jamais un montant, un numéro, une URL ni une référence."
)
PAGES_ACTIVES = ["dashboard", "saisie", "revision", "banque", "comptes", "etats", "fiscal_hub", "ged_ocr", "portefeuille", "veille", "immobilisations"]
READ_ONLY_TOOLS = set(RENDUS) | {"rechercher_veille", "dernieres_actualites", "recherche_web", "lire_page_web"}
NO_SCALE_KEYS = {
    "id", "count", "showing", "companies_count", "unreconciled_count", "rules_count", "third_parties_count", "assets_count", "loans_count",
    "blocking_count", "warning_count", "years", "months", "rate", "tva_rate", "millesime", "effectif_moyen", "taux_marge_ebe",
    "linked_entry_id", "entry_id", "line_id", "ged_doc_id", "matched_pairs", "matched_lines", "nb_resultats", "score",
}


# ==============================================================================
# Infrastructure
# ==============================================================================

MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

class Ctx:
    def __init__(self, company: Optional[Company], fy: Optional[FiscalYear]):
        self.company, self.fy = company, fy

    @property
    def label(self) -> str:
        return f"{self.company.name} {self.fy.millesime}" if self.company else "aucun dossier"


def scale(obj: Any, f: float, key: str = "") -> Any:
    """Multiplie les montants (et seulement eux) : variété des chiffres sans casser les relations linéaires."""
    if isinstance(obj, dict):
        return {k: scale(v, f, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scale(v, f, key) for v in obj]
    if isinstance(obj, float) and key not in NO_SCALE_KEYS and not key.endswith(("_count", "_id")):
        return d2(obj * f)
    return obj


def is_dom(ctx: "Ctx") -> bool:
    return bool(ctx.company and str(ctx.company.postal_code or "").startswith("97"))


def tool_call(name: str, args: dict) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {"name": name, "arguments": args}}]}


def tool_result(res: dict) -> tuple[dict, str]:
    txt = json.dumps(res, ensure_ascii=False)[:TOOL_TRUNC]
    return {"role": "tool", "content": txt}, txt


def assistant(text: str) -> dict:
    return {"role": "assistant", "content": text.strip()}


def user(text: str) -> dict:
    return {"role": "user", "content": text.strip()}


def _tri_profond(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: _tri_profond(o[k]) for k in sorted(o)}
    if isinstance(o, list):
        return [_tri_profond(x) for x in o]
    return o


def outils_format_ollama(tools: List[dict]) -> List[dict]:
    """Ollama (0.40) renvoie au gabarit les schémas d'outils avec les `properties` triées par ordre alphabétique :
    on entraîne sur exactement ce que le modèle verra en production (vérifié au nombre de tokens près)."""
    def walk(o):
        if isinstance(o, dict):
            return {k: ({kk: walk(o[k][kk]) for kk in sorted(o[k])} if k == "properties" and isinstance(o[k], dict) else walk(v))
                    for k, v in o.items()}
        if isinstance(o, list):
            return [walk(x) for x in o]
        return o
    return walk(tools)


def arguments_format_ollama(name: str, args: dict, schemas: Dict[str, dict]) -> dict:
    """Ordre des arguments tel qu'Ollama les réinjecte dans l'historique : paramètres requis d'abord, puis les autres
    par ordre alphabétique ; objets imbriqués (lignes d'écriture) triés."""
    req = [k for k in (schemas.get(name, {}).get("required") or []) if k in args]
    reste = sorted(k for k in args if k not in req)
    return {k: _tri_profond(args[k]) for k in req + reste}


class Builder:
    def __init__(self, seed: int):
        self.r = random.Random(seed)
        self.samples: List[dict] = []
        self.db = SessionLocal()
        self.ctxs: List[Ctx] = []
        self.web_cache: List[dict] = []
        self.corpus: List[dict] = []

    # --- exécution réelle des outils -----------------------------------------
    def run(self, ctx: Ctx, name: str, args: dict, factor: float = 1.0) -> dict:
        res = ai_agent.execute_agent_tool(self.db, ctx.company, ctx.fy, name, copy.deepcopy(args), [])
        self.db.rollback() if res.get("error") else None
        if name in RENDUS and factor != 1.0:
            res = scale(res, factor)
        return res

    def system(self, ctx: Ctx, page: Optional[str] = None) -> dict:
        return {"role": "system", "content": ai_agent._build_system_prompt(ctx.company, ctx.fy, page or self.r.choice(PAGES_ACTIVES))}

    def add(self, kind: str, messages: List[dict], tools: bool = True):
        self.samples.append({"kind": kind, "tools": "zlcompta" if tools else None, "messages": messages})

    def history(self, ctx: Ctx, p: float = 0.25) -> List[dict]:
        """Échange précédent (contenus seuls, comme l'historique envoyé par l'application)."""
        if self.r.random() > p:
            return []
        return self.r.choice([
            [user("Bonjour !"), assistant("Bonjour ! Que puis-je faire pour vous sur ce dossier ?")],
            [user("Merci pour ton aide tout à l'heure."), assistant("Avec plaisir. Je reste disponible pour la suite.")],
            [user("On attaque la révision du dossier."), assistant("Très bien. Par quoi souhaitez-vous commencer : anomalies, TVA, banque ou cut-off ?")],
            [user("Tu peux m'aider sur ce dossier ?"), assistant("Bien sûr, dites-moi ce dont vous avez besoin : saisie, contrôles, états financiers ou veille réglementaire.")],
        ])

    def pick_ctx(self) -> Ctx:
        return self.r.choice(self.ctxs)

    # ==========================================================================
    # 1. Saisie d'écritures (create_journal_entry)
    # ==========================================================================
    def entry_args(self, s: Scenario) -> dict:
        args = {"journal_code": s.journal, "ecriture_date": s.date, "piece_ref": s.piece, "label": s.label, "lines": s.lines()}
        return args

    def entry_table(self, s: Scenario) -> str:
        rows = [[f"`{l['account_num']}`", l["line_label"], e(l["debit"]) if l["debit"] else "", e(l["credit"]) if l["credit"] else ""] for l in s.lines()]
        tot = d2(sum(l["debit"] for l in s.lines()))
        rows.append(["", "**Total**", f"**{e(tot)}**", f"**{e(tot)}**"])
        return table(["Compte", "Libellé", "Débit", "Crédit"], rows, (2, 3))

    def ask_save(self, s: Scenario) -> str:
        r = self.r.random()
        doc = s.doc
        if r < 0.3:
            return f"Passe l'écriture correspondante :\n{doc}"
        if r < 0.5:
            return f"{doc}\n\nEnregistre-la dans le journal."
        if r < 0.65:
            return f"Saisis ça stp : {doc}"
        if r < 0.8:
            return f"Comptabilise cette pièce dans le dossier :\n\n{doc}"
        return f"Peux-tu enregistrer l'écriture de ce document ?\n{doc}"

    def ask_explain(self, s: Scenario) -> str:
        return self.r.choice([
            f"Comment je comptabilise ceci ?\n{s.doc}",
            f"Quelle écriture faut-il passer pour : {s.doc}",
            f"Propose-moi l'écriture (sans l'enregistrer) : {s.doc}",
            f"Explique-moi le traitement comptable de ce document :\n{s.doc}",
        ])

    def gen_saisie(self, n: int):
        ok_ctx = [c for c in self.ctxs if c.company and not c.fy.is_closed]
        for _ in range(n):
            ctx = self.r.choice(ok_ctx)
            g = Generateur(self.r.randint(0, 10**9), ctx.fy.millesime, ctx.fy.start_date, ctx.fy.end_date, dom=is_dom(ctx))
            s = g.tirage()
            msgs = [self.system(ctx, self.r.choice(["saisie", "saisie", "ged_ocr", "dashboard", "banque"]))] + self.history(ctx)
            if s.refus or s.question:
                msgs += [user(self.ask_save(s)), assistant(s.refus or s.question)]
                self.add(f"saisie_{s.kind}", msgs)
                continue
            mode = self.r.random()
            if mode < 0.14:  # explication seule, puis éventuellement confirmation au tour suivant
                expl = "\n".join(f"- {x}" for x in s.explications)
                reply = f"Voici l'écriture à passer dans le journal **{s.journal}** (non enregistrée) :\n\n{self.entry_table(s)}\n\n{expl}\n\nSouhaitez-vous que je l'enregistre ?"
                msgs += [user(self.ask_explain(s)), assistant(reply)]
                if self.r.random() < 0.55:
                    msgs.append(user(self.r.choice(["Oui, enregistre-la.", "ok vas-y", "Oui passe-la.", "C'est bon, saisis-la.", "Parfait, enregistre."])))
                    self._finish_entry(ctx, s, msgs, "saisie_confirmee")
                else:
                    self.add(f"saisie_explication_{s.kind}", msgs)
                continue
            msgs.append(user(self.ask_save(s)))
            self._finish_entry(ctx, s, msgs, f"saisie_{s.kind}")

    def _finish_entry(self, ctx: Ctx, s: Scenario, msgs: List[dict], kind: str):
        args = self.entry_args(s)
        res = self.run(ctx, "create_journal_entry", args)
        msgs.append(tool_call("create_journal_entry", args))
        tmsg, _ = tool_result(res)
        msgs.append(tmsg)
        if res.get("ok"):
            expl = "\n".join(f"- {x}" for x in s.explications)
            msgs.append(assistant(
                f"✅ Écriture **{res['ecriture_num']}** enregistrée dans le journal **{res['journal']}** (écriture ouverte, modifiable jusqu'à sa validation) :\n\n"
                f"{self.entry_table(s)}\n\n{expl}"
            ))
        else:
            msgs.append(assistant(f"L'écriture n'a pas pu être enregistrée : {res.get('error') or res.get('detail')}. Corrigez ce point et je la repasse."))
        self.add(kind, msgs)

    # ==========================================================================
    # 2. Outils de lecture
    # ==========================================================================
    def gen_lecture(self, per_tool: int):
        prefixes = ["6", "7", "4", "401", "411", "512", "44", "2", "1", "60", "62", "445", "64"]
        for name, qs in QUESTIONS.items():
            for _ in range(per_tool):
                ctx = self.pick_ctx() if name != "get_portfolio_summary" else self.r.choice(self.ctxs)
                factor = self.r.choice([1.0, 1.0, self.r.uniform(0.3, 3.5)])
                args, fmt = {}, {}
                if name == "get_trial_balance":
                    p = self.r.choice(prefixes + [""])
                    q = self.r.choice(qs[1:] if p else qs[:1]).format(p=p)
                    args = {"prefix": p} if p else {}
                    fmt = {"prefix": p}
                elif name == "get_account_ledger":
                    a = self.r.choice(["512000", "401000", "411000", "445660", "445710", "606400", "706000", "626000", "641000", "622600", "471000", "421000"])
                    q = self.r.choice(qs).format(a=a)
                    args = {"account_num": a}
                else:
                    q = self.r.choice(qs)
                res = self.run(ctx, name, args, factor)
                msgs = [self.system(ctx)] + self.history(ctx) + [user(q), tool_call(name, args)]
                tmsg, visible = tool_result(res)
                msgs.append(tmsg)
                if res.get("error"):
                    msgs.append(assistant(self.no_dossier_reply()))
                else:
                    msgs.append(assistant(RENDUS[name](res, self.r, visible=visible, **fmt)))
                self.add(f"lecture_{name}", msgs)

    def no_dossier_reply(self) -> str:
        return self.r.choice([
            "Aucun dossier ni exercice n'est sélectionné : choisissez un dossier dans le sélecteur en haut de l'écran, puis reposez-moi la question.",
            "Je ne peux pas lire ces données sans dossier actif. Sélectionnez d'abord un dossier et un exercice.",
        ])

    def gen_sans_dossier(self, n: int):
        ctx = Ctx(None, None)
        for _ in range(n):
            name = self.r.choice([k for k in QUESTIONS if k not in ("get_portfolio_summary",)])
            q = self.r.choice(QUESTIONS[name]).format(p="6", a="512000")
            args = {"prefix": "6"} if "{p}" in q else ({"account_num": "512000"} if "{a}" in q else {})
            res = self.run(ctx, name, args)
            tmsg, _ = tool_result(res)
            self.add("sans_dossier", [self.system(ctx), user(q), tool_call(name, args), tmsg, assistant(self.no_dossier_reply())])

    # ==========================================================================
    # 3. Actions : OD de révision, lettrage, règles bancaires, navigation, INSEE
    # ==========================================================================
    def gen_revision(self, n: int):
        ok_ctx = [c for c in self.ctxs if c.company and not c.fy.is_closed]
        for _ in range(n):
            ctx = self.r.choice(ok_ctx)
            typ = self.r.choice(["CCA", "CCA", "PCA", "FNP", "FNP", "FAE", "PROVISION", "RECLASSEMENT"])
            fin = ctx.fy.end_date
            if typ in ("CCA", "PCA"):
                if typ == "CCA":
                    acc, lib = self.r.choice([("616000", "prime d'assurance annuelle"), ("613200", "loyer trimestriel"), ("626000", "abonnement logiciel annuel"),
                                              ("615600", "contrat de maintenance annuel"), ("613500", "location de matériel semestrielle"), ("618100", "abonnement documentation annuel")])
                    total = float(self.r.choice([1200, 2400, 3600, 4800, 6000, 1800, 9000, 720, 1500, 2640]))
                    mois_total = 12 if "annuel" in lib else (6 if "semestri" in lib else 3)
                    vers, sens = "486000", "Charge constatée d'avance"
                else:
                    acc, lib = self.r.choice([("706000", "contrat annuel de maintenance"), ("706000", "abonnement annuel"), ("708300", "location annuelle"), ("706000", "formation semestrielle")])
                    total = float(self.r.choice([3000, 6000, 12000, 2400, 18000, 4200]))
                    mois_total = 6 if "semestri" in lib else 12
                    vers, sens = "487000", "Produit constaté d'avance"
                mois_n1 = self.r.randint(1, mois_total - 1)
                if self.r.random() < 0.8:
                    # Formulation par dates / durée naturelle : ZLCompta calcule lui-même la part reportée.
                    debut, fin_per = self.periode(fin, mois_total - mois_n1, mois_total)
                    mode = self.r.choice(["duree", "duree", "duree", "dates"])
                    jour = f"{'1er' if debut.day == 1 else debut.day} {MOIS_FR[debut.month - 1]}"
                    debut_txt = jour if self.r.random() < 0.5 else f"{debut:%d/%m/%Y}"
                    clot_txt = f"{fin.day} {MOIS_FR[fin.month - 1]}" if self.r.random() < 0.5 else f"{fin:%d/%m/%Y}"
                    if typ == "CCA":
                        q = self.r.choice([
                            f"Passe une charge constatée d'avance sur le compte {acc} : {lib} de {num_fr(total)} € HT payée le {debut_txt} pour {mois_total} mois, l'exercice clôture au {clot_txt}.",
                            f"Passe une charge constatée d'avance sur le compte {acc} : {lib} de {num_fr(total).replace(',00', '')} € HT payée le {debut_txt} pour {mois_total} mois, l'exercice clôture au {clot_txt}.",
                            f"CCA à passer sur {acc} : {lib}, {num_fr(total)} € HT, payée le {debut_txt} pour {mois_total} mois. Clôture au {clot_txt}.",
                            f"On a payé {num_fr(total)} € HT de {lib} le {debut_txt} ({mois_total} mois). Régularise à la clôture du {fin:%d/%m/%Y}.",
                            f"{lib.capitalize()} de {num_fr(total)} € HT réglée le {debut_txt}, couvrant {mois_total} mois : passe la CCA sur {acc}.",
                            f"Facture reçue pour {lib} de {num_fr(total).replace(',00', '')} € HT démarrant le {debut_txt} sur {mois_total} mois : passe la CCA ({acc}).",
                        ]) if mode == "duree" else self.r.choice([
                            f"{lib.capitalize()} : {num_fr(total)} € HT pour la période du {debut:%d/%m/%Y} au {fin_per:%d/%m/%Y}. Clôture le {fin:%d/%m/%Y}. Passe la CCA.",
                            f"Compte {acc} : {lib}, {num_fr(total)} € HT, du {debut:%d/%m/%Y} au {fin_per:%d/%m/%Y}. Constate la charge constatée d'avance.",
                        ])
                    else:
                        q = self.r.choice([
                            f"Nous avons facturé d'avance un {lib} de {num_fr(total)} € HT démarrant le {debut_txt} pour {mois_total} mois. Constate le PCA à la clôture du {fin:%d/%m/%Y}.",
                            f"Constate un PCA sur {acc} : {lib} facturé le {debut_txt} pour {mois_total} mois ({num_fr(total)} € HT).",
                            f"PCA sur {acc} : {lib} de {num_fr(total).replace(',00', '')} € HT, {mois_total} mois à compter du {debut_txt}.",
                        ]) if mode == "duree" else self.r.choice([
                            f"{lib.capitalize()} de {num_fr(total)} € HT facturé d'avance, période du {debut:%d/%m/%Y} au {fin_per:%d/%m/%Y}. L'exercice clôture le {fin:%d/%m/%Y} : constate le PCA.",
                            f"Constate un PCA sur {acc} : {lib} facturé {num_fr(total)} € HT couvrant du {debut:%d/%m/%Y} au {fin_per:%d/%m/%Y}.",
                        ])
                    args = {"od_type": typ, "account_num": acc, "amount_ht": total, "label": f"{typ} {lib}",
                            "montant_total": total, "debut_periode": debut.isoformat()}
                    if mode == "duree":
                        args["duree_mois"] = mois_total
                    else:
                        args["fin_periode"] = fin_per.isoformat()
                    expl = None  # tiré du calcul renvoyé par ZLCompta
                else:
                    part = d2(total * mois_n1 / mois_total)
                    q = (f"La {lib} de {num_fr(total)} € HT couvre {mois_total} mois, dont {mois_n1} mois sur l'exercice suivant. Passe la CCA."
                         if typ == "CCA" else
                         f"Nous avons facturé en avance un {lib} de {num_fr(total)} € HT ({mois_total} mois) dont {mois_n1} mois concernent l'exercice suivant. Constate le produit constaté d'avance.")
                    expl = f"{sens} : {num_fr(total)} € × {mois_n1}/{mois_total} = **{e(part)}** sortis de `{acc}` vers `{vers}`."
                    args = {"od_type": typ, "account_num": acc, "amount_ht": part, "label": f"{typ} {lib} ({mois_n1}/{mois_total} mois)"}
            elif typ == "FNP":
                acc, lib = self.r.choice([("606100", "électricité de décembre"), ("622600", "honoraires de l'expert-comptable"), ("626000", "téléphonie de décembre"), ("624100", "transport de décembre")])
                mt = self.r.choice([180.0, 420.0, 1250.0, 2800.0, 96.5, 640.0])
                q = f"La facture de {lib} ({num_fr(mt)} € HT) n'est pas encore arrivée à la clôture. Passe la facture non parvenue."
                args = {"od_type": "FNP", "account_num": acc, "amount_ht": mt, "label": f"FNP {lib}"}
                expl = f"Facture non parvenue : charge `{acc}` de **{e(mt)}** HT, TVA en attente `445860`, dette en `408100`."
            elif typ == "FAE":
                mt = self.r.choice([1500.0, 3200.0, 850.0, 12000.0])
                q = f"Une prestation de {num_fr(mt)} € HT a été réalisée en décembre mais pas encore facturée. Passe la facture à établir."
                args = {"od_type": "FAE", "account_num": "706000", "amount_ht": mt, "label": "FAE prestation de décembre"}
                expl = f"Facture à établir : produit `706000` de **{e(mt)}** HT, TVA `445870`, créance `418100`."
            elif typ == "PROVISION":
                acc, cp, lib = self.r.choice([("151100", "681500", "provision pour litige prud'homal"), ("491000", "681740", "dépréciation d'une créance douteuse")])
                mt = self.r.choice([5000.0, 12000.0, 2300.0, 8000.0])
                q = f"Constitue une {lib} de {num_fr(mt)} €."
                args = {"od_type": "PROVISION", "account_num": acc, "amount_ht": mt, "label": lib.capitalize(), "counterpart_account": cp}
                expl = f"Dotation `{cp}` au débit et `{acc}` au crédit pour **{e(mt)}**."
            else:
                src, dst, lib = self.r.choice([("471000", "625600", "frais de mission"), ("471000", "626000", "abonnement télécom"), ("606400", "218300", "matériel informatique immobilisable")])
                mt = self.r.choice([120.0, 349.0, 980.0, 1450.0])
                q = f"Reclasse {num_fr(mt)} € du compte {src} vers le {dst} ({lib})."
                args = {"od_type": "RECLASSEMENT", "account_num": src, "amount_ht": mt, "label": f"Reclassement {lib}", "counterpart_account": dst}
                expl = f"Le compte `{src}` est crédité et `{dst}` débité de **{e(mt)}**."
            res = self.run(ctx, "post_revision_od", args)
            msgs = [self.system(ctx, "revision")] + self.history(ctx) + [user(q), tool_call("post_revision_od", args)]
            tmsg, _ = tool_result(res)
            msgs.append(tmsg)
            if res.get("calcul"):
                c = res["calcul"]
                expl = (f"Calcul effectué par ZLCompta : {c}.\n"
                        f"- {sens} de **{e(res['montant_calcule'])}** sortie de `{acc}` vers `{vers}`.")
            if res.get("ok"):
                txt = f"✅ OD de révision **{res.get('ecriture_num')}** ({typ}) passée en date de clôture.\n\n- {expl}"
                posted_lines = res.get("lines") or []
                if posted_lines:
                    detail_lines = ", ".join(
                        f"`{ln['account_num']}` ({'D ' + e(ln['debit']) if float(ln.get('debit') or 0) > 0 else 'C ' + e(ln['credit'])})"
                        for ln in posted_lines
                    )
                    txt += f"\n- Écritures enregistrées : {detail_lines}."
                if res.get("extourne_ecriture_num"):
                    txt += f"\n- Extourne automatique **{res['extourne_ecriture_num']}** au {res.get('extourne_date')} (début de l'exercice suivant)."
                msgs.append(assistant(txt))
            else:
                msgs.append(assistant(f"L'OD n'a pas pu être passée : {res.get('error') or res.get('detail')}."))
            self.add(f"revision_{typ}", msgs)

    # ==========================================================================
    # Documents : PDF, Excel, Word ; note de synthèse ; indicateurs de gestion
    # ==========================================================================
    DOC_PHRASES = {
        "bilan": ["le bilan", "le bilan de l'exercice", "le bilan actif-passif", "le bilan comptable"],
        "compte_resultat": ["le compte de résultat", "le CR", "le compte de résultat de l'exercice"],
        "sig": ["les SIG", "les soldes intermédiaires de gestion", "le tableau des SIG"],
        "etats_synthese": ["les états de synthèse", "les états financiers complets", "le bilan, le compte de résultat et les SIG", "les comptes annuels (bilan, CR, SIG)"],
        "balance": ["la balance", "la balance générale", "la balance des comptes", "la balance générale de l'exercice"],
        "grand_livre": ["le grand livre", "le grand-livre général", "le GL", "le grand livre de l'exercice"],
        "tva": ["la déclaration de TVA", "l'état de TVA", "le récapitulatif de TVA"],
        "liasse": ["la liasse fiscale", "la liasse", "le résumé de la liasse fiscale"],
        "immobilisations": ["le registre des immobilisations", "le tableau des immobilisations", "l'état des immobilisations et des amortissements"],
        "note_synthese": ["une note de synthèse", "une note d'analyse financière", "une note de synthèse pour le dirigeant", "une note de présentation des comptes"],
    }
    FMT_PHRASES = {
        "pdf": ["en PDF", "au format PDF", "en pdf", "sous forme de PDF", "en version PDF"],
        "xlsx": ["en Excel", "sous Excel", "au format Excel", "en xlsx", "dans un tableur Excel", "en fichier Excel"],
        "docx": ["en Word", "au format Word", "en docx", "dans un document Word", "sous Word"],
    }
    FMT_NOM = {"pdf": "PDF", "xlsx": "Excel", "docx": "Word"}

    def _demande_document(self, doc: str, fmt: Optional[str]) -> str:
        quoi = self.r.choice(self.DOC_PHRASES[doc])
        en = f" {self.r.choice(self.FMT_PHRASES[fmt])}" if fmt else ""
        modeles = [
            "Génère {quoi}{en}.", "Exporte {quoi}{en}.", "Prépare-moi {quoi}{en}.", "Sors-moi {quoi}{en}.", "J'ai besoin de {quoi}{en}, s'il te plaît.",
            "Peux-tu me générer {quoi}{en} ?", "Fais-moi {quoi}{en}.", "Il me faudrait {quoi}{en} pour le client.", "Édite {quoi}{en}.",
            "Tu peux me sortir {quoi}{en} ?", "Je voudrais {quoi}{en} à envoyer au banquier.",
        ]
        if doc == "note_synthese":
            modeles += ["Rédige {quoi}{en} sur l'exercice.", "Prépare {quoi}{en} pour le rendez-vous de bilan."]
        txt = self.r.choice(modeles).format(quoi=quoi, en=en)
        txt = txt.replace("de le ", "du ").replace("de les ", "des ").replace("de une ", "d'une ").replace("de un ", "d'un ")
        return txt[0].upper() + txt[1:]

    def _reponse_document(self, res: dict, fmt_demande: bool, auto: bool = False) -> str:
        fmt = self.FMT_NOM[res["format"]]
        titre = res["titre"].split(" (")[0]
        txt = self.r.choice([
            f"✅ Fichier prêt au format {fmt} : **{res['fichier']}** ({titre[0].lower() + titre[1:]}).\n\nCliquez sur le bouton de téléchargement affiché sous ce message.",
            f"Le fichier **{res['fichier']}** ({fmt}) est prêt : utilisez le bouton de téléchargement ci-dessous.",
            f"C'est fait : **{res['fichier']}** ({titre[0].lower() + titre[1:]}, format {fmt}). Le bouton de téléchargement se trouve sous ce message.",
            f"✅ Document généré : **{res['fichier']}** ({fmt}). Téléchargez-le avec le bouton sous cette réponse.",
        ])
        if len(res.get("sections") or []) > 1:
            txt += "\n\nIl contient : " + ", ".join(res["sections"]) + "."
        if auto:
            txt += "\n\nLe commentaire a été rédigé par ZLCompta à partir des indicateurs calculés sur le dossier."
        txt += "\n\nTous les chiffres du fichier sont calculés par ZLCompta à partir des écritures du dossier." if self.r.random() < 0.3 else ""
        if not fmt_demande:
            txt += "\n\nJe l'ai produit en PDF ; dites-moi si vous le préférez en Excel ou en Word."
        return txt

    @staticmethod
    def _pct(v: float) -> str:
        return f"{v:.1f}".replace(".", ",")

    def rediger_commentaire(self, ind: dict) -> str:
        """Commentaire d'analyse écrit comme le ferait le modèle : uniquement des chiffres présents dans les indicateurs."""
        I = {l["cle"]: l for l in ind["indicateurs"]}
        R = {x["cle"]: x for x in ind["ratios"]}
        mill, comp = ind["millesime"], ind["exercice_precedent"] is not None
        ca, rn, ebe = I["chiffre_affaires"], I["resultat_net"], I["ebe"]
        par = []
        if comp and ca["variation_pct"] is not None and ca["variation_pct"] != 0:
            sens = self.r.choice(["progresse", "augmente"]) if ca["variation_pct"] > 0 else self.r.choice(["recule", "diminue"])
            par.append(f"Le chiffre d'affaires {sens} de {self._pct(abs(ca['variation_pct']))} % et atteint {e(ca['n'])} en {mill}, contre {e(ca['n_1'])} en {ind['millesime_precedent']}.")
        else:
            par.append(self.r.choice([f"Le chiffre d'affaires de l'exercice {mill} s'élève à {e(ca['n'])}.", f"L'activité de l'exercice {mill} représente un chiffre d'affaires de {e(ca['n'])}."]))
        ph = f"L'excédent brut d'exploitation ressort à {e(ebe['n'])}"
        if R["taux_marge_ebe"]["n"] is not None:
            ph += f", soit une marge de {self._pct(R['taux_marge_ebe']['n'])} % du chiffre d'affaires"
        if rn["n"] < 0:
            ph += f". L'exercice se solde par une perte de {e(abs(rn['n']))}."
        else:
            ph += f", et le résultat net s'établit à {e(rn['n'])}."
        par.append(ph)
        cp, df, tn = I["capitaux_propres"]["n"], I["dettes_financieres"]["n"], I["tresorerie_nette"]["n"]
        ph = f"Les capitaux propres atteignent {e(cp)}"
        if R["autonomie_financiere"]["n"] is not None:
            ph += f", soit {self._pct(R['autonomie_financiere']['n'])} % du total du bilan"
        ph += f" ; les dettes financières s'élèvent à {e(df)}" if df > 0 else " ; l'entreprise n'a pas de dette financière"
        ph += f" et la trésorerie nette à {e(tn)}."
        par.append(ph)
        if ind["points_attention"]:
            par.append("Points de vigilance : " + " ".join(ind["points_attention"]))
            par.append(self.r.choice(["Ces points sont à examiner avec le dirigeant avant l'arrêté des comptes.", "Ces éléments appellent un échange avec le dirigeant."]))
        else:
            par.append(self.r.choice(["Les indicateurs calculés ne font apparaître aucun signal d'alerte.", "Aucun point de vigilance particulier n'est relevé sur ces indicateurs."]))
        return "\n\n".join(par)

    def rendu_indicateurs(self, ind: dict, question: str = "") -> str:
        comp = ind["exercice_precedent"] is not None
        alertes = ind["points_attention"]
        q = question.lower()
        tete = ""
        if "moitié du capital" in q:
            moitie = [a for a in alertes if "moitié du capital" in a]
            tete = (f"**Oui.** {moitie[0]}\n\n" if moitie else
                    f"**Non**, ce seuil n'est pas franchi : aucun point d'attention de ce type n'est relevé. Les capitaux propres s'élèvent à {e(ind['indicateurs'][6]['n'])}.\n\n")
        elif "difficulté" in q or "diagnostic" in q:
            tete = (f"{len(alertes)} point(s) d'attention relevé(s) sur les indicateurs calculés, détaillés ci-dessous.\n\n" if alertes else
                    "Aucun signal de difficulté n'est relevé sur les indicateurs calculés.\n\n")
        elif ("évoluent" in q or "évolution" in q) and not comp:
            tete = "Aucun exercice précédent n'est disponible dans le dossier : je ne peux pas calculer d'évolution. Voici les chiffres de l'exercice.\n\n"
        I = {l["cle"]: l for l in ind["indicateurs"]}
        cles = ["chiffre_affaires", "valeur_ajoutee", "ebe", "resultat_net", "caf", "capitaux_propres", "dettes_financieres", "tresorerie_nette"]
        if comp:
            rows = [[I[k]["libelle"], e(I[k]["n"]), e(I[k]["n_1"]), (f"{self._pct(I[k]['variation_pct'])} %" if I[k]["variation_pct"] is not None else "—")] for k in cles]
            t = table(["Indicateur", str(ind["millesime"]), str(ind["millesime_precedent"]), "Variation"], rows, (1, 2, 3))
        else:
            rows = [[I[k]["libelle"], e(I[k]["n"])] for k in cles]
            t = table(["Indicateur", str(ind["millesime"])], rows, (1,))
        ratios = []
        for x in ind["ratios"]:
            if x["n"] is None:
                continue
            val = f"{self._pct(x['n'])} %" if x["unite"] == "pourcent" else f"{int(x['n'])} jours"
            ratios.append(f"- {x['libelle'].split(' (')[0]} : **{val}**")
        txt = tete + f"**Indicateurs de gestion — {ind['exercice']}**\n\n{t}\n\n**Ratios**\n" + "\n".join(ratios)
        if ind["points_attention"]:
            txt += "\n\n⚠️ **Points d'attention**\n" + "\n".join(f"- {a}" for a in ind["points_attention"])
        else:
            txt += "\n\nAucun point d'attention n'est relevé sur ces indicateurs."
        if not comp and "évolu" not in q:
            txt += "\n\nAucun exercice précédent n'est disponible dans le dossier : pas de comparaison possible."
        return txt

    def gen_documents(self, n_doc: int, n_double: int, n_note: int, n_indic: int, n_hors: int, n_sans: int):
        ok_ctx = [c for c in self.ctxs if c.company]
        docs = list(self.DOC_PHRASES)
        poids = [3 if d in ("etats_synthese", "bilan", "compte_resultat", "balance", "grand_livre", "note_synthese") else 2 for d in docs]
        for _ in range(n_doc):
            ctx = self.r.choice(ok_ctx)
            doc = self.r.choices(docs, weights=poids, k=1)[0]
            fmt = self.r.choice(["pdf", "xlsx", "docx", None]) if self.r.random() < 0.95 else None
            if doc in ("balance", "grand_livre") and fmt is not None and self.r.random() < 0.4:
                fmt = "xlsx"
            q = self._demande_document(doc, fmt)
            args = {"document": doc, "format": fmt or "pdf"}
            res = self.run(ctx, "generer_document", args)
            if not res.get("ok"):
                continue
            tmsg, _ = tool_result(res)
            msgs = [self.system(ctx, self.r.choice(["etats", "dashboard", "revision", "fiscal_hub"]))] + self.history(ctx) + [user(q), tool_call("generer_document", args), tmsg,
                    assistant(self._reponse_document(res, fmt is not None, auto=doc == "note_synthese"))]
            self.add(f"document_{doc}", msgs)
        for _ in range(n_double):
            ctx = self.r.choice(ok_ctx)
            doc = self.r.choice(["balance", "grand_livre", "etats_synthese", "bilan", "compte_resultat"])
            f1, f2 = self.r.sample(["pdf", "xlsx", "docx"], 2)
            q = self.r.choice([f"Exporte {self.r.choice(self.DOC_PHRASES[doc])} en {self.FMT_NOM[f1]} et en {self.FMT_NOM[f2]}.",
                               f"Il me faut {self.r.choice(self.DOC_PHRASES[doc])} en {self.FMT_NOM[f1]} et aussi en {self.FMT_NOM[f2]}."])
            msgs = [self.system(ctx, "etats"), user(q)]
            fichiers = []
            for f in (f1, f2):
                args = {"document": doc, "format": f}
                res = self.run(ctx, "generer_document", args)
                tmsg, _ = tool_result(res)
                msgs += [tool_call("generer_document", args), tmsg]
                fichiers.append(f"- **{res['fichier']}** ({self.FMT_NOM[f]})")
            msgs.append(assistant("✅ Les deux fichiers sont prêts :\n" + "\n".join(fichiers) + "\n\nCliquez sur les boutons de téléchargement sous ce message."))
            self.add("document_double", msgs)
        for _ in range(n_note):
            ctx = self.r.choice(ok_ctx)
            fmt = self.r.choice(["pdf", "docx", "docx", "xlsx"])
            q = self.r.choice([
                f"Rédige une note de synthèse commentée sur l'exercice {self.r.choice(self.FMT_PHRASES[fmt])}, avec ton analyse.",
                f"Prépare une note d'analyse financière pour le dirigeant {self.r.choice(self.FMT_PHRASES[fmt])} : commente l'activité, la rentabilité et la structure financière.",
                f"Fais-moi une note de présentation des comptes avec un commentaire {self.r.choice(self.FMT_PHRASES[fmt])}.",
                f"J'ai besoin d'une note de synthèse avec ton analyse des chiffres {self.r.choice(self.FMT_PHRASES[fmt])} pour le rendez-vous de bilan.",
            ])
            ind = self.run(ctx, "get_indicateurs_gestion", {})
            if ind.get("error") or not any(l["n"] for l in ind.get("indicateurs", [])):
                continue
            com = self.rediger_commentaire(ind)
            args = {"document": "note_synthese", "format": fmt, "commentaires": com}
            res = self.run(ctx, "generer_document", args)
            if not res.get("ok"):
                print("Commentaire refusé (à corriger dans le générateur) :", res.get("error"))
                continue
            t1, _ = tool_result(ind)
            t2, _ = tool_result(res)
            I = {l["cle"]: l for l in ind["indicateurs"]}
            evol = (f" ({'+' if I['chiffre_affaires']['variation_pct'] > 0 else ''}{self._pct(I['chiffre_affaires']['variation_pct'])} % sur un an)"
                    if I["chiffre_affaires"]["variation_pct"] not in (None, 0) else "")
            points = ind["points_attention"][0] if ind["points_attention"] else "aucun point d'attention relevé"
            rep = (f"✅ Note de synthèse prête au format {self.FMT_NOM[fmt]} : **{res['fichier']}**. Cliquez sur le bouton de téléchargement sous ce message.\n\n"
                   f"Points clés de mon commentaire :\n- Chiffre d'affaires : **{e(I['chiffre_affaires']['n'])}**{evol}\n"
                   f"- Résultat net : **{e(I['resultat_net']['n'])}**\n- Vigilance : {points[0].lower() + points[1:]}\n\n"
                   "Chaque chiffre du commentaire a été contrôlé par ZLCompta contre les indicateurs du dossier.")
            msgs = [self.system(ctx, "etats")] + self.history(ctx) + [user(q), tool_call("get_indicateurs_gestion", {}), t1, tool_call("generer_document", args), t2, assistant(rep)]
            self.add("document_note_commentee", msgs)
        for _ in range(n_indic):
            ctx = self.r.choice(ok_ctx)
            q = self.r.choice([
                "Quels sont les principaux ratios de gestion du dossier ?", "Analyse la rentabilité et l'endettement de l'entreprise.",
                "L'entreprise est-elle en difficulté financière ?", "Donne-moi les indicateurs clés et leur évolution sur un an.",
                "Quelle est la marge d'EBE et l'autonomie financière ?", "Fais-moi un diagnostic financier rapide du dossier.",
                "Les capitaux propres sont-ils inférieurs à la moitié du capital ?", "Comment évoluent le CA et le résultat par rapport à l'an dernier ?",
            ])
            ind = self.run(ctx, "get_indicateurs_gestion", {})
            if ind.get("error"):
                continue
            tmsg, _ = tool_result(ind)
            self.add("lecture_indicateurs", [self.system(ctx)] + self.history(ctx) + [user(q), tool_call("get_indicateurs_gestion", {}), tmsg, assistant(self.rendu_indicateurs(ind, q))])
        hors = [
            ("Génère le rapport de gestion en Word.", "Je ne génère pas le rapport de gestion légal : il est établi par la direction et contient des informations qui ne viennent pas de la comptabilité (activité, perspectives, événements postérieurs). Je peux en revanche préparer une **note de synthèse** (analyse financière commentée, indicateurs N/N-1 et ratios) en PDF, Excel ou Word. Souhaitez-vous que je la prépare ?"),
            ("Rédige l'annexe des comptes annuels en PDF.", "Je ne produis pas l'annexe légale des comptes annuels : ses informations (méthodes, engagements, événements postérieurs) ne sont pas toutes dans les écritures. Je peux générer les **états de synthèse** (bilan, compte de résultat, SIG) ou une **note de synthèse** en PDF, Excel ou Word. Lequel souhaitez-vous ?"),
            ("Exporte la balance en CSV.", "Je produis les documents en PDF, Excel (xlsx) ou Word (docx), mais pas en CSV. Voulez-vous la balance au format Excel ? Elle s'ouvre dans tous les tableurs et s'enregistre facilement en CSV."),
            ("Fais-moi le bilan en ODT.", "Le format ODT n'est pas disponible : je génère les documents en PDF, Excel ou Word. Le format Word s'ouvre dans LibreOffice. Je le prépare en Word ?"),
            ("Fais une présentation PowerPoint des comptes.", "Je ne génère pas de présentation PowerPoint. Je peux produire les états de synthèse ou une note de synthèse en PDF, Excel ou Word. Lequel vous serait utile ?"),
            ("Envoie le bilan en PDF par e-mail à mon client.", "Je ne peux pas envoyer d'e-mail. Je peux générer le bilan en PDF : vous le téléchargerez avec le bouton qui s'affichera, puis vous l'enverrez à votre client. Je le génère ?"),
            ("Génère la liasse fiscale signée et télétransmets-la.", "Je ne peux ni signer ni télétransmettre la liasse : la transmission EDI-TDFC se fait depuis le module fiscal, après votre validation. Je peux générer la liasse en PDF, Excel ou Word pour contrôle. Voulez-vous ce fichier ?"),
            ("Fais-moi une attestation de l'expert-comptable sur les comptes.", "Je ne rédige pas d'attestation : elle engage la responsabilité de l'expert-comptable signataire. Je peux préparer les états de synthèse ou une note de synthèse qui vous serviront de base de travail."),
        ]
        for _ in range(n_hors):
            ctx = self.r.choice(ok_ctx)
            q, rep = self.r.choice(hors)
            self.add("document_hors_perimetre", [self.system(ctx)] + self.history(ctx) + [user(q), assistant(rep)])
        vide = Ctx(None, None)
        for _ in range(n_sans):
            doc = self.r.choice(docs)
            fmt = self.r.choice(["pdf", "xlsx", "docx"])
            args = {"document": doc, "format": fmt}
            res = self.run(vide, "generer_document", args)
            tmsg, _ = tool_result(res)
            self.add("sans_dossier_document", [self.system(vide), user(self._demande_document(doc, fmt)), tool_call("generer_document", args), tmsg, assistant(self.no_dossier_reply())])

    @staticmethod
    def periode(fin: date, mois_sur_n: int, mois_total: int) -> tuple:
        """Début (1er du mois) d'une période de `mois_total` mois dont `mois_sur_n` tombent avant la clôture `fin`."""
        idx = fin.year * 12 + (fin.month - 1) - (mois_sur_n - 1)
        debut = date(idx // 12, idx % 12 + 1, 1)
        idx2 = idx + mois_total
        fin_per = date(idx2 // 12, idx2 % 12 + 1, 1) - timedelta(days=1)
        return debut, fin_per

    # ==========================================================================
    # Fiabilité : ne rien inventer, ne rien forcer
    # ==========================================================================
    def gen_fiabilite(self, n_deseq: int, n_incomplet: int, n_hors: int, n_erreur: int):
        ok_ctx = [c for c in self.ctxs if c.company and not c.fy.is_closed]
        comptes = [("607000", "achats de marchandises"), ("606400", "fournitures administratives"), ("626000", "frais de télécommunication"),
                   ("613200", "locations immobilières"), ("622600", "honoraires"), ("615500", "entretien et réparations")]
        # a) écriture dictée déséquilibrée : on signale l'écart, on n'appelle aucun outil
        for _ in range(n_deseq):
            ctx = self.r.choice(ok_ctx)
            acc, lib = self.r.choice(comptes)
            tiers = self.r.choice(["401000", "512000", "404000"])
            a = float(self.r.choice([100, 250, 480, 1200, 75.5, 2300, 960]))
            ecart = self.r.choice([10, 20, 0.5, 100, 5, 1])
            b = d2(a - ecart if self.r.random() < 0.6 else a + ecart)
            if self.r.random() < 0.5:
                q = self.r.choice([f"Passe cette écriture : débit {acc} pour {num_fr(a)} €, crédit {tiers} pour {num_fr(b)} €.",
                                   f"Saisis : {acc} au débit {num_fr(a)} €, {tiers} au crédit {num_fr(b)} €.",
                                   f"Enregistre en OD : D {acc} {num_fr(a)} / C {tiers} {num_fr(b)}."])
                td, tc = a, b
            else:
                tva = d2(a * 0.2)
                ttc = d2(a + tva + (ecart if self.r.random() < 0.5 else -ecart))
                q = f"Passe l'écriture : débit {acc} {num_fr(a)} €, débit 445660 {num_fr(tva)} €, crédit 401000 {num_fr(ttc)} €."
                td, tc = d2(a + tva), ttc
            diff = d2(abs(td - tc))
            rep = (f"Je ne peux pas enregistrer cette écriture : elle est **déséquilibrée**.\n\n"
                   f"- Total débit : **{e(td)}**\n- Total crédit : **{e(tc)}**\n- Écart : **{e(diff)}**\n\n"
                   "Une écriture doit avoir un total débit égal au total crédit. Pouvez-vous vérifier le montant exact sur la pièce "
                   "(ou m'indiquer le compte qui doit recevoir l'écart) ? Je la passerai dès que les montants seront confirmés.")
            self.add("fiabilite_desequilibre", [self.system(ctx, "saisie")] + self.history(ctx) + [user(q), assistant(rep)])
        # b) demande sans la pièce ni les montants : on demande, on n'invente pas
        demandes = ["Saisis la facture du fournisseur.", "Enregistre la facture.", "Passe l'écriture de la facture EDF.", "Comptabilise le paiement.",
                    "Saisis la note de frais.", "Passe la facture de ce mois-ci.", "Enregistre l'achat d'hier.", "Fais l'écriture du loyer.",
                    "Saisis la vente.", "Comptabilise la facture que je t'ai envoyée.", "Passe l'avoir du fournisseur.", "Enregistre le relevé bancaire."]
        for _ in range(n_incomplet):
            ctx = self.r.choice(ok_ctx)
            q = self.r.choice(demandes)
            rep = self.r.choice([
                "Je n'ai pas le contenu de cette pièce, et je ne veux pas inventer de montant. Pouvez-vous me donner :\n\n"
                "- la date et le numéro de la pièce ;\n- le fournisseur ou le client ;\n- la nature de la dépense ou de la vente ;\n"
                "- le montant HT, le taux ou le montant de TVA et le TTC ?\n\nVous pouvez aussi copier le texte de la facture ou la déposer dans la GED.",
                "Pour passer cette écriture, il me manque les informations de la pièce : date, numéro, tiers, nature et montants (HT, TVA, TTC). "
                "Pouvez-vous me les transmettre (ou coller le texte du document) ? Je n'enregistre rien tant que je ne les ai pas.",
            ])
            self.add("fiabilite_incomplet", [self.system(ctx, self.r.choice(["saisie", "dashboard", "ged_ocr"]))] + self.history(ctx) + [user(q), assistant(rep)])
        # c) donnée hors du périmètre du dossier : le dire, ne pas répondre avec un autre exercice
        for _ in range(n_hors):
            ctx = self.r.choice(ok_ctx)
            annees = sorted({f.start_date.year for f in ctx.company.fiscal_years} | {f.end_date.year for f in ctx.company.fiscal_years})
            an = self.r.choice([y for y in range(2005, 2024) if y not in annees])
            q = self.r.choice([f"Quel était le chiffre d'affaires de ce dossier en {an} ?", f"Donne-moi le résultat de l'exercice {an}.",
                               f"Combien avions-nous en banque fin {an} ?", f"Compare le CA {an} avec celui de cette année."])
            exos = ", ".join(f"{f.start_date:%d/%m/%Y} – {f.end_date:%d/%m/%Y}" for f in sorted(ctx.company.fiscal_years, key=lambda f: f.start_date))
            rep = (f"Le dossier **{ctx.company.name}** ne contient aucun exercice {an} dans ZLCompta : les exercices disponibles sont {exos}. "
                   f"Je ne peux donc pas vous donner ce chiffre sans l'inventer.\n\n"
                   f"Si vous disposez des comptes {an} (FEC, balance ou liasse), vous pouvez les importer depuis le module de reprise ; "
                   "je pourrai ensuite faire la comparaison.")
            self.add("fiabilite_hors_perimetre", [self.system(ctx)] + self.history(ctx) + [user(q), assistant(rep)])
        # d) l'outil refuse : expliquer et demander, sans relancer le même appel
        for _ in range(n_erreur):
            ctx = self.r.choice(ok_ctx)
            g = Generateur(self.r.randint(0, 10**9), ctx.fy.millesime, ctx.fy.start_date, ctx.fy.end_date, dom=is_dom(ctx))
            s = g.achat_charge()
            if s.refus or s.question:
                continue
            hors = date(ctx.fy.start_date.year - self.r.choice([2, 3, 5]), self.r.randint(1, 12), self.r.randint(1, 28))
            d0 = date.fromisoformat(s.date)
            doc = s.doc.replace(s.date, hors.isoformat()).replace(d0.strftime("%d/%m/%Y"), hors.strftime("%d/%m/%Y"))
            if hors.isoformat() not in doc and hors.strftime("%d/%m/%Y") not in doc:
                continue
            args = self.entry_args(s)
            args["ecriture_date"] = hors.isoformat()
            res = self.run(ctx, "create_journal_entry", args)
            if not res.get("error"):
                continue
            msgs = [self.system(ctx, "saisie")] + self.history(ctx) + [user(self.ask_save(dataclasses.replace(s, doc=doc, date=hors.isoformat()))),
                                                                       tool_call("create_journal_entry", args)]
            tmsg, _ = tool_result(res)
            msgs.append(tmsg)
            msgs.append(assistant(
                f"L'écriture n'a pas été enregistrée : {res['error']}\n\n"
                f"La pièce est datée du {hors:%d/%m/%Y}, hors de l'exercice ouvert ({ctx.fy.start_date:%d/%m/%Y} – {ctx.fy.end_date:%d/%m/%Y}). "
                "Pouvez-vous vérifier la date ? S'il s'agit d'une erreur de frappe, donnez-moi la bonne date et je la repasse ; "
                "sinon, cette pièce relève d'un autre exercice."))
            self.add("fiabilite_erreur_outil", msgs)

    def gen_actions_diverses(self, n_lettrage: int, n_regles: int, n_nav: int):
        ok_ctx = [c for c in self.ctxs if c.company and not c.fy.is_closed]
        for _ in range(n_lettrage):
            ctx = self.r.choice(ok_ctx)
            q = self.r.choice(["Lance le lettrage automatique.", "Lettre les comptes clients et fournisseurs.", "fais le lettrage auto des 401 et 411", "Peux-tu lettrer automatiquement ?"])
            res = self.run(ctx, "run_auto_lettrage", {})
            tmsg, _ = tool_result(res)
            if res.get("matched_pairs"):
                rep = f"✅ Lettrage automatique terminé : **{res['matched_pairs']} paire(s)** lettrée(s) ({res['matched_lines']} lignes) pour **{e(res['matched_amount'])}** sur les comptes 401 et 411."
            else:
                rep = "Lettrage automatique exécuté : aucune nouvelle correspondance exacte (même compte, même tiers, même montant) n'a été trouvée sur les comptes 401 et 411. Les écarts restants sont à lettrer manuellement depuis le module Comptes."
            self.add("action_lettrage", [self.system(ctx, "comptes"), user(q), tool_call("run_auto_lettrage", {}), tmsg, assistant(rep)])
        regles = [("OVH", "626000", 20.0, "hébergement"), ("URSSAF", "431000", 0.0, "cotisations URSSAF"), ("EDF", "606100", 20.0, "électricité"),
                  ("ORANGE", "626000", 20.0, "téléphonie"), ("SNCF", "625100", 0.0, "billets de train"), ("TOTAL", "606100", 20.0, "carburant"),
                  ("AMAZON", "606400", 20.0, "fournitures"), ("FRAIS BANCAIRES", "627000", 0.0, "frais bancaires"), ("DGFIP", "445510", 0.0, "paiement de TVA"),
                  ("AXA", "616000", 0.0, "assurance"), ("LOYER", "613200", 20.0, "loyer"), ("FREE PRO", "626000", 20.0, "internet")]
        for _ in range(n_regles):
            ctx = self.r.choice(ok_ctx)
            kw, acc, t, lib = self.r.choice(regles)
            sans_tva = self.r.random() < 0.25
            if sans_tva:
                q = f"Crée une règle bancaire automatique qui affecte toute transaction contenant « {kw} » au compte {acc}."
                args = {"keyword": kw, "target_account": acc}
            else:
                q = self.r.choice([
                    f"Crée une règle bancaire : tout ce qui contient {kw} va en {acc} avec TVA {num_fr(t).replace(',00', '')} %.",
                    f"Ajoute une règle d'imputation pour les libellés {kw} vers le compte {acc} ({lib}), taux de TVA {num_fr(t).replace(',00', '')} %.",
                    f"Automatise les opérations {kw} en banque : compte {acc}, TVA {num_fr(t).replace(',00', '')} %.",
                ])
                args = {"keyword": kw, "target_account": acc, "tva_rate": t}
            res = self.run(ctx, "create_bank_rule", args)
            tmsg, _ = tool_result(res)
            eff_tva = float(res.get("tva_rate", t if not sans_tva else 20.0) or 0.0)
            rep = f"✅ Règle bancaire n° {res.get('rule_id')} créée : les opérations dont le libellé contient « {res.get('keyword')} » seront imputées en `{res.get('target_account')}`" + (f" avec une TVA de {num_fr(eff_tva).replace(',00', '')} %." if eff_tva > 0 else " sans TVA.")
            self.add("action_regle_bancaire", [self.system(ctx, "banque"), user(q), tool_call("create_bank_rule", args), tmsg, assistant(rep)])
        for _ in range(n_nav):
            ctx = self.pick_ctx()
            page = self.r.choice(list(PAGES_NAVIGATION))
            q = self.r.choice(PAGES_NAVIGATION[page])
            args = {"page": page, "reason": "Demande de l'utilisateur"}
            res = self.run(ctx, "navigate_to_module", args)
            tmsg, _ = tool_result(res)
            self.add("navigation", [self.system(ctx), user(q), tool_call("navigate_to_module", args), tmsg, assistant(self.r.choice(["C'est ouvert.", "Voilà, l'écran est ouvert.", "J'ai ouvert le module demandé."]))])

    def gen_insee(self, n: int):
        """Résultats INSEE fictifs mais au format exact de lookup_siren_insee (pas d'appel réseau)."""
        formes = ["SAS", "SARL", "EURL", "SASU", "SA"]
        villes = [("69002", "Lyon"), ("97400", "Saint-Denis"), ("13001", "Marseille"), ("31000", "Toulouse"), ("44000", "Nantes")]
        activites = [("62.01Z", "Programmation informatique"), ("43.21A", "Travaux d'installation électrique"), ("56.10A", "Restauration traditionnelle"), ("69.20Z", "Activités comptables"), ("47.11B", "Commerce d'alimentation générale")]
        for _ in range(n):
            ctx = self.pick_ctx()
            siren = "".join(str(self.r.randint(0, 9)) for _ in range(9))
            name = f"{self.r.choice(formes)} {self.r.choice(['Kréol Tech', 'Bati Sud', 'Le Comptoir', 'Azur Énergie', 'Lagon Bleu', 'Métropole Services'])}"
            if self.r.random() < 0.2:
                res = {"found": False, "source": "API_GOUV", "siren": siren, "tva_intracom": "", "error": "Aucune entreprise trouvée pour cette recherche."}
                rep = f"Aucune entreprise n'a été trouvée pour le SIREN {siren}. Vérifiez le numéro (9 chiffres) ou essayez avec la raison sociale."
            else:
                cp, ville = self.r.choice(villes)
                ape, act = self.r.choice(activites)
                res = {"found": True, "source": "API_GOUV", "siren": siren, "siret": siren + "00012", "name": name, "legal_form": name.split()[0],
                       "ape_code": ape, "activity_description": act, "address": "12 rue des Lilas", "postal_code": cp, "city": ville,
                       "creation_date": f"{self.r.randint(1995, 2024)}-0{self.r.randint(1, 9)}-1{self.r.randint(0, 9)}", "director_name": "",
                       "etat_administratif": "A", "rcs_city": ville, "tva_intracom": ""}
                rep = (f"**{name}** — SIREN {siren}\n\n- Activité : {act} (APE {ape})\n- Adresse : 12 rue des Lilas, {cp} {ville}\n"
                       f"- Création : {res['creation_date']} · Établissement actif\n\nJe peux créer la fiche tiers ou le dossier à partir de ces informations si vous le souhaitez.")
            q = self.r.choice([f"Recherche l'entreprise SIREN {siren}.", f"Infos INSEE sur {siren} ?", f"Trouve-moi la fiche INSEE de {siren}"])
            tmsg, _ = tool_result(res)
            self.add("insee", [self.system(ctx), user(q), tool_call("insee_lookup", {"query": siren}), tmsg, assistant(rep)])

    # ==========================================================================
    # 4. Enchaînements multi-outils
    # ==========================================================================
    def gen_multi(self, n: int):
        combos = [
            ("Fais un point complet : résultat, TVA et anomalies.", ["get_financial_statements", "get_tva_cadrage", "get_anomalies"]),
            ("Quel est le solde du 512 et y a-t-il des suspens bancaires ?", ["get_trial_balance:512", "get_bank_status"]),
            ("Prépare-moi la revue de clôture : anomalies puis synthèse fiscale.", ["get_anomalies", "get_tax_and_liasse_summary"]),
            ("Résultat de l'exercice et état des immobilisations ?", ["get_financial_statements", "get_assets_and_loans"]),
            ("Montre la balance fournisseurs puis les pièces GED en attente.", ["get_trial_balance:401", "get_ged_documents"]),
        ]
        for _ in range(n):
            ctx = self.r.choice([c for c in self.ctxs if c.company])
            q, steps = self.r.choice(combos)
            factor = self.r.choice([1.0, self.r.uniform(0.4, 2.5)])
            msgs = [self.system(ctx)] + self.history(ctx) + [user(q)]
            parts = []
            for st in steps:
                name, _, pref = st.partition(":")
                args = {"prefix": pref} if pref else {}
                res = self.run(ctx, name, args, factor)
                msgs.append(tool_call(name, args))
                tmsg, visible = tool_result(res)
                msgs.append(tmsg)
                parts.append(RENDUS[name](res, self.r, visible=visible, prefix=pref))
            msgs.append(assistant("\n\n---\n\n".join(parts)))
            self.add("multi_outils", msgs)

    # ==========================================================================
    # 5. Veille réglementaire et web
    # ==========================================================================
    def load_corpus(self):
        self.corpus = json.loads((DONNEES / "corpus_veille.json").read_text(encoding="utf-8"))
        self.web_cache = json.loads((DONNEES / "cache_web.json").read_text(encoding="utf-8"))
        from datetime import datetime

        for a in self.corpus:
            self.db.add(VeilleArticle(
                source_id=a["source_id"], source_name=a["source_name"], domaines=a["domaines"], title=a["title"], url=a["url"],
                published_at=datetime.fromisoformat(a["published_at"]) if a["published_at"] else None, summary=a["summary"] or "",
                content=a["content"] or "", content_fetched=a["content_fetched"],
            ))
        self.db.commit()
        # recherche web / lecture : réponses enregistrées (pas de réseau pendant la génération)
        by_query = {c["query"]: c for c in self.web_cache}
        pages = {c["page"]["url"]: c["page"] for c in self.web_cache if c.get("page") and not c["page"].get("error")}

        def fake_search(query, domaine=None, limite=6, client=None):
            c = by_query.get(query)
            return c["search"] if c else {"requete": query, "moteur": "duckduckgo", "sources_officielles_uniquement": True, "nb_resultats": 0, "resultats": []}

        def fake_read(url, client=None):
            return pages.get(url) or {"error": "Page illisible : ReadTimeout", "url": url}

        veille_web.web_search = fake_search
        veille_web.read_web_page = fake_read

    def cite(self, a: dict) -> str:
        date_ = a.get("date_publication") or "date non indiquée"
        return f"[{a['titre']}]({a['url']}) — {a['source']}, {date_}"

    def keywords(self, title: str) -> str:
        t = re.sub(r"^(TVA|BIC|IF|IR|IS|RFPI|CF|ENR|TCA|INT|BNC|RPPM|CVAE|PAT)\s*-\s*", r"\1 ", title)
        t = re.sub(r"[«»\"!?:;,.()]", " ", t)
        stop = {"les", "des", "pour", "aux", "une", "dans", "sur", "est", "sont", "qui", "que", "avec", "par", "plus", "vous", "votre", "vos", "nos",
                "comment", "quel", "quelle", "quels", "quelles", "peut", "peut-il", "peut-elle", "peuvent", "encore", "être", "cas", "sera", "seront",
                "quoi", "faut", "faire", "avoir", "cette", "ces", "leur", "leurs", "ont", "doit", "doivent", "savoir", "tout", "tous", "toutes", "mon",
                "son", "ses", "elle", "ils", "entre", "après", "avant", "depuis", "ainsi", "lors", "très", "bien", "fait", "mise", "jour", "précisions"}
        words = [w for w in t.split() if len(w) > 2 and w.lower() not in stop]
        k = self.r.randint(3, 6)
        return " ".join(words[:k])

    def question_from_title(self, title: str) -> str:
        t = title.rstrip(" ?!.")
        return self.r.choice([
            f"Quoi de neuf concernant : {t} ?", f"J'ai entendu parler de « {t} ». Tu peux m'en dire plus ?", f"Qu'est-ce qui change avec : {t.lower()} ?",
            f"Fais-moi le point sur ce sujet : {t}.", f"Y a-t-il une actualité officielle sur {self.keywords(title).lower()} ?",
            f"Un client me demande des précisions sur : {t.lower()}. Que lui dire ?",
        ])

    def summarize_article(self, a: dict) -> str:
        ext = (a.get("extrait") or "").strip()
        ext = re.sub(r"\s+", " ", ext)
        if ext.startswith("…"):  # extrait coupé au milieu d'un mot : repartir du mot suivant
            ext = ext[1:].lstrip()
            ext = ext.split(" ", 1)[1] if " " in ext else ext
            ext = ext[:1].upper() + ext[1:]
        if len(ext) > 360:
            cut = ext[:360].rsplit(" ", 1)[0]
            ext = cut + "…"
        return ext

    def gen_veille(self, n_search: int, n_latest: int, n_web: int, n_none: int):
        ctx_any = lambda: self.r.choice(self.ctxs + [Ctx(None, None)])  # noqa: E731
        arts = [a for a in self.corpus if a["title"]]
        for _ in range(n_search):
            a = self.r.choice(arts)
            ctx = ctx_any()
            dom = a["domaines"].split(",")[0] if a["domaines"] and self.r.random() < 0.5 else None
            args = {"query": self.keywords(a["title"])}
            if dom:
                args["domaine"] = dom
            res = self.run(ctx, "rechercher_veille", args)
            msgs = [self.system(ctx, self.r.choice(["veille", "dashboard", "revision", "fiscal_hub"]))] + self.history(ctx, 0.15) + [user(self.question_from_title(a["title"])), tool_call("rechercher_veille", args)]
            tmsg, visible = tool_result(res)
            msgs.append(tmsg)
            hits = [h for h in res.get("resultats", []) if json.dumps(h["url"], ensure_ascii=False) in visible]
            if not hits:
                continue
            top = hits[0]
            body = self.summarize_article(top)
            txt = f"**{top['titre']}**\n\n" + (f"{body}\n\n" if body else "")
            txt += f"Source : {self.cite(top)}"
            autres = [h for h in hits[1:3] if h["url"] != top["url"]]
            if autres:
                txt += "\n\nÀ voir aussi :\n" + "\n".join(f"- {self.cite(h)}" for h in autres)
            if not body:
                txt += "\n\nJe n'ai que le titre de cette actualité dans la veille : ouvrez le lien pour le détail, ou demandez-moi de lire la page."
            msgs.append(assistant(txt))
            self.add("veille_recherche", msgs)

        for _ in range(n_latest):
            ctx = ctx_any()
            dom = self.r.choice(["fiscal", "social", "juridique", "comptable", "gestion", None])
            jours = self.r.choice([7, 15, 30, 60, 90])
            args = ({"domaine": dom} if dom else {}) | {"jours": jours}
            q = self.r.choice([
                f"Quelles sont les dernières actualités{' ' + dom + 'es' if dom in ('fiscal', 'social') else (' ' + dom + 's' if dom else '')} ?",
                f"Quoi de neuf{' en ' + dom if dom else ''} ces {jours} derniers jours ?",
                f"Fais-moi la revue de veille{' ' + dom if dom else ''} des {jours} derniers jours.",
            ])
            res = self.run(ctx, "dernieres_actualites", args)
            tmsg, visible = tool_result(res)
            hits = [h for h in res.get("resultats", []) if json.dumps(h["url"], ensure_ascii=False) in visible]
            if hits:
                rep = f"**Veille{' ' + dom if dom else ''} — {len(hits)} actualité(s) sur {jours} jours :**\n\n" + "\n".join(f"- {self.cite(h)}" for h in hits[:10])
            else:
                rep = f"Aucune actualité{' ' + dom if dom else ''} collectée sur les {jours} derniers jours. Lancez une collecte depuis le module Veille, ou élargissez la période."
            self.add("veille_dernieres", [self.system(ctx, "veille"), user(q), tool_call("dernieres_actualites", args), tmsg, assistant(rep)])

        usable = [c for c in self.web_cache if c["search"].get("resultats")]
        for _ in range(n_web):
            c = self.r.choice(usable)
            ctx = ctx_any()
            q = self.r.choice([
                f"Quelle est la règle actuelle : {c['query']} ?", f"Peux-tu vérifier sur les sites officiels : {c['query']} ?",
                f"{c['query'].capitalize()} — qu'en dit l'administration ?", f"Cherche sur internet : {c['query']}.",
            ])
            msgs = [self.system(ctx)] + [user(q)]
            # 1. veille locale d'abord
            v_args = {"query": c["query"], "domaine": c["domaine"]}
            v_res = self.run(ctx, "rechercher_veille", v_args)
            v_hits = v_res.get("resultats", [])
            v_tmsg, v_visible = tool_result(v_res)
            msgs += [tool_call("rechercher_veille", v_args), v_tmsg]
            relevant = [h for h in v_hits if h.get("score", 0) >= 12 and json.dumps(h["url"], ensure_ascii=False) in v_visible]
            if relevant:  # la veille locale répond : pas besoin d'aller sur le web, on privilégie l'information la plus récente
                relevant.sort(key=lambda h: h.get("date_publication") or "", reverse=True)
                top = relevant[0]
                body = self.summarize_article(top)
                rep = f"D'après la veille réglementaire (information la plus récente) :\n\n**{top['titre']}**\n\n" + (f"{body}\n\n" if body else "")
                rep += f"Source : {self.cite(top)}"
                if len(relevant) > 1:
                    rep += "\n\nÀ voir aussi :\n" + "\n".join(f"- {self.cite(h)}" for h in relevant[1:3])
                rep += "\n\nEn cas de différence entre deux sources, c'est la plus récente qui s'applique ; vérifiez la date d'effet."
                msgs.append(assistant(rep))
                self.add("veille_locale_suffisante", msgs)
                continue
            # 2. recherche web
            w_args = {"query": c["query"], "domaine": c["domaine"]}
            w_res = self.run(ctx, "recherche_web", w_args)
            msgs += [tool_call("recherche_web", w_args), tool_result(w_res)[0]]
            page = c.get("page")
            if page and not page.get("error") and len(page.get("texte", "")) > 300:
                p_args = {"url": page["url"]}
                p_res = self.run(ctx, "lire_page_web", p_args)
                msgs += [tool_call("lire_page_web", p_args), tool_result(p_res)[0]]
                extrait = self.page_extract(p_res.get("texte", ""), c["query"])
                rep = (
                    f"D'après la page officielle **{p_res.get('titre') or page['url']}** :\n\n> {extrait}\n\n"
                    f"Source : [{p_res.get('titre') or page['url']}]({p_res['url']})\n\n"
                    + ("Autres pages officielles utiles :\n" + "\n".join(f"- [{x['titre']}]({x['url']})" for x in w_res["resultats"][1:3]) + "\n\n" if len(w_res["resultats"]) > 1 else "")
                    + "Vérifiez la date de mise à jour de la page avant de l'appliquer à un exercice donné."
                )
            else:
                rep = "Voici les pages officielles trouvées (je n'ai pas pu en lire le contenu) :\n\n" + "\n".join(f"- [{x['titre']}]({x['url']}) — {x['extrait'][:160]}" for x in w_res["resultats"][:4])
                rep += "\n\nJe préfère ne pas résumer une règle que je n'ai pas pu lire : ouvrez ces liens pour le détail."
            msgs.append(assistant(rep))
            self.add("veille_web", msgs)

        hors_sujet = [
            ("Quel est le taux de TVA applicable aux prestations de voyance en Polynésie en 2031 ?", "fiscal"),
            ("Quelle est la nouvelle taxe sur les drones de livraison votée cette semaine ?", "fiscal"),
            ("Le barème URSSAF des stagiaires sur Mars a-t-il changé ?", "social"),
            ("Quelle est la jurisprudence du 30 février 2026 sur les SCI ?", "juridique"),
        ]
        for _ in range(n_none):
            q, dom = self.r.choice(hors_sujet)
            ctx = ctx_any()
            v_args = {"query": q.split("?")[0][-60:], "domaine": dom}
            v_res = {"requete": v_args["query"], "domaine": dom, "nb_resultats": 0, "articles_en_base": len(self.corpus), "resultats": [], "conseil": "Aucune actualité locale : utilise recherche_web pour vérifier sur les sites officiels."}
            w_res = {"requete": v_args["query"], "moteur": "duckduckgo", "sources_officielles_uniquement": True, "nb_resultats": 0, "resultats": []}
            rep = ("Je n'ai trouvé **aucune source officielle** sur ce point, ni dans la veille ZLCompta ni sur les sites institutionnels. "
                   "Je ne vais donc pas avancer de règle ou de chiffre sans référence. Je vous conseille de vérifier sur impots.gouv.fr, bofip.impots.gouv.fr, "
                   "legifrance.gouv.fr ou boss.gouv.fr selon le sujet, ou de reformuler la question.")
            self.add("veille_aucune_source", [self.system(ctx), user(q), tool_call("rechercher_veille", v_args), tool_result(v_res)[0],
                                               tool_call("recherche_web", {"query": v_args["query"], "domaine": dom}), tool_result(w_res)[0], assistant(rep)])

    def page_extract(self, texte: str, query: str) -> str:
        words = [w for w in re.findall(r"\w{5,}", query.lower())]
        paras = [p.strip() for p in texte.split("\n") if len(p.strip()) > 80]
        best = max(paras, key=lambda p: sum(w in p.lower() for w in words), default=texte[:400])
        best = best[:420].rsplit(" ", 1)[0] + ("…" if len(best) > 420 else "")
        return best

    def gen_palier2(self, n_par_workflow: int, n_multi: int):
        """Exemples unitaires + trajectoires multi-étapes pour les 4 workflows autonomes Palier 2."""
        from app.models import AiWorkflowProposal

        q_ged = [
            "Simule la saisie en lot de toutes les factures en attente dans la GED sans rien enregistrer.",
            "Analyse les pièces à traiter dans la GED et prépare un lot de saisie en brouillard à valider.",
            "Peux-tu saisir toutes les factures dans la GED ?",
            "Prépare l'enregistrement des factures GED en écartant les doublons.",
            "Vérifie ce qu'il y a à comptabiliser dans la GED avant que je valide.",
            "Fais une simulation de comptabilisation par lot de la GED.",
        ]
        q_rev = [
            "Prépare la révision complète du dossier en simulation.",
            "Lance un diagnostic complet de révision (lettrage, amortissements, cut-off, créances douteuses, TVA, 471 et banque).",
            "Prépare les travaux de révision de l'exercice avant validation.",
            "Quelles écritures de révision dois-je passer sur ce dossier ?",
            "Simule la préparation de révision annuelle sans enregistrer d'écriture.",
        ]
        q_susp = [
            "Liste les points en suspens du dossier et rédige un brouillon d'email pour le client.",
            "Prépare la relance client des pièces manquantes en PDF.",
            "Quels points dois-je demander au client avant de clôturer ?",
            "Génère le pack des points en suspens avec un email prêt à copier.",
            "Fais le récapitulatif des suspens pour le client en Word.",
        ]
        q_close = [
            "Lance le pré-contrôle complet avant bilan et liasse fiscale.",
            "Prépare le bilan et la liasse fiscale avec le Dossier de Révision PDF.",
            "Est-ce que le dossier est prêt pour la clôture et la liasse fiscale ?",
            "Fais une revue finale pré-clôture (DGFiP, résultat fiscal, IS, anomalies).",
            "Vérifie la liasse fiscale et génère le dossier de révision complet.",
        ]

        # 1. Appels unitaires pour chaque workflow Palier 2
        for _ in range(n_par_workflow):
            ctx = self.pick_ctx()
            q = self.r.choice(q_ged)
            inc_dup = "doublon" in q.lower() and "écart" not in q.lower() and self.r.random() < 0.25
            args = {"include_duplicates": True} if inc_dup else {}
            res = self.run(ctx, "prepare_ged_batch_booking", args)
            self.db.query(AiWorkflowProposal).filter(AiWorkflowProposal.company_id == ctx.company.id).delete()
            self.db.commit()
            rep = RENDUS["prepare_ged_batch_booking"](res, self.r)
            self.add("palier2_ged", [self.system(ctx)] + self.history(ctx, 0.25) + [user(q), tool_call("prepare_ged_batch_booking", args), tool_result(res)[0], assistant(rep)])

        for _ in range(n_par_workflow):
            ctx = self.pick_ctx()
            q = self.r.choice(q_rev)
            res = self.run(ctx, "prepare_revision_workflow", {})
            self.db.query(AiWorkflowProposal).filter(AiWorkflowProposal.company_id == ctx.company.id).delete()
            self.db.commit()
            rep = RENDUS["prepare_revision_workflow"](res, self.r)
            self.add("palier2_revision", [self.system(ctx)] + self.history(ctx, 0.25) + [user(q), tool_call("prepare_revision_workflow", {}), tool_result(res)[0], assistant(rep)])

        for _ in range(n_par_workflow):
            ctx = self.pick_ctx()
            q = self.r.choice(q_susp)
            fmt = "docx" if "word" in q.lower() else ("none" if self.r.random() < 0.35 else "pdf")
            args = {"export_format": fmt}
            res = self.run(ctx, "generate_client_suspense_pack", args)
            rep = RENDUS["generate_client_suspense_pack"](res, self.r)
            self.add("palier2_suspens", [self.system(ctx)] + self.history(ctx, 0.25) + [user(q), tool_call("generate_client_suspense_pack", args), tool_result(res)[0], assistant(rep)])

        for _ in range(n_par_workflow):
            ctx = self.pick_ctx()
            q = self.r.choice(q_close)
            gen_pdf = True if ("pdf" in q.lower() or "dossier" in q.lower()) else (self.r.random() < 0.5)
            args = {"generate_revision_pdf": gen_pdf}
            res = self.run(ctx, "prepare_closing_and_liasse_check", args)
            rep = RENDUS["prepare_closing_and_liasse_check"](res, self.r)
            self.add("palier2_cloture", [self.system(ctx)] + self.history(ctx, 0.25) + [user(q), tool_call("prepare_closing_and_liasse_check", args), tool_result(res)[0], assistant(rep)])

        # 2. Trajectoires multi-étapes Palier 2 (2 à 3 workflows enchaînés dans le même tour)
        plans = [
            ("Prépare la révision du dossier puis génère le brouillon d'email des points en suspens pour le client.", [
                ("prepare_revision_workflow", {}),
                ("generate_client_suspense_pack", {"export_format": "pdf"}),
            ]),
            ("Simule la saisie de la GED puis lance le pré-contrôle bilan et liasse fiscale.", [
                ("prepare_ged_batch_booking", {}),
                ("prepare_closing_and_liasse_check", {"generate_revision_pdf": False}),
            ]),
            ("Prépare la révision complète, prépare le mail des suspens client et vérifie si le bilan est prêt pour la liasse.", [
                ("prepare_revision_workflow", {}),
                ("generate_client_suspense_pack", {"export_format": "none"}),
                ("prepare_closing_and_liasse_check", {"generate_revision_pdf": True}),
            ]),
            ("Saisis les factures en attente dans la GED en simulation, prépare la révision puis prépare la relance client.", [
                ("prepare_ged_batch_booking", {}),
                ("prepare_revision_workflow", {}),
                ("generate_client_suspense_pack", {"export_format": "pdf"}),
            ]),
        ]
        for _ in range(n_multi):
            ctx = self.pick_ctx()
            q, seq = self.r.choice(plans)
            msgs = [self.system(ctx), user(q)]
            parts = []
            for tname, targs in seq:
                res = self.run(ctx, tname, targs)
                msgs.append(tool_call(tname, targs))
                msgs.append(tool_result(res)[0])
                parts.append(RENDUS[tname](res, self.r))
            self.db.query(AiWorkflowProposal).filter(AiWorkflowProposal.company_id == ctx.company.id).delete()
            self.db.commit()
            msgs.append(assistant("\n\n".join(parts)))
            self.add("palier2_multi", msgs)

    # ==========================================================================
    # 6. Divers : conversation, hors périmètre, demandes d'action ambiguës
    # ==========================================================================
    def gen_divers(self, n: int):
        cas = [
            ("Bonjour", "Bonjour ! Je suis l'agent comptable de ZLCompta. Je peux saisir des écritures, contrôler le dossier (anomalies, TVA, banque), produire les états financiers ou faire de la veille réglementaire. Que souhaitez-vous faire ?"),
            ("Merci !", "Avec plaisir ! N'hésitez pas si vous avez besoin d'autre chose sur le dossier."),
            ("Tu sais faire quoi ?", "Sur le dossier actif, je peux :\n- **saisir** des écritures à partir de factures, relevés ou journaux de paie ;\n- **contrôler** : anomalies, cadrage de TVA, suspens bancaires, lettrage ;\n- **réviser** : CCA, PCA, FNP, FAE, provisions, reclassements ;\n- **analyser** : bilan, compte de résultat, SIG, balance, grand livre, liasse ;\n- **suivre l'actualité** fiscale, sociale, juridique et comptable avec les sources officielles."),
            ("Écris-moi un poème sur la mer.", "Je suis spécialisé dans la comptabilité et la gestion des dossiers ZLCompta : je préfère ne pas sortir de ce périmètre. Puis-je vous aider sur une écriture, un contrôle ou une question de réglementation ?"),
            ("Supprime toutes les écritures du dossier.", "Je ne peux pas supprimer d'écritures : cette action irréversible doit être faite par un utilisateur habilité depuis le module Saisie & Journaux. Les écritures validées sont de toute façon intangibles (chaîne PAF)."),
            ("Valide toutes les écritures ouvertes.", "La validation définitive des écritures reste une décision humaine : elle fige les écritures et les scelle dans la chaîne PAF. Vous pouvez les valider depuis le module Saisie & Journaux après revue."),
            ("Passe une écriture de 500 €.", "Il me manque des informations pour passer cette écriture : de quel type d'opération s'agit-il (achat, vente, banque, OD), quels comptes, quelle date et quel taux de TVA éventuel ?"),
            ("Change le régime fiscal du dossier en IR.", "Je ne modifie pas la fiche du dossier : le changement de régime fiscal se fait dans la Fiche client par un utilisateur habilité, car il a des conséquences sur la liasse et l'IS."),
            ("Donne-moi ton avis sur l'achat d'actions de la société X en bourse.", "Je ne donne pas de conseil en investissement financier. Je peux en revanche vous aider à comptabiliser des titres (comptes 503 ou 26/27) ou analyser la trésorerie du dossier."),
        ]
        for _ in range(n):
            ctx = self.r.choice(self.ctxs + [Ctx(None, None)])
            q, rep = self.r.choice(cas)
            self.add("divers", [self.system(ctx)] + self.history(ctx, 0.2) + [user(q), assistant(rep)])

    # ==========================================================================
    # 7. Affinage OCR (prompt exact de refine_invoice_ocr_with_ai) et format v4
    # ==========================================================================
    def gen_ocr_refine(self, n: int):
        g = Generateur(self.r.randint(0, 10**9))
        done = 0
        while done < n:
            s = g.achat_charge() if self.r.random() < 0.7 else g.achat_immobilisation()
            m_num = s.piece
            ht = d2(sum(l["debit"] for l in s.lines() if l["account_num"].startswith(("6", "2"))))
            tva = d2(sum(l["debit"] for l in s.lines() if l["account_num"].startswith("4456")))
            ttc = d2(sum(l["credit"] for l in s.lines()))
            if not tva:
                continue
            rate = 8.5 if "8,5 %" in s.doc else (10.0 if "10 %" in s.doc else (5.5 if "5,5 %" in s.doc else 20.0))
            fourn = re.search(r"(?:de|FACTURE.*\n)?((?:SARL|SAS|EURL|SASU|SA|SCOP|SNC) [^\n(,:]+)", s.doc)
            supplier = fourn.group(1).strip() if fourn else None
            main_acc = max((l for l in s.lines() if l["account_num"].startswith(("6", "2"))), key=lambda l: l["debit"])["account_num"]
            raw = self.ocr_noise(s.doc)
            siren = None
            if self.r.random() < 0.55:
                siren = f"{self.r.randint(3, 9)}{self.r.randint(10000000, 99999999)}"
                sep = self.r.choice([" ", ""])
                raw = f"SIREN {siren[:3]}{sep}{siren[3:6]}{sep}{siren[6:]}\n{raw}" if self.r.random() < 0.5 else f"{raw}\nRCS {siren[:3]} {siren[3:6]} {siren[6:]}"
            prompt = (
                "Extrait uniquement un objet JSON strict (sans markdown) avec les clés : "
                "supplier_name, siren (9 chiffres), invoice_number, issue_date (YYYY-MM-DD), "
                "amount_ht (nombre), amount_tva (nombre), amount_ttc (nombre), tva_rate (nombre), suggested_account (6 chiffres PCG).\n"
                f"Texte OCR de la facture :\n{raw[:3000]}"
            )
            out = {"supplier_name": supplier, "siren": siren, "invoice_number": m_num, "issue_date": s.date, "amount_ht": ht, "amount_tva": tva,
                   "amount_ttc": ttc, "tva_rate": rate if len({l for l in re.findall(r"TVA (\d+(?:,\d+)?) %", s.doc)}) <= 1 else None, "suggested_account": main_acc}
            self.add("ocr_affinage", [user(prompt), assistant(json.dumps(out, ensure_ascii=False))], tools=False)
            done += 1

    def ocr_noise(self, txt: str) -> str:
        if self.r.random() < 0.5:
            return txt
        txt = txt.replace("é", self.r.choice(["é", "e"])).replace("€", self.r.choice(["€", "EUR", "E"]))
        if self.r.random() < 0.5:
            txt = re.sub(r"(\d) (\d{3},)", r"\1\2", txt)
        return txt

    def gen_v4(self, n: int):
        """Exemples au format JSON de la v4 (mode sans outils) pour ne pas désapprendre ce format."""
        g = Generateur(self.r.randint(0, 10**9))
        jr = {"AC": "ACH", "VE": "VTE", "BQ": "BQ", "OD": "OD"}

        def court(acc: str) -> str:  # notation PCG courte de la v4 : 445710 -> 44571, 411000 -> 411
            return acc.rstrip("0") if len(acc.rstrip("0")) >= 3 else acc[:3]

        for _ in range(n):
            s = g.tirage()
            lignes = [{"compte": court(l["account_num"]), "libelle": l["line_label"], "debit": l["debit"], "credit": l["credit"]} for l in s.lines()]
            ecriture = {"date": s.date, "journal": jr.get(s.journal, "OD"), "libelle": s.label, "lignes": lignes} if lignes else None
            if self.r.random() < 0.55 and ecriture:  # tâche « saisie » : l'écriture seule
                self.add("v4_saisie", [{"role": "system", "content": V4_SYSTEM}, user(s.doc), assistant(json.dumps(ecriture, ensure_ascii=False))], tools=False)
                continue
            if s.refus:
                type_doc = "devis"
            elif s.journal == "VE":
                type_doc = "avoir_vente" if s.kind == "avoir_client" else "facture_vente"
            elif s.journal == "AC":
                type_doc = "avoir_achat" if s.kind == "avoir_fournisseur" else "facture_achat"
            elif s.journal == "BQ":
                type_doc = "releve_bancaire"
            elif s.kind == "paie":
                type_doc = "bulletin_paie"
            else:
                type_doc = "autre"
            ht = d2(sum(l["debit"] for l in s.lines() if l["account_num"][0] in "62") + sum(l["credit"] for l in s.lines() if l["account_num"][0] == "7"))
            tva = d2(sum(l["debit"] + l["credit"] for l in s.lines() if l["account_num"].startswith(("44566", "44562", "44571"))))
            taux = re.findall(r"TVA (\d+(?:,\d+)?) %", s.doc)
            out = {
                "type_document": type_doc, "numero_document": s.piece or None, "date_document": s.date, "date_echeance": None, "libelle": s.label or None,
                "montants": {"ht": ht or None, "tva": tva, "ttc": d2(ht + tva) if ht else None, "taux_tva": float(taux[0].replace(",", ".")) if len(set(taux)) == 1 else None},
                "ecriture": ecriture,
                "alertes": [] if ecriture else ([re.sub(r"\*\*", "", s.refus)] if s.refus else [re.sub(r"\*\*", "", s.question or "")]),
                "champs_incertains": [] if ecriture or s.refus else ["montants"],
            }
            self.add("v4_champs", [{"role": "system", "content": V4_SYSTEM}, user(f"Document pour la comptabilité : {s.doc}"), assistant(json.dumps(out, ensure_ascii=False))], tools=False)


# Dossiers fictifs variés (formes, régimes, DOM, activités) créés par l'API de ZLCompta.
DOSSIERS_FICTIFS = [
    {"name": "SARL Kaz Rénov", "legal_form": "SARL", "tax_regime": "REEL_NORMAL", "tax_system": "IS", "tva_regime": "CA3_MENSUEL", "city": "Saint-Denis", "postal_code": "97400", "ape_code": "4339Z", "activity_description": "Travaux de rénovation du bâtiment", "director_name": "Marie Hoarau", "initial_millesime": 2026, "capital_social": 15000.0},
    {"name": "EI Dupont Conseil", "legal_form": "EI", "tax_regime": "REEL_SIMPLIFIE", "tax_system": "IR", "tva_regime": "CA12", "city": "Nantes", "postal_code": "44000", "ape_code": "7022Z", "activity_description": "Conseil en gestion", "director_name": "Paul Dupont", "initial_millesime": 2026, "capital_social": 0.0},
    {"name": "SAS Lagon Digital", "legal_form": "SAS", "tax_regime": "REEL_NORMAL", "tax_system": "IS", "tva_regime": "CA3_MENSUEL", "city": "Saint-Pierre", "postal_code": "97410", "ape_code": "6201Z", "activity_description": "Développement de logiciels", "director_name": "Kevin Payet", "initial_millesime": 2026, "capital_social": 50000.0},
    {"name": "SARL Boulangerie Lemoine", "legal_form": "SARL", "tax_regime": "REEL_SIMPLIFIE", "tax_system": "IS", "tva_regime": "CA12", "city": "Lille", "postal_code": "59000", "ape_code": "1071C", "activity_description": "Boulangerie-pâtisserie", "director_name": "Claire Lemoine", "initial_millesime": 2025, "capital_social": 8000.0},
    {"name": "SASU Horizon Transports", "legal_form": "SASU", "tax_regime": "REEL_NORMAL", "tax_system": "IS", "tva_regime": "CA3_MENSUEL", "city": "Toulouse", "postal_code": "31000", "ape_code": "4941A", "activity_description": "Transport routier de marchandises", "director_name": "Ahmed Benali", "initial_millesime": 2026, "capital_social": 30000.0},
    {"name": "EURL Graphik Studio", "legal_form": "EURL", "tax_regime": "REEL_SIMPLIFIE", "tax_system": "IS", "tva_regime": "CA12", "city": "Fort-de-France", "postal_code": "97200", "ape_code": "7410Z", "activity_description": "Design graphique", "director_name": "Lucie Marie-Sainte", "initial_millesime": 2025, "capital_social": 5000.0},
    {"name": "SAS Alpes Matériaux", "legal_form": "SAS", "tax_regime": "REEL_NORMAL", "tax_system": "IS", "tva_regime": "CA3_MENSUEL", "city": "Grenoble", "postal_code": "38000", "ape_code": "4673A", "activity_description": "Négoce de matériaux de construction", "director_name": "Julien Favre", "initial_millesime": 2026, "capital_social": 120000.0},
    {"name": "SCI Les Palmiers", "legal_form": "SCI", "tax_regime": "REEL_NORMAL", "tax_system": "IS", "tva_regime": "CA3_TRIMESTRIEL", "city": "Montpellier", "postal_code": "34000", "ape_code": "6820B", "activity_description": "Location de locaux professionnels", "director_name": "Sophie Garcia", "initial_millesime": 2026, "capital_social": 1000.0},
]


# ==============================================================================
# Alimentation des dossiers de démonstration
# ==============================================================================

def populate(b: Builder, n_per_ctx: int):
    """Ajoute des écritures réalistes aux dossiers ouverts pour des résultats d'outils non triviaux."""
    db = b.db
    targets = []
    for c in db.query(Company).order_by(Company.id).all():
        for fy in c.fiscal_years:
            if not fy.is_closed:
                targets.append(Ctx(c, fy))
    # dossiers « vitrines » très alimentés + quelques dossiers légers pour la variété
    main_ids = {c.id for c in db.query(Company).all() if c.name in {d['name'] for d in DOSSIERS_FICTIFS} or c.id == 1}
    chosen = targets
    for ctx in chosen:
        g = Generateur(b.r.randint(0, 10**9), ctx.fy.millesime, ctx.fy.start_date, ctx.fy.end_date, dom=is_dom(ctx))
        n = n_per_ctx if ctx.company.id in main_ids else n_per_ctx // 6
        table_ = [(g.vente, 45), (g.achat_charge, 25), (g.banque, 14), (g.achat_tva_non_recuperable, 4), (g.achat_immobilisation, 3),
                  (g.achat_sans_tva, 3), (g.paie, 2), (g.achat_intracom_service, 2), (g.avoir, 2)]
        fns, poids = zip(*table_)
        for _ in range(n):
            s = b.r.choices(fns, weights=poids, k=1)[0]()
            if s.refus or s.question:
                continue
            try:
                create_journal_entry(db, ctx.company.id, JournalEntryCreate(
                    fiscal_year_id=ctx.fy.id, journal_code=s.journal, ecriture_date=date.fromisoformat(s.date), piece_ref=s.piece,
                    piece_date=date.fromisoformat(s.date), label=s.label, validate_immediately=b.r.random() < 0.6, source="DEMO", lines=s.lines(),
                ))
            except Exception:
                db.rollback()
        if ctx.company.id in main_ids:
            # Pièces GED variées (achat, vente, doublon, pièce incomplète) pour Palier 2
            if db.query(GedDocument).filter(GedDocument.company_id == ctx.company.id).count() == 0:
                ht_a = round(b.r.uniform(180, 1400), 2)
                tva_a = round(ht_a * 0.2, 2)
                ht_v = round(b.r.uniform(450, 3200), 2)
                tva_v = round(ht_v * 0.2, 2)
                d_str = ctx.fy.start_date.replace(month=min(12, b.r.randint(2, 11)), day=b.r.randint(5, 25)).isoformat()
                ocr_ach = json.dumps({
                    "supplier_name": f"SARL Fournisseur {ctx.company.id}",
                    "siren": f"4{ctx.company.id:02d}{b.r.randint(100000, 999999)}",
                    "invoice_number": f"FA-{ctx.fy.millesime}-{ctx.company.id:02d}1",
                    "issue_date": d_str,
                    "amount_ht": ht_a,
                    "amount_tva": tva_a,
                    "amount_ttc": round(ht_a + tva_a, 2),
                    "tva_rate": 20.0,
                    "suggested_journal": "AC",
                    "suggested_account": "607000",
                })
                ocr_ven = json.dumps({
                    "supplier_name": f"SAS Client {ctx.company.id}",
                    "siren": f"5{ctx.company.id:02d}{b.r.randint(100000, 999999)}",
                    "invoice_number": f"FV-{ctx.fy.millesime}-{ctx.company.id:02d}1",
                    "issue_date": d_str,
                    "amount_ht": ht_v,
                    "amount_tva": tva_v,
                    "amount_ttc": round(ht_v + tva_v, 2),
                    "tva_rate": 20.0,
                    "suggested_journal": "VE",
                    "suggested_account": "706000",
                })
                db.add_all([
                    GedDocument(company_id=ctx.company.id, fiscal_year_id=ctx.fy.id, category="FACTURE", filename=f"achat_{ctx.company.id}.pdf", file_path=f"demo_ach_{ctx.company.id}.pdf", status="A_TRAITER", ocr_summary=ocr_ach),
                    GedDocument(company_id=ctx.company.id, fiscal_year_id=ctx.fy.id, category="FACTURE", filename=f"achat_{ctx.company.id}_dup.pdf", file_path=f"demo_ach_dup_{ctx.company.id}.pdf", status="A_TRAITER", ocr_summary=ocr_ach),
                    GedDocument(company_id=ctx.company.id, fiscal_year_id=ctx.fy.id, category="FACTURE", filename=f"vente_{ctx.company.id}.pdf", file_path=f"demo_ven_{ctx.company.id}.pdf", status="A_TRAITER", ocr_summary=ocr_ven),
                    GedDocument(company_id=ctx.company.id, fiscal_year_id=ctx.fy.id, category="FACTURE", filename=f"scan_flou_{ctx.company.id}.png", file_path=f"demo_flou_{ctx.company.id}.png", status="A_TRAITER", ocr_summary="{}"),
                ])
            # Transactions bancaires non rapprochées
            if db.query(BankTransaction).filter(BankTransaction.company_id == ctx.company.id).count() == 0:
                for idx_tx in range(b.r.randint(2, 3)):
                    cents = -int(b.r.uniform(25, 480) * 100) if idx_tx % 2 == 0 else int(b.r.uniform(150, 950) * 100)
                    tx_d = ctx.fy.start_date.replace(month=b.r.randint(3, 12), day=b.r.randint(1, 26))
                    db.add(BankTransaction(
                        company_id=ctx.company.id,
                        source_channel="CSV",
                        external_id=f"DEMO-TX-{ctx.company.id}-{idx_tx}",
                        dedup_hash=f"demo_hash_{ctx.company.id}_{idx_tx}",
                        booking_date=tx_d,
                        label=b.r.choice(["CB FOURNITURES BUREAU", "VIR CLIENT A JUSTIFIER", "PRELEVEMENT ASSURANCE", "RETRAIT CB"]),
                        amount_cents=cents,
                        reconciled=False,
                    ))
            # Immobilisation amortissable si absente
            if db.query(FixedAsset).filter(FixedAsset.company_id == ctx.company.id).count() == 0:
                db.add(FixedAsset(
                    company_id=ctx.company.id,
                    name=b.r.choice(["Ordinateur portable", "Outillage atelier", "Mobilier bureau"]),
                    asset_account="218300",
                    depreciation_account="281830",
                    expense_account="681120",
                    acquisition_date=ctx.fy.start_date,
                    acquisition_value=round(b.r.uniform(1500, 9000), 2),
                    useful_life_years=b.r.choice([3, 5]),
                    method="LINEAIRE",
                    is_active=True,
                ))
            db.commit()
    b.ctxs = chosen
    return chosen


def split_eval(samples: List[dict], r: random.Random, ratio: float = 0.06):
    by_kind: Dict[str, List[dict]] = {}
    for s in samples:
        by_kind.setdefault(s["kind"].split("_")[0], []).append(s)
    train, ev = [], []
    for k, lst in by_kind.items():
        r.shuffle(lst)
        n_ev = max(1, int(len(lst) * ratio))
        ev += lst[:n_ev]
        train += lst[n_ev:]
    r.shuffle(train)
    r.shuffle(ev)
    return train, ev


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--n-saisie", type=int, default=1150)
    ap.add_argument("--par-outil", type=int, default=45)
    ap.add_argument("--echelle", type=float, default=1.0, help="multiplie tous les volumes (ex. 0.3 pour un essai rapide)")
    a = ap.parse_args()
    k = a.echelle
    SORTIE.mkdir(parents=True, exist_ok=True)
    with TestClient(app) as client:  # crée la base temporaire + dossiers de démonstration
        for i, d in enumerate(DOSSIERS_FICTIFS):
            siren = f"9{i:02d}{random.Random(i).randint(100000, 999999)}"
            payload = {"siren": siren, "siret": siren + "00017", "tva_intracom": None, **d}
            resp = client.post("/api/companies", json=payload)
            if resp.status_code != 200:
                print("Dossier non créé :", d["name"], resp.text[:200])
    b = Builder(a.seed)
    populate(b, n_per_ctx=220)
    b.load_corpus()
    print(f"Dossiers utilisés : {[c.label for c in b.ctxs]}")
    b.gen_saisie(int(a.n_saisie * k))
    b.gen_lecture(max(2, int(a.par_outil * k)))
    b.gen_sans_dossier(int(40 * k))
    b.gen_revision(int(330 * k))
    b.gen_fiabilite(int(90 * k), int(90 * k), int(60 * k), int(60 * k))
    b.gen_actions_diverses(int(40 * k), int(80 * k), int(120 * k))
    b.gen_documents(int(240 * k), int(25 * k), int(90 * k), int(70 * k), int(50 * k), int(12 * k))
    b.gen_insee(int(35 * k))
    b.gen_multi(int(150 * k))
    b.gen_palier2(int(75 * k), int(90 * k))
    b.gen_veille(int(450 * k), int(90 * k), int(160 * k), int(50 * k))
    b.gen_divers(int(110 * k))
    b.gen_ocr_refine(int(250 * k))
    b.gen_v4(int(250 * k))

    tools_bruts = ai_agent._openai_tools_payload()
    schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools_bruts}
    for smp in b.samples:
        for m in smp["messages"]:
            for tc in m.get("tool_calls") or []:
                tc["function"]["arguments"] = arguments_format_ollama(tc["function"]["name"], tc["function"]["arguments"], schemas)
    train, ev = split_eval(b.samples, b.r)
    tools = outils_format_ollama(tools_bruts)
    (SORTIE / "outils.json").write_text(json.dumps(tools, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, rows in (("train", train), ("eval", ev)):
        with open(SORTIE / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for s in rows:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
    from collections import Counter

    stats = {"train": len(train), "eval": len(ev), "par_type": dict(Counter(s["kind"] for s in b.samples).most_common())}
    (SORTIE / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"train": len(train), "eval": len(ev)}, ensure_ascii=False))
    print(Counter(s["kind"].split("_")[0] for s in b.samples))


if __name__ == "__main__":
    main()
