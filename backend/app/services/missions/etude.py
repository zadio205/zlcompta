"""
Résultat d'une mission, et ce que les missions ont en commun pour lire un dossier.

Une étude ne modifie rien. Chaque groupe porte l'action exacte qui sera exécutée s'il est validé (voir `actions.py`).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy.orm import Session

from ...models import AccountRevisionState, GedDocument
from .commun import centimes, sans_accent

CERTAIN, A_CONFIRMER = "CERTAIN", "A_CONFIRMER"
OK, BLOQUANT, A_JUSTIFIER, NON_VERIFIABLE = "OK", "BLOQUANT", "A_JUSTIFIER", "NON_VERIFIABLE"


@dataclass
class Etude:
    titre: str
    resume: str = ""
    verdict: str = ""  # conclusion calculée : elle précède toujours l'explication du modèle
    favorable: bool = False  # sinon, le modèle ne peut pas écrire « conforme » ou « prêt »
    groupes: List[dict] = field(default_factory=list)
    signalements: List[dict] = field(default_factory=list)
    controles: List[dict] = field(default_factory=list)
    tableau: List[dict] = field(default_factory=list)
    messages: List[dict] = field(default_factory=list)
    suites: List[dict] = field(default_factory=list)
    indicateur: tuple = ()  # (libellé, centimes) relu après la validation

    def groupe(self, cle: str, categorie: str, tiers: str, motif: str, montant: int, action: dict,
               lignes: Sequence[dict] = (), ecriture: Sequence[dict] = (), compte: str = "") -> None:
        self.groupes.append({
            "key": cle, "categorie": categorie, "compte": compte, "tiers": tiers, "motif": motif, "montant_cents": abs(montant),
            "action": action, "lignes": list(lignes), "ecriture": list(ecriture),
        })

    def signaler(self, titre: str, detail: str, conseil: str, montant: int = 0, tiers: str = "", lignes: Sequence[dict] = ()) -> None:
        self.signalements.append({
            "titre": titre, "tiers": tiers, "detail": detail, "conseil": conseil, "montant_cents": abs(montant), "lignes": list(lignes),
        })

    def controler(self, etat: str, titre: str, detail: str = "", conseil: str = "", suite: str = "") -> None:
        self.controles.append({"etat": etat, "titre": titre, "detail": detail, "conseil": conseil, "suite": suite})

    def montant(self, libelle: str, cents: int) -> None:
        self.tableau.append({"libelle": libelle, "montant_cents": cents})

    def nombre(self, libelle: str, valeur: int) -> None:
        self.tableau.append({"libelle": libelle, "nombre": valeur})

    def message(self, titre: str, texte: str) -> None:
        self.messages.append({"titre": titre, "texte": texte})

    def suite(self, libelle: str, demande: str) -> None:
        if all(s["demande"] != demande for s in self.suites):
            self.suites.append({"libelle": libelle, "demande": demande})

    def nb(self, categorie: str) -> int:
        return sum(1 for g in self.groupes if g["categorie"] == categorie)

    def nb_controles(self, etat: str) -> int:
        return sum(1 for c in self.controles if c["etat"] == etat)


def ligne_ecran(identifiant: int, quand: date, piece: str, libelle: str, montant: int) -> dict:
    return {"ligne_id": identifiant, "date": quand.isoformat(), "piece": piece or "", "libelle": libelle or "",
            "debit": max(montant, 0) / 100, "credit": max(-montant, 0) / 100}


def ligne_ecriture(compte: str, libelle: str, montant: int, tiers: str = "", nom_tiers: str = "", taux: Optional[float] = None) -> dict:
    """Ligne à passer : montant en centimes, débit positif."""
    return {"account_num": compte, "line_label": libelle[:250], "debit": max(montant, 0) / 100, "credit": max(-montant, 0) / 100,
            "comp_aux_num": tiers, "comp_aux_lib": nom_tiers, "tva_rate": taux}


def apercu(lignes: Iterable[dict]) -> List[dict]:
    return [{"compte": l["account_num"], "libelle": l["line_label"], "debit": l["debit"], "credit": l["credit"]} for l in lignes]


# --- Rapprocher un nom et un libellé ----------------------------------------

_MOTS_VIDES = frozenset(
    "virement virements prelevement prlv sepa carte paiement facture factures cheque remise reglement client fournisseur recu emis banque "
    "sarl sasu eurl selarl societe entreprise groupe france services service compte divers mensuel mensuelle echeance retrait frais "
    "janvier fevrier mars avril juin juillet aout septembre octobre novembre decembre pour avec sans numero contrepartie achat vente loyer".split()
)


def mots(*textes: str) -> frozenset:
    """Mots qui distinguent un nom : ni forme juridique, ni vocabulaire bancaire, ni nombre."""
    return frozenset(m for t in textes for m in re.findall(r"[a-z]{3,}", sans_accent(t)) if m not in _MOTS_VIDES and m not in ("sas", "vir", "chq", "cb", "les", "des"))


def cite(nom: str, *textes: str) -> bool:
    """Le mot le plus distinctif du nom figure dans le libellé."""
    du_nom = mots(nom)
    return bool(du_nom) and max(sorted(du_nom), key=len) in mots(*textes)


def meme_nom(a: str, b: str) -> bool:
    x, y = mots(a), mots(b)
    return bool(x and y) and (x <= y or y <= x)


# --- Pièces de la GED -------------------------------------------------------

@dataclass
class Piece:
    id: int
    fichier: str
    categorie: str
    statut: str
    ecriture_id: Optional[int]
    numero: str
    tiers: str
    siren: str
    date: Optional[date]
    ht: int
    tva: int
    ttc: int
    ocr: Dict[str, Any]


def _nombre(valeur: Any) -> int:
    try:
        return centimes(valeur)
    except (TypeError, ValueError):
        return 0


def lire_pieces(db: Session, company_id: int) -> List[Piece]:
    pieces = []
    for d in db.query(GedDocument).filter(GedDocument.company_id == company_id).order_by(GedDocument.id):
        try:
            ocr = json.loads(d.ocr_summary or "{}")
        except ValueError:
            ocr = {}
        ocr = ocr if isinstance(ocr, dict) else {}
        try:
            quand = date.fromisoformat(str(ocr.get("issue_date") or "")[:10])
        except ValueError:
            quand = None
        ht, tva, ttc = (_nombre(ocr.get(k)) for k in ("amount_ht", "amount_tva", "amount_ttc"))
        pieces.append(Piece(
            id=d.id, fichier=d.filename, categorie=(d.category or "").upper(), statut=(d.status or "").upper(), ecriture_id=d.linked_entry_id,
            numero=str(ocr.get("invoice_number") or "").strip(), tiers=str(ocr.get("supplier_name") or "").strip(),
            siren=re.sub(r"\D", "", str(ocr.get("siren") or ""))[:9], date=quand, ht=ht, tva=tva, ttc=ttc, ocr=ocr,
        ))
    return pieces


# --- Question enregistrée dans la révision ----------------------------------

def _etat(db: Session, company_id: int, fiscal_year_id: int, cle: str) -> Optional[AccountRevisionState]:
    return db.query(AccountRevisionState).filter(
        AccountRevisionState.company_id == company_id, AccountRevisionState.fiscal_year_id == fiscal_year_id, AccountRevisionState.account_num == cle,
    ).first()


def question_existante(db: Session, company_id: int, fiscal_year_id: int, cle: str) -> tuple:
    """Question au client et sa réponse, telles qu'enregistrées dans la révision du compte."""
    etat = _etat(db, company_id, fiscal_year_id, cle)
    return ((etat.client_question or "").strip(), (etat.client_answer or "").strip()) if etat else ("", "")


def note_existante(db: Session, company_id: int, fiscal_year_id: int, cle: str) -> str:
    etat = _etat(db, company_id, fiscal_year_id, cle)
    return (etat.note or "") if etat else ""


def sans_deja_demande(lignes: Sequence[str], deja: str) -> List[str]:
    """Lignes d'une question que le client n'a pas encore reçues."""
    return [l for l in lignes if l not in deja]
