"""
Les missions qui suivent le même chemin : une étude, un encadré à l'écran, puis les groupes validés par l'utilisateur.

Chaque entrée dit quel programme étudie le dossier et quelles demandes le lancent.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from ...models import AiWorkflowProposal, Company, FiscalYear
from . import cloture, credit_bail, crm, emprunts, fec, immobilisations, inventaire, liasse, pieces, relances, revision, saisie, suspens, tva
from .actions import executer
from .commun import euros
from .etude import A_CONFIRMER, A_JUSTIFIER, BLOQUANT, CERTAIN, NON_VERIFIABLE, OK, Etude


@dataclass(frozen=True)
class Mission:
    analyser: Callable[..., Etude]
    demandes: re.Pattern
    bouton: str = ""  # vide : la mission ne propose rien à enregistrer
    exercice_ouvert: bool = True  # ce qu'elle enregistre touche à l'exercice


def _demandes(*formes: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{f})" for f in formes))


# Verbe d'action, puis l'objet dans la même phrase, sans autre travail entre les deux
_FAIRE = (r"\b(?:controle|verifie|analyse|passe|prepare|fai[st]|lance|traite|calcule|justifie|revois|relis|revise|propose|cherche)(?:r|z)?\b"
          r"|\b(?:faire|faites|relire|relisez|revoir|revoyez)\b")
_V = rf"(?:{_FAIRE})[^.?!]{{0,30}}?\b"

CATALOGUE: Dict[str, Mission] = {
    "MISSION_SUSPENS": Mission(suspens.analyser, _demandes(
        r"\b(?:vide|apure|nettoie|impute|regularise)[rz]?\b[^.?!]{0,30}\b(?:471\d*|comptes? d'attente|suspens)\b",
        r"\bsolde[rz]?\s+(?:le|les|mon|mes)\s[^.?!]{0,20}\b(?:471\d*|comptes? d'attente|suspens)\b",
        _V + r"(?:471\d*|comptes? d'attente|suspens)\b", r"^\s*suspens\b", r"\ba quoi correspond[^.?!]{0,40}\b(?:471|attente)\b",
    ), "Passer la sélection"),
    "MISSION_PIECES": Mission(pieces.analyser, _demandes(
        r"\b(?:pieces?|justificatifs?|factures?)\s+(?:\w+\s+){0,2}(?:manqu\w+|absente?s?)\b", r"\bmanque(?:nt)?\s+(?:\S+\s+){0,3}(?:pieces?|justificatifs?|factures?)\b",
        r"\b(?:ecritures?|charges?|achats?|depenses?|operations?) sans (?:justificatifs?|pieces?|factures?)\b", r"\brelance[rz]? (?:le|mon|ce) client pour (?:ses|les) (?:factures|pieces|justificatifs)\b",
    ), "Enregistrer la sélection"),
    "MISSION_SAISIE": Mission(saisie.analyser, _demandes(
        r"\b(?:saisi[sr]?|saisissez|comptabilise[rz]?|traite[rz]?|enregistre[rz]?)\b[^.?!]{0,30}\b(?:factures|achats|ventes|pieces (?:a saisir|en attente|de la ged))\b(?![^.?!]*manqu)",
    ), "Saisir la sélection en brouillard"),
    "MISSION_RELANCES": Mission(relances.analyser, _demandes(
        r"\bqui (?:me|nous) doi(?:t|vent)\b", r"\bbalance agee\b(?!.*fournisseur)", r"\bimpayes\b", r"\b(?:prepare|fai[st]|lance|redige)[rz]?\b[^.?!]{0,20}\brelances?\b(?!.*fournisseur)",
        r"\brelance[rz]?\s+(?:les|mes|nos)\s+(?:clients|impayes|retards|factures|retardataires)\b", r"^\s*relances?(?: clients?)?\s*$",
        r"\bclients? (?:en retard|qui n'ont pas paye|qui ne paient pas)\b", r"\bquels clients[^.?!]{0,20}\brelancer\b",
    ), "Enregistrer la sélection"),
    "MISSION_INVENTAIRE": Mission(inventaire.analyser, _demandes(
        _V + r"(?:cca|fnp|fae|pca|cut-?\s?off|charges constatees d'avance|produits constates d'avance|factures? non parvenues?|factures? a etablir)\b",
        r"\becritures? d'inventaire\b", r"^\s*(?:cut-?\s?off|cca|fnp|fae|pca)\s*$",
    ), "Passer la sélection"),
    "MISSION_IMMOBILISATIONS": Mission(immobilisations.analyser, _demandes(
        _V + r"(?:immos?|immobilisations?|amortissements?|dotations?)\b", r"\bcree[rz]? (?:la|les|une) fiches?\b[^.?!]{0,20}\b(?:biens?|immos?|immobilisations?)\b", r"^\s*(?:immobilisations?|amortissements?)\s*$",
    ), "Enregistrer la sélection"),
    "MISSION_EMPRUNTS": Mission(emprunts.analyser, _demandes(
        _V + r"(?:emprunts?|icne|interets courus|compte 164\d*|164\d*)\b", r"^\s*emprunts?\s*$",
    ), "Passer la sélection"),
    "MISSION_CREDIT_BAIL": Mission(credit_bail.analyser, _demandes(
        _V + r"(?:credits?[- ]bails?|leasings?)\b", r"\b(?:loyers|engagements) (?:de |en )?(?:credit[- ]bail|leasing)\b", r"^\s*(?:credit[- ]bail|leasing)\s*$",
    ), "Passer la sélection"),
    "MISSION_CRM": Mission(crm.analyser, _demandes(
        r"\brevue (?:du |de )?(?:pipeline|pipe|crm|commerciale)\b", r"\bqui (?:dois-je|faut-il|je dois) (?:relancer|appeler|rappeler)\b", r"\bpoint commercial\b",
        r"\bactions commerciales\b", r"\b(?:opportunites|affaires) (?:qui dorment|a relancer|en sommeil)\b", r"\brelance[rz]? (?:les|mes|nos) (?:prospects|opportunites|propositions)\b",
    ), "Créer les tâches choisies", exercice_ouvert=False),
    "MISSION_TVA": Mission(tva.analyser, _demandes(
        r"\b(?:controle|verifie|revois|analyse)[rz]?\b[^.?!]{0,20}\btva\b", r"\bcontroles? (?:de |de la )?tva\b", r"\b(?:prepare|controle|verifie)[rz]?\b[^.?!]{0,20}\bca(?:3|12)\b",
    )),
    "MISSION_CLOTURE": Mission(cloture.analyser, _demandes(
        r"\bprete?\s+(?:a|pour)\s+(?:etre\s+)?(?:la\s+)?clotur", r"\bcontroles? (?:d')?avant (?:la )?cloture\b", r"\bcheck(?:[- ]?list)? (?:du )?bilan\b",
        r"\brevue de fin d'exercice\b", r"\b(?:peut-on|puis-je|peux-tu verifier si je peux) cloturer\b", r"\bqu'est-ce qui (?:bloque|empeche) la cloture\b",
    )),
    "MISSION_LIASSE": Mission(liasse.analyser, _demandes(
        r"\b(?:controle|verifie|relis|relire|relisez|revois|revoir)[rz]?\b[^.?!]{0,20}\bliasse\b", r"\b(?:controle|verifie|prepare|relis)[rz]?\b[^.?!]{0,15}\b20(?:65|33|50|58|31|35)\b",
        r"\bcalcule[rz]? le resultat fiscal\b",
    ), "Passer l'écriture choisie"),
    "MISSION_FEC": Mission(fec.analyser, _demandes(
        r"\b(?:controle|verifie|prepare|analyse)[rz]?\b[^.?!]{0,15}\bfec\b", r"\bfec\b[^.?!]{0,20}\b(?:conforme|valide|pret|remettable|bon)\b",
    )),
    # En dernier : « contrôle le compte 164 » est une demande sur les emprunts
    "MISSION_REVISION": Mission(revision.analyser, _demandes(
        r"\brevise[rz]?\b[^.?!]{0,20}\b(?:cycle|comptes?|dossier|achats|ventes|clients|fournisseurs|tresorerie|banques?|personnel|salaires|paie|immobilisations|capitaux|stocks|tva|etat|impots)\b",
        r"\b(?:fai[st]|faire|lance[rz]?|continue[rz]?)\b[^.?!]{0,10}\brevision du (?:dossier|cycle|compte)\b", r"\bcontrole[rz]? (?:le|les) comptes? \d{2,8}\b", r"\bfeuille de travail\b",
    ), "Enregistrer les conclusions choisies"),
}

# Demandes que d'autres fonctions traitent, ou que ces missions ne savent pas honorer en entier
_AILLEURS = re.compile(
    r"\bpre-?\s?controle|\b(?:revision|audit) complet|\bcadrage\b|\bpoints en suspens\b|\ben lot\b|\bpuis\b(?!-je)|\bensuite\b|\bsans rien\b|\b(?:pdf|excel|xlsx|word|csv)\b"
    r"|\bet (?:donne|fais|prepare|calcule|passe|cree|saisis|genere|redige|envoie)"
    r"|\bne (?:pas )?(?:controle|passe|saisi|traite|fai|lance|prepare|revise|relance|cree|verifie|cloture)|\d\s*(?:€|euros?\b|eur\b)|\d %"
)
_SAVOIR = re.compile(r"^\s*(?:comment|pourquoi|quand|combien|explique|c'est quoi|qu'est-ce (?:que|qu'un)|quelle est|quel est|definition|a quoi sert|que signifie)")
_CYCLES = (
    ("A", r"tresorerie|banques?|caisse"), ("B", r"ventes?|clients?"), ("C", r"achats?|fournisseurs?|charges externes"), ("D", r"tva|etat|impots?"),
    ("E", r"personnel|salaires?|paie|social"), ("F", r"immobilisations?|immos?"), ("G", r"capitaux|provisions|emprunts?"), ("H", r"stocks?"),
)


def _periode(texte: str) -> str:
    """Mois ou trimestre nommé, au format des périodes de TVA."""
    from . import _MOIS

    t = re.search(r"\bt([1-4])\b|\b([1-4])(?:er|e|eme|nd|d)?\s+trimestre\b|\b(premier|deuxieme|second|troisieme|quatrieme)\s+trimestre\b", texte)
    if t:
        rang = t.group(1) or t.group(2) or {"premier": "1", "deuxieme": "2", "second": "2", "troisieme": "3", "quatrieme": "4"}[t.group(3)]
        return f"T{rang}"
    m = re.search(r"\b(" + "|".join(_MOIS) + r")\b", texte)
    return f"M{_MOIS[m.group(1)]:02d}" if m else ""


def reconnaitre(texte: str) -> List[dict]:
    """Missions que ce message (sans accent) demande. Plusieurs : c'est au modèle de comprendre."""
    if _AILLEURS.search(texte) or _SAVOIR.search(texte):
        return []
    types = [t for t, m in CATALOGUE.items() if m.demandes.search(texte)]
    # « révise les immobilisations » est une révision ; « contrôle le compte 471 » relève de la mission du 471
    if "MISSION_REVISION" in types and len(types) > 1:
        types = ["MISSION_REVISION"] if re.search(r"\brevise|\brevision\b|\bfeuille de travail\b", texte) else [t for t in types if t != "MISSION_REVISION"]
    demandes = []
    for t in types:
        d: dict = {"type": t}
        if t == "MISSION_TVA":
            d["periode"] = _periode(texte)
        elif t == "MISSION_REVISION":
            d["comptes"] = re.findall(r"\bcomptes?\s+(\d{2,8})\b", texte)
            lettre = re.search(r"\bcycle ([a-h])\b", texte)
            d["cycle"] = "" if d["comptes"] else lettre.group(1).upper() if lettre else next((c for c, mots in _CYCLES if re.search(rf"\b(?:{mots})\b", texte)), "")
        demandes.append(d)
    return demandes


# --- Étudier et présenter ---------------------------------------------------

def _pluriel(n: int, un: str, plusieurs: str) -> str:
    return f"{n} {un if n < 2 else plusieurs}"


def _texte(e: Etude) -> str:
    lignes = [f"**{e.titre}** : {e.verdict or e.resume}"]
    if e.verdict and e.resume != e.verdict:
        lignes.append(e.resume.removeprefix(e.verdict).strip())
    certains = [g for g in e.groupes if g["categorie"] == CERTAIN]
    if certains:
        lignes.append(f"- **Prêts à valider** : {_pluriel(len(certains), 'cas', 'cas')}, {euros(sum(g['montant_cents'] for g in certains))}")
    if e.nb(A_CONFIRMER):
        lignes.append(f"- **À confirmer** : {e.nb(A_CONFIRMER)} cas")
    if e.controles:
        lignes.append(f"- **Contrôles** : {e.nb_controles(OK)} conformes, {e.nb_controles(BLOQUANT)} bloquants, {e.nb_controles(A_JUSTIFIER)} à justifier, {e.nb_controles(NON_VERIFIABLE)} non vérifiables")
        lignes += [f"  - {c['titre']} : {c['detail']}" for c in e.controles if c["etat"] == BLOQUANT]
    if e.signalements:
        lignes.append(f"- **À vérifier** : {_pluriel(len(e.signalements), 'point', 'points')}")
    return "\n".join(l for l in lignes if l)


def lancer(db: Session, company: Company, fy: FiscalYear, demande: dict) -> dict:
    from . import _enregistrer, _signalements_ecran

    type_ = demande["type"]
    mission = CATALOGUE[type_]
    e = mission.analyser(db, company, fy, demande)
    if e.groupes and mission.exercice_ouvert and fy.is_closed:
        e.signaler("Exercice clôturé", f"{len(e.groupes)} proposition(s) retirée(s) : l'exercice {fy.millesime} est clôturé.", "Une correction se passe sur l'exercice ouvert.")
        e.groupes = []
    prop_id = None
    if e.groupes:
        prop_id = _enregistrer(db, company, fy, type_, e.titre, {"certains": e.nb(CERTAIN), "a_confirmer": e.nb(A_CONFIRMER)}, {
            "contexte": demande, "groupes": {g["key"]: {"categorie": g["categorie"], "tiers": g["tiers"], "action": g["action"]} for g in e.groupes},
        })
    for c in e.controles:
        if c["suite"]:
            e.suite(c["suite"], c["suite"])
    tableau = [{"libelle": t["libelle"], **({"nombre": t["nombre"]} if "nombre" in t else {"montant": t["montant_cents"] / 100})} for t in e.tableau]
    carte = {
        "type": "MISSION", "mission": type_, "proposal_id": prop_id, "status": "PENDING", "title": e.titre, "bouton": mission.bouton,
        "verdict": e.verdict, "favorable": e.favorable,
        "groupes": [{**{k: g[k] for k in ("key", "categorie", "compte", "tiers", "motif", "lignes", "ecriture")}, "montant": g["montant_cents"] / 100} for g in e.groupes],
        "signalements": _signalements_ecran(e.signalements), "controles": e.controles, "tableau": tableau, "messages": e.messages, "suites": e.suites,
    }
    certains = [g for g in e.groupes if g["categorie"] == CERTAIN]
    return {
        "mission": type_, "statut": "A_VALIDER" if prop_id else "RIEN_A_VALIDER", "titre": e.titre, "verdict": e.verdict, "favorable": e.favorable,
        "note": "Simulation : rien n'est enregistré. L'utilisateur choisit et valide dans l'encadré affiché sous la réponse." if prop_id else "Lecture seule : rien n'est enregistré ni à valider.",
        "resume": e.resume,
        "chiffres": {t["libelle"]: t["nombre"] if "nombre" in t else euros(t["montant_cents"]) for t in e.tableau[:16]},
        "prets_a_valider": len(certains), "montant_pret": euros(sum(g["montant_cents"] for g in certains)), "cas_a_confirmer": e.nb(A_CONFIRMER),
        "exemples_a_confirmer": [{"tiers": g["tiers"], "montant": euros(g["montant_cents"]), "question": g["motif"][:300]} for g in e.groupes if g["categorie"] == A_CONFIRMER][:4],
        "controles_non_conformes": [{k: c[k] for k in ("etat", "titre", "detail", "conseil")} for c in e.controles if c["etat"] != OK][:8],
        "points_a_verifier": len(e.signalements),
        "exemples_a_verifier": [{"titre": s["titre"], "detail": s["detail"][:300], "conseil": s["conseil"]} for s in e.signalements[:4]],
        "texte": _texte(e), "carte": carte,
    }


# --- Appliquer --------------------------------------------------------------

def _identite(action: dict) -> str:
    """Une tâche garde son sens si son échéance glisse d'un jour ; tout autre changement rend l'action périmée."""
    return json.dumps({k: v for k, v in action.items() if k != "echeance"}, sort_keys=True, ensure_ascii=False)


def appliquer(db: Session, prop: AiWorkflowProposal, fy: FiscalYear, contexte: dict, groupes: Dict[str, dict]) -> dict:
    """Exécute les actions affichées et choisies, si une nouvelle étude du dossier les propose encore à l'identique."""
    from ..paf import append_audit_block
    from . import PERIME

    mission = CATALOGUE[prop.workflow_type]
    company = db.query(Company).filter(Company.id == prop.company_id).first()
    avant = mission.analyser(db, company, fy, contexte)
    actuels = {g["key"]: _identite(json.loads(json.dumps(g["action"]))) for g in avant.groupes}
    valides = {k: g for k, g in groupes.items() if actuels.get(k) == _identite(g["action"])}
    refus = [f"{g['tiers']} : {PERIME}" for k, g in groupes.items() if k not in valides]
    res = executer(db, fy, valides)
    refus += res["refus"]
    if res["faits"]:
        append_audit_block(db, prop.company_id, prop.workflow_type, f"{len(res['faits'])} cas", {
            "proposition": prop.id, "ecritures": res["ecritures"], "cas": [{"cle": k, "type": valides[k]["action"]["type"], "tiers": valides[k]["tiers"]} for k in res["faits"]],
        })
        db.commit()
    apres = mission.analyser(db, company, fy, contexte)
    encore = {g["key"] for g in apres.groupes} & set(res["faits"])
    rendu = [f"{_pluriel(len(res['faits']), 'cas enregistré', 'cas enregistrés')}."]
    if res["ecritures"]:
        rendu.append(f"Écriture(s) en brouillard, à relire puis à valider : {', '.join(res['ecritures'][:12])}{'…' if len(res['ecritures']) > 12 else ''}.")
    if avant.indicateur and res["faits"]:
        rendu.append(f"{apres.indicateur[0]} : {euros(avant.indicateur[1])} avant, {euros(apres.indicateur[1])} après.")
    if encore:
        rendu.append("Attention : une partie de ces cas ressort encore, relancez la mission pour les vérifier.")
    return {
        "groupes_appliques": len(res["faits"]), "ecritures": res["ecritures"], "refus": refus[:10], "refus_total": len(refus),
        "controle_ok": not encore, "compte_rendu": " ".join(rendu),
    }
