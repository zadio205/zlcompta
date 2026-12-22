"""
Contrôle des données supposées par les premières versions de ZLCompta.

Ces versions remplissaient seules certains champs (retraitements fiscaux, vigilance LAB, IBAN, mouvements
bancaires de test, statuts EDI « acceptés »). On les reconnaît à leurs valeurs exactes. Rien n'est modifié
sans demande de l'utilisateur, et ce qui a déjà servi à une écriture est seulement signalé.
"""
from datetime import date
from typing import List, Optional

from sqlalchemy.orm import Session

from ..models import BankConnection, BankTransaction, Company, EdiTransmission, FiscalYear, JournalEntry, LabAssessment, TaxFormAdjustment
from ..database import create_validated_num_index
from .accounting import renumber_duplicate_entries
from .cabinet import is_demo_company
from .edi.transmission_status import LEGACY_FAKE_STATUSES, STATUS_GENERATED
from .paf import append_audit_block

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


def _is_simulated_move(tx: BankTransaction) -> bool:
    # Un relevé importé par l'utilisateur n'a pas de connexion : il n'est jamais visé
    if tx.connection_id is None:
        return False
    return any(
        tx.booking_date == d and tx.amount_cents == cents and (tx.label or "").upper().startswith(label)
        for d, cents, label in _OLD_BANK_MOVES
    )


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
    if company.sie_name == _OLD_SIE and not (company.postal_code or "").startswith("75"):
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

    duplicates = renumber_duplicate_entries(db, company.id, apply=clean)
    if duplicates["fixable"]:
        nums = ", ".join(sorted(set(duplicates["fixable"]))[:5])
        add("NUMEROS_EN_DOUBLE", f"Numéros portés par plusieurs écritures validées : {nums}", len(duplicates["fixable"]))
    if duplicates["closed"]:
        nums = ", ".join(sorted(set(duplicates["closed"]))[:5])
        add("NUMEROS_EN_DOUBLE_CLOTURE", f"Numéros en double dans un exercice clôturé : {nums}", len(duplicates["closed"]), "VERIFIER")
    return items


def run_checkup(db: Session, *, clean: bool = False, company_id: Optional[int] = None) -> dict:
    """Liste les données supposées de chaque dossier réel et, sur demande, les remet à zéro."""
    query = db.query(Company).order_by(Company.id.asc())
    if company_id is not None:
        query = query.filter(Company.id == company_id)
    dossiers = []
    for company in query.all():
        if is_demo_company(company):
            continue
        items = _check_company(db, company, clean)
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
    return {
        "to_fix_count": sum(1 for d in dossiers for i in d["items"] if i["action"] == "CORRIGER"),
        "to_review_count": sum(1 for d in dossiers for i in d["items"] if i["action"] == "VERIFIER"),
        "dossiers": dossiers,
    }
