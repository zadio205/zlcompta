"""
Contrôle des données supposées par les premières versions de ZLCompta.

Ces versions remplissaient seules certains champs (retraitements fiscaux, vigilance LAB, IBAN, mouvements
bancaires de test, statuts EDI « acceptés »). On les reconnaît à leurs valeurs exactes. Rien n'est modifié
sans demande de l'utilisateur, et ce qui a déjà servi à une écriture est seulement signalé.
"""
import json
from collections import defaultdict
from datetime import date
from typing import List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import BankConnection, BankTransaction, Company, EdiTransmission, EntryLine, FiscalYear, JournalEntry, LabAssessment, RevisionCycle, TaxFormAdjustment
from ..database import create_unique_index, create_validated_num_index, engine, upkeep
from .accounting import renumber_duplicate_entries
from .cabinet import is_demo_company
from .edi.transmission_status import LEGACY_FAKE_STATUSES, STATUS_GENERATED
from .paf import append_audit_block
from .revision import _default_guide_items

_OLD_TAX_VALUES = {
    "reintegrations_fiscales": 1200.0,
    "deductions_fiscales": 0.0,
    "deficits_anterieurs": 0.0,
    "acomptes_is_verses": 4500.0,
    "depenses_cir_personnel": 15000.0,
    "depenses_cir_amort": 2400.0,
    "depenses_cii_pme": 5000.0,
    "dons_mecenat": 2000.0,
    "carry_back_rad": 0.0,
    "effectif_moyen": 8,
    "frais_reception": 4200.0,
    "cadeaux_clients": 1800.0,
}
_OLD_LAB_OWNER = "M. Jean-Luc Moreau (100% détention directe)"
_OLD_LAB_NOTES = "Vérification Kbis, CNI dirigeant et RBE effectuée conformément aux normes OEC."
_OLD_IBAN = "FR7630006000011234567890189"
_OLD_BIC = "AGRIFRPPXXX"
_OLD_SIE = "SIE Paris 8e Europe-Haussmann"
_OLD_BANK_MOVES = (
    (date(2025, 11, 22), 2380800, "VIR SEPA MAISON BOTANIQUE SAS"),
    (date(2025, 11, 24), -18450, "CB SNCF VOYAGEURS PARIS LYON"),
    (date(2025, 11, 28), -74200, "PRLV EDF ENTREPRISES (EN COURS)"),
    (date(2025, 11, 5), 1485000, "VIR SEPA GROUPE LUMIERE"),
    (date(2025, 11, 12), -284000, "PRLV SEPA OVHCLOUD"),
    (date(2025, 11, 18), -185000, "PRLV SEPA AXA PRO"),
)


def _cycle_content(cycle: RevisionCycle) -> tuple:
    """Ce que l'utilisateur a saisi dans un cycle de révision ; vide si rien."""
    try:
        guide = json.loads(cycle.guide_json or "[]")
    except ValueError:
        guide = [cycle.guide_json]
    touched = guide and guide != _default_guide_items(cycle.cycle_code)
    values = (
        cycle.status if cycle.status != "A_REVISER" else "",
        cycle.reviewer_comment or "",
        cycle.client_question or "",
        cycle.client_answer or "",
        json.dumps(guide, sort_keys=True) if touched else "",
    )
    return values if any(values) else ()


def _adjustment_content(adj: TaxFormAdjustment) -> tuple:
    values = tuple(getattr(adj, name) or 0 for name in _OLD_TAX_VALUES)
    return values if any(values) else ()


def _duplicate_groups(db: Session, model, key_names: tuple, company_id: Optional[int] = None) -> List[list]:
    query = db.query(model).order_by(model.id.asc())
    if company_id is not None:
        query = query.filter(model.company_id == company_id)
    groups = defaultdict(list)
    for row in query:
        groups[tuple(getattr(row, k) for k in key_names)].append(row)
    return [rows for rows in groups.values() if len(rows) > 1]


_ONE_ROW_PER_KEY = (
    (RevisionCycle, ("company_id", "fiscal_year_id", "cycle_code"), _cycle_content, "uq_revision_cycles_code"),
    (TaxFormAdjustment, ("company_id", "fiscal_year_id"), _adjustment_content, "uq_tax_form_adjustments_exercice"),
)


def remove_empty_duplicates(db: Session) -> None:
    """
    Efface les fiches en double restées vides ou identiques (ancien défaut), puis interdit les doublons.

    Deux fiches remplies différemment sont conservées : le contrôle des données les signale.
    """
    for model, keys, content, index_name in _ONE_ROW_PER_KEY:
        doubles = []
        for rows in _duplicate_groups(db, model, keys):
            seen = {()} if any(content(r) for r in rows) else set()
            for row in rows:
                if content(row) in seen:
                    doubles.append(row)
                seen.add(content(row))
        with upkeep(db):  # fait au démarrage : un dossier archivé ne doit pas l'empêcher
            for row in doubles:
                db.delete(row)
        db.commit()
        with engine.connect() as conn:
            create_unique_index(conn, index_name, model.__tablename__, ", ".join(keys))
            conn.commit()


def _is_simulated_move(tx: BankTransaction) -> bool:
    # Un relevé importé par l'utilisateur n'a pas de connexion : il n'est jamais visé
    if tx.connection_id is None:
        return False
    return any(
        tx.booking_date == d and tx.amount_cents == cents and (tx.label or "").upper().startswith(label)
        for d, cents, label in _OLD_BANK_MOVES
    )


def _check_entry_numbers(db: Session, company: Company, clean: bool) -> List[dict]:
    """Numéros en double. Contrôlés aussi dans les dossiers de démonstration : un seul doublon prive toute la base de l'index unique."""
    items: List[dict] = []
    duplicates = renumber_duplicate_entries(db, company.id, apply=clean)
    for key, code, label, action in (
        ("fixable", "NUMEROS_EN_DOUBLE", "Numéros portés par plusieurs écritures validées", "CORRIGER"),
        ("closed", "NUMEROS_EN_DOUBLE_CLOTURE", "Numéros en double dans un exercice clôturé", "VERIFIER"),
    ):
        if duplicates[key]:
            nums = ", ".join(sorted(set(duplicates[key]))[:5])
            items.append({"code": code, "label": f"{label} : {nums}", "count": len(duplicates[key]), "action": action})
    return items


def _check_company(db: Session, company: Company, clean: bool) -> List[dict]:
    items: List[dict] = []

    def add(code: str, label: str, count: int = 1, action: str = "CORRIGER") -> None:
        items.append({"code": code, "label": label, "count": count, "action": action})

    years = {fy.id: fy for fy in db.query(FiscalYear).filter(FiscalYear.company_id == company.id).all()}
    for adj in db.query(TaxFormAdjustment).filter(TaxFormAdjustment.company_id == company.id).all():
        if any((getattr(adj, k) or 0) != v for k, v in _OLD_TAX_VALUES.items()):
            continue
        fy = years.get(adj.fiscal_year_id)
        add("RETRAITEMENTS", f"Retraitements fiscaux jamais saisis ({fy.label if fy else 'exercice inconnu'})")
        if clean:
            for k in _OLD_TAX_VALUES:
                setattr(adj, k, 0)

    lab = db.query(LabAssessment).filter(LabAssessment.company_id == company.id).first()
    lab_invented = bool(lab and lab.beneficial_owner == _OLD_LAB_OWNER and lab.notes == _OLD_LAB_NOTES)
    lab_done = bool(lab and not lab_invented and lab.vigilance_level != "A_EVALUER")
    if company.kyc_status == "VALIDE" and not lab_done:
        # « VALIDE » était la valeur par défaut, mais l'utilisateur a aussi pu la choisir : on signale seulement
        add("KYC", "KYC noté « validé » sans fiche de vigilance LAB remplie (fiche client et fiche LAB)", action="VERIFIER")
    if lab_invented:
        add("LAB", "Fiche de vigilance LAB remplie sans contrôle (bénéficiaire effectif fictif)")
        if clean:
            lab.beneficial_owner, lab.notes = "", ""
            lab.rbe_verified = False
            lab.vigilance_level, lab.risk_score = "A_EVALUER", 0

    if (company.iban or "").replace(" ", "") == _OLD_IBAN:
        add("IBAN", "IBAN et BIC fictifs dans la fiche client")
        if clean:
            company.iban = ""
            if company.bic == _OLD_BIC:
                company.bic = ""
    if company.sie_name == _OLD_SIE and not company.sie_id and not (company.postal_code or "").startswith("75"):
        add("SIE", "Service des impôts de Paris 8e affecté à un dossier hors de Paris")
        if clean:
            company.sie_name = ""

    moves = [
        t for t in db.query(BankTransaction).filter(BankTransaction.company_id == company.id).all() if _is_simulated_move(t)
    ]
    unbooked = [t for t in moves if not t.linked_entry_id]
    booked = [t for t in moves if t.linked_entry_id]
    if unbooked:
        add("BANQUE", "Mouvements bancaires simulés, non comptabilisés", len(unbooked))
        if clean:
            for t in unbooked:
                db.delete(t)
    if booked:
        nums = [
            num
            for (num,) in db.query(JournalEntry.ecriture_num)
            .filter(JournalEntry.id.in_([t.linked_entry_id for t in booked]))
            .all()
        ]
        add(
            "BANQUE_COMPTABILISEE",
            f"Mouvements bancaires simulés déjà comptabilisés : écritures {', '.join(nums) or 'introuvables'}",
            len(booked),
            "VERIFIER",
        )
    if clean and moves:
        for conn in db.query(BankConnection).filter(BankConnection.company_id == company.id).all():
            conn.bank_balance, conn.last_sync_at, conn.status = 0.0, None, "DISCONNECTED"

    fake_edi = (
        db.query(EdiTransmission)
        .filter(EdiTransmission.company_id == company.id, EdiTransmission.status.in_(LEGACY_FAKE_STATUSES))
        .all()
    )
    if fake_edi:
        add("EDI", "Déclarations notées « acceptées » alors que rien n'a été transmis", len(fake_edi))
        if clean:
            for tx in fake_edi:
                tx.status, tx.contrl_ack, tx.autack_signature = STATUS_GENERATED, None, None

    for model, keys, _content, _index in _ONE_ROW_PER_KEY:
        doubles = _duplicate_groups(db, model, keys, company.id)
        if doubles:
            what = "Cycles de révision remplis" if model is RevisionCycle else "Retraitements fiscaux remplis"
            add("FICHES_EN_DOUBLE", f"{what} deux fois, avec des contenus différents", len(doubles), "VERIFIER")

    alone = (
        db.query(EntryLine.account_num, EntryLine.ecriture_let)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company.id, EntryLine.ecriture_let != "")
        .group_by(EntryLine.account_num, EntryLine.ecriture_let)
        .having(func.count() == 1, func.abs(func.sum(EntryLine.debit - EntryLine.credit)) > 0.009)
        .all()
    )
    if alone:
        # Peut aussi venir d'un FEC importé dont l'autre côté est dans un exercice absent : on signale seulement
        examples = ", ".join(f"{num} ({code})" for num, code in alone[:5])
        add("LETTRAGE_SEUL", f"Lignes lettrées sans contrepartie, à délettrer si la facture reste due : {examples}", len(alone), "VERIFIER")

    return items + _check_entry_numbers(db, company, clean)


def run_checkup(db: Session, *, clean: bool = False, company_id: Optional[int] = None) -> dict:
    """Liste les données supposées des dossiers réels et les numéros en double de tous, et les corrige sur demande."""
    query = db.query(Company).order_by(Company.id.asc())
    if company_id is not None:
        query = query.filter(Company.id == company_id)
    dossiers = []
    for company in query.all():
        if company.archived_at:  # lecture seule : contrôlé une fois désarchivé
            continue
        # Les données simulées d'un dossier de démonstration sont voulues, pas ses numéros en double
        check = _check_entry_numbers if is_demo_company(company) else _check_company
        items = check(db, company, clean)
        if not items:
            continue
        dossiers.append({"company_id": company.id, "company_name": company.name, "items": items})
        if clean and any(i["action"] == "CORRIGER" for i in items):
            append_audit_block(
                db,
                company_id=company.id,
                event_type="CORRECTION_DONNEES_SUPPOSEES",
                reference="CONTROLE-DONNEES",
                payload={"corrections": [i["label"] for i in items if i["action"] == "CORRIGER"]},
            )
    if clean:
        db.commit()
        create_validated_num_index(db.connection())
        db.commit()
    return {
        "to_fix_count": sum(1 for d in dossiers for i in d["items"] if i["action"] == "CORRIGER"),
        "to_review_count": sum(1 for d in dossiers for i in d["items"] if i["action"] == "VERIFIER"),
        "dossiers": dossiers,
    }
