"""
Actions qu'une mission peut proposer. Chacune est exécutée d'un bloc : tout passe, ou rien ne change.

Les écritures sont toujours en brouillard : leur validation définitive reste un acte humain.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...actor import current_actor_name
from ...database import take_write_lock
from ...models import Account, CrmProspect, CrmTask, FiscalYear, FixedAsset, GedDocument, JournalEntry, ThirdParty
from ...schemas import JournalEntryCreate
from ..accounting import apply_lettrage, create_journal_entry
from ..assets import create_fixed_asset
from ..continuous import run_auto_depreciation
from ..ged_ocr import book_ged_documents_batch
from ..loans_analytics import book_leasing_rent, book_loan_icne, book_loan_installment
from ..revision import update_account_revision_state
from ..revision_pro import generate_cutoff_prorata_with_extourne
from .etude import note_existante, question_existante

ACTEUR = "Validation Agent IA"


def exercice_suivant(db: Session, fy: FiscalYear) -> Optional[FiscalYear]:
    return db.query(FiscalYear).filter(
        FiscalYear.company_id == fy.company_id, FiscalYear.start_date == fy.end_date + timedelta(days=1)
    ).first()


def _refuser(motif: str) -> None:
    raise HTTPException(status_code=400, detail=motif)


def _ecriture(db: Session, fy: FiscalYear, a: dict) -> dict:
    """Écriture en brouillard, avec les lettrages qu'elle permet : `lettrer` associe une de ses lignes à des lignes existantes."""
    entry = create_journal_entry(db, fy.company_id, JournalEntryCreate(
        fiscal_year_id=fy.id, journal_code=a["journal"], ecriture_date=date.fromisoformat(a["date"]), piece_ref=a["piece_ref"][:80],
        piece_date=date.fromisoformat(a["date"]), label=a["libelle"][:250], validate_immediately=False, source="MISSION_IA", lines=a["lignes"],
    ), commit=False)
    lignes = sorted(entry.lines, key=lambda l: l.id)
    for lien in a.get("lettrer", []):
        apply_lettrage(db, fy.company_id, [lignes[lien["ligne"]].id, *lien["avec"]], commit=False)
    db.commit()
    return {"ecritures": [entry.ecriture_num]}


def _saisir_piece(db: Session, fy: FiscalYear, a: dict) -> dict:
    res = book_ged_documents_batch(db, fy.company_id, fy.id, [a["piece"]], actor_name=ACTEUR)["results"][0]
    if res["status"] != "BOOKED":
        _refuser(res.get("detail") or "Pièce déjà saisie.")
    return {"ecritures": [res["ecriture_num"]]}


def _piece_libre(db: Session, company_id: int, piece_id: int) -> GedDocument:
    take_write_lock(db, company_id)
    doc = db.query(GedDocument).filter(GedDocument.id == piece_id, GedDocument.company_id == company_id).populate_existing().first()
    if not doc:
        _refuser("La pièce a été supprimée depuis l'analyse.")
    if doc.linked_entry_id:
        _refuser(f"La pièce {doc.filename} justifie déjà une écriture.")
    return doc


def _rattacher(db: Session, fy: FiscalYear, a: dict) -> dict:
    doc = _piece_libre(db, fy.company_id, a["piece_id"])
    if not db.query(JournalEntry.id).filter(JournalEntry.id == a["ecriture_id"], JournalEntry.company_id == fy.company_id).first():
        _refuser("L'écriture a été supprimée depuis l'analyse.")
    doc.linked_entry_id, doc.status = a["ecriture_id"], "RATTACHEE"
    db.commit()
    return {}


def _reviser(db: Session, fy: FiscalYear, a: dict) -> dict:
    """Complète la note ou la question d'un compte : ce qui y figure déjà est gardé."""
    compte, tiers = a["compte"], a.get("tiers") or None
    cle = f"{compte}:{tiers}" if tiers else compte
    note = question = reponse = None
    if a.get("note"):
        ancienne = note_existante(db, fy.company_id, fy.id, cle).strip()
        nouvelle = f"[{datetime.now():%d/%m/%Y}, {current_actor_name(ACTEUR)}] {a['note']}"
        note = f"{ancienne}\n{nouvelle}" if ancienne else nouvelle
    if a.get("question"):
        ancienne, deja_repondu = question_existante(db, fy.company_id, fy.id, cle)
        if deja_repondu:  # la nouvelle question attend sa propre réponse : l'échange précédent est gardé au-dessus
            ancienne, reponse = f"{ancienne}\nRéponse reçue : {deja_repondu}", ""
        question = f"{ancienne}\n{a['question']}" if ancienne else a["question"]
    update_account_revision_state(
        db, fy.company_id, fy.id, compte, status=a.get("statut"), note=note, client_question=question,
        client_answer=reponse, reviewed_by=ACTEUR, comp_aux_num=tiers,
    )
    return {}


def _cutoff(db: Session, fy: FiscalYear, a: dict) -> dict:
    p = a["parametres"]
    res = generate_cutoff_prorata_with_extourne(
        db, fy.company_id, fy.id, p["type"], p["compte"], p["libelle"], p["montant"],
        period_start=date.fromisoformat(p["debut"]) if p.get("debut") else None,
        period_end=date.fromisoformat(p["fin"]) if p.get("fin") else None,
        tva_rate=p.get("taux") or 0.0, auto_extourne_n1=True, comp_aux_num=p.get("tiers"), comp_aux_lib=p.get("nom_tiers"), actor=ACTEUR,
    )
    return {"ecritures": [n for n in (res["ecriture_num"], res["extourne_ecriture_num"]) if n]}


def _fiche_immo(db: Session, fy: FiscalYear, a: dict) -> dict:
    f = a["fiche"]
    quand = date.fromisoformat(f["date"])
    if not db.query(Account.id).filter(Account.company_id == fy.company_id, Account.number == f["compte"]).first():
        _refuser(f"Compte {f['compte']} absent du plan comptable.")
    jumeau = db.query(FixedAsset.id).filter(
        FixedAsset.company_id == fy.company_id, FixedAsset.asset_account == f["compte"], FixedAsset.acquisition_date == quand,
        FixedAsset.acquisition_value == f["valeur"], FixedAsset.name == f["nom"],
    ).first()
    if jumeau:
        _refuser(f"Le bien « {f['nom']} » a déjà une fiche.")
    create_fixed_asset(db, fy.company_id, {
        "name": f["nom"], "serial_number": "", "asset_account": f["compte"], "expense_account": "", "acquisition_date": quand,
        "acquisition_value": f["valeur"], "residual_value": 0.0, "useful_life_years": f["duree"], "method": f["methode"],
    })
    db.commit()
    return {}


def _dotations(db: Session, fy: FiscalYear, a: dict) -> dict:
    res = run_auto_depreciation(db, fy.company_id, fy.id, a["derogatoire"])
    if not res.get("created"):
        _refuser("Les dotations sont déjà passées.")
    return {"ecritures": [res["ecriture_num"]]}


def _echeance(db: Session, fy: FiscalYear, a: dict) -> dict:
    return {"ecritures": [book_loan_installment(db, fy.company_id, a["emprunt_id"], fy.id, a["numero"])["ecriture_num"]]}


def _icne(db: Session, fy: FiscalYear, a: dict) -> dict:
    """Intérêts courus au dernier jour de l'exercice, et leur extourne si l'exercice suivant est ouvert."""
    suivant = exercice_suivant(db, fy)
    res = book_loan_icne(db, fy.company_id, a["emprunt_id"], fy.id)
    numeros = [res["ecriture_num"]]
    if suivant and not suivant.is_closed:
        extourne = _ecriture(db, suivant, {
            "journal": res["journal_code"], "date": suivant.start_date.isoformat(), "piece_ref": f"EXT-ICNE-EMP-{a['emprunt_id']}",
            "libelle": f"Extourne des intérêts courus au {fy.end_date:%d/%m/%Y}",
            "lignes": [
                {"account_num": res["account_icne"], "line_label": "Extourne intérêts courus", "debit": res["icne"], "credit": 0.0},
                {"account_num": res["account_interest"], "line_label": "Extourne intérêts courus", "debit": 0.0, "credit": res["icne"]},
            ],
        })
        numeros += extourne["ecritures"]
    return {"ecritures": numeros}


def _loyer(db: Session, fy: FiscalYear, a: dict) -> dict:
    _piece_libre(db, fy.company_id, a["piece_id"])
    res = book_leasing_rent(db, fy.company_id, a["contrat_id"], fy.id, a["numero"])
    entry = db.query(JournalEntry.id).filter(
        JournalEntry.company_id == fy.company_id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.ecriture_num == res["ecriture_num"]
    ).first()
    _rattacher(db, fy, {"piece_id": a["piece_id"], "ecriture_id": entry[0]})
    return {"ecritures": [res["ecriture_num"]]}


def _tache_crm(db: Session, fy: FiscalYear, a: dict) -> dict:
    cid = fy.company_id
    take_write_lock(db, cid)
    if a.get("prospect_id"):
        cible = db.query(CrmProspect.id).filter(CrmProspect.id == a["prospect_id"], CrmProspect.company_id == cid, CrmProspect.anonymise_le.is_(None))
    else:
        cible = db.query(ThirdParty.id).filter(ThirdParty.id == a["client_id"], ThirdParty.company_id == cid)
    if not cible.first():
        _refuser("Ce prospect ou ce client n'est plus dans le CRM.")
    db.add(CrmTask(company_id=cid, prospect_id=a.get("prospect_id"), third_party_id=a.get("client_id"), titre=a["titre"][:200],
                   description=a.get("description", ""), echeance=date.fromisoformat(a["echeance"]), priorite=a["priorite"]))
    db.commit()
    return {}


# L'ordre compte : les dotations affichées sont celles des biens déjà en fiche, elles passent avant les nouvelles fiches
_EXECUTEURS = {
    "DOTATIONS": _dotations, "ECRITURE": _ecriture, "SAISIR_PIECE": _saisir_piece, "RATTACHER": _rattacher, "CUTOFF": _cutoff,
    "FICHE_IMMO": _fiche_immo, "ECHEANCE": _echeance, "ICNE": _icne, "LOYER": _loyer, "TACHE_CRM": _tache_crm, "REVISER": _reviser,
}


def executer(db: Session, fy: FiscalYear, groupes: Dict[str, dict]) -> dict:
    """Exécute chaque groupe validé. Un refus n'arrête pas les autres."""
    ordre = list(_EXECUTEURS)
    faits: List[str] = []
    ecritures: List[str] = []
    refus: List[str] = []
    for cle, g in sorted(groupes.items(), key=lambda kv: ordre.index(kv[1]["action"]["type"])):
        try:
            ecritures += _EXECUTEURS[g["action"]["type"]](db, fy, g["action"]).get("ecritures", [])
            faits.append(cle)
        except (HTTPException, ValueError) as exc:
            db.rollback()
            refus.append(f"{g['tiers']} : {getattr(exc, 'detail', exc)}")
    return {"faits": faits, "ecritures": ecritures, "refus": refus}
