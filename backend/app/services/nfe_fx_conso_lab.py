"""
Pack Différenciateurs Internationaux & Gouvernance Cabinet :
- Notes de Frais & Indemnités Kilométriques (Barème fiscal français 3CV à 7CV+)
- Multi-Devises & Écarts de Conversion Automatiques (476000 Actif / 477000 Passif / 666000 / 766000)
- Consolidation Multi-Entités (Agrégation de tous les Dossiers du cabinet + Éliminations Intercompagnies)
- Conformité LAB / KYC (Lutte Anti-Blanchiment / Registre des Bénéficiaires Effectifs OEC)
"""
from sqlalchemy.orm import Session
from ..database import get_or_create, take_write_lock
from ..models import Company, ExpenseReport, FiscalYear, FxOperation, LabAssessment
from ..schemas import JournalEntryCreate
from .accounting import compute_financial_statements, create_journal_entry

# Barème fiscal français IK (tranche ≤ 5 000 km)
IK_RATES_BY_CV = {3: 0.529, 4: 0.606, 5: 0.636, 6: 0.665, 7: 0.697}


def compute_ik_amount(km: float, cv: int) -> float:
    cv_clamped = max(3, min(7, cv))
    return round(km * IK_RATES_BY_CV[cv_clamped], 2)


def book_expense_report(db: Session, company_id: int, report_id: int) -> dict:
    take_write_lock(db, company_id)
    rep = (
        db.query(ExpenseReport)
        .filter(ExpenseReport.id == report_id, ExpenseReport.company_id == company_id)
        .populate_existing()
        .first()
    )
    if rep.status == "COMPTABILISE":
        return {"already_booked": True, "linked_entry_id": rep.linked_entry_id}

    ht = round(rep.amount_ttc - rep.tva_recoverable, 2)
    acc = "625100" if rep.expense_type in ("IK", "TRANSPORT", "PEAGE") else "625600"
    lines = [{"account_num": acc, "line_label": f"NDF {rep.employee_name} — {rep.description}", "debit": ht, "credit": 0.0}]
    if rep.tva_recoverable > 0:
        lines.append({"account_num": "445660", "line_label": f"TVA récupérable NDF {rep.employee_name}", "debit": rep.tva_recoverable, "credit": 0.0})
    lines.append({"account_num": "421000", "line_label": f"Remboursement NDF {rep.employee_name}", "debit": 0.0, "credit": rep.amount_ttc})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=rep.fiscal_year_id,
            journal_code="OD",
            ecriture_date=rep.report_date,
            piece_ref=f"NDF-{rep.id:04d}",
            piece_date=rep.report_date,
            label=f"Note de frais {rep.employee_name} ({rep.expense_type})",
            validate_immediately=False,
            source="NDF",
            lines=lines,
        ),
        commit=False,
    )
    rep.status = "COMPTABILISE"
    rep.linked_entry_id = entry.id
    db.commit()
    return {"ecriture_num": entry.ecriture_num, "amount_ttc": rep.amount_ttc}


def compute_fx_revaluation(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    ops = (
        db.query(FxOperation)
        .filter(FxOperation.company_id == company_id, FxOperation.fiscal_year_id == fiscal_year_id)
        .all()
    )
    items = []
    total_476 = 0.0  # Perte latente (Actif)
    total_477 = 0.0  # Gain latent (Passif)
    for o in ops:
        eur_booking = round(o.amount_fx / o.booking_rate, 2)
        eur_closing = round(o.amount_fx / o.closing_rate, 2)
        diff = round(eur_closing - eur_booking, 2)
        if o.op_type == "CREANCE_CLIENT":
            # Si EUR augmente -> gain latent (477), si EUR baisse -> perte latente (476)
            latent_loss = abs(diff) if diff < 0 else 0.0
            latent_gain = diff if diff > 0 else 0.0
        else:
            # Dette fournisseur : si EUR augmente -> perte latente (476), si EUR baisse -> gain latent (477)
            latent_loss = diff if diff > 0 else 0.0
            latent_gain = abs(diff) if diff < 0 else 0.0
        total_476 = round(total_476 + latent_loss, 2)
        total_477 = round(total_477 + latent_gain, 2)
        items.append({
            "id": o.id,
            "op_type": o.op_type,
            "reference": o.reference,
            "counterparty": o.counterparty,
            "currency": o.currency,
            "amount_fx": o.amount_fx,
            "booking_rate": o.booking_rate,
            "closing_rate": o.closing_rate,
            "eur_booking": eur_booking,
            "eur_closing": eur_closing,
            "ecart_476_perte_latente": latent_loss,
            "ecart_477_gain_latent": latent_gain,
        })
    return {
        "total_476_perte_latente": total_476,
        "total_477_gain_latent": total_477,
        "operations": items,
    }


def book_fx_conversion_entries(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    reval = compute_fx_revaluation(db, company_id, fiscal_year_id)
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    created = []
    if reval["total_476_perte_latente"] > 0:
        e = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fiscal_year_id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"FX-476-{fy.millesime}",
                piece_date=fy.end_date,
                label="Écart de conversion Actif (476) — Pertes latentes de change",
                validate_immediately=False,
                source="FX",
                lines=[
                    {"account_num": "476000", "line_label": "Écart de conversion Actif", "debit": reval["total_476_perte_latente"], "credit": 0.0},
                    {"account_num": "411000", "line_label": "Ajustement créances/dettes devises", "debit": 0.0, "credit": reval["total_476_perte_latente"]},
                ],
            ),
        )
        created.append(e.ecriture_num)
    if reval["total_477_gain_latent"] > 0:
        e = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fiscal_year_id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"FX-477-{fy.millesime}",
                piece_date=fy.end_date,
                label="Écart de conversion Passif (477) — Gains latents de change",
                validate_immediately=False,
                source="FX",
                lines=[
                    {"account_num": "411000", "line_label": "Ajustement créances/dettes devises", "debit": reval["total_477_gain_latent"], "credit": 0.0},
                    {"account_num": "477000", "line_label": "Écart de conversion Passif", "debit": 0.0, "credit": reval["total_477_gain_latent"]},
                ],
            ),
        )
        created.append(e.ecriture_num)
    return {"created_entries": created, "total_476": reval["total_476_perte_latente"], "total_477": reval["total_477_gain_latent"]}


def compute_group_consolidation(db: Session, millesime: int = 2025, intercompany_elim: float = 0.0) -> dict:
    companies = db.query(Company).order_by(Company.id.asc()).all()
    entities = []
    tot_ca = 0.0
    tot_ebe = 0.0
    tot_rn = 0.0
    tot_actif = 0.0
    tot_cp = 0.0
    tot_cash = 0.0

    for c in companies:
        fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == c.id, FiscalYear.millesime == millesime)
            .first()
        )
        if not fy:
            continue
        s = compute_financial_statements(db, c.id, fy.id)
        ca = s["compte_de_resultat"]["chiffre_affaires"]
        ebe = s["sig"]["ebe"]
        rn = s["compte_de_resultat"]["resultat_net"]
        actif = s["bilan"]["actif"]["total_actif"]
        cp = s["bilan"]["passif"]["total_capitaux_propres"]
        cash = s["bilan"]["actif"]["disponibilites"]
        tot_ca += ca
        tot_ebe += ebe
        tot_rn += rn
        tot_actif += actif
        tot_cp += cp
        tot_cash += cash
        entities.append({
            "company_id": c.id,
            "name": c.name,
            "siren": c.siren,
            "tax_regime": c.tax_regime,
            "chiffre_affaires": ca,
            "ebe": ebe,
            "resultat_net": rn,
            "total_actif": actif,
            "capitaux_propres": cp,
            "tresorerie": cash,
        })

    return {
        "millesime": millesime,
        "entities_count": len(entities),
        "intercompany_eliminations": round(intercompany_elim, 2),
        "consolidated": {
            "chiffre_affaires": round(tot_ca - intercompany_elim, 2),
            "ebe": round(tot_ebe, 2),
            "resultat_net": round(tot_rn, 2),
            "total_actif": round(tot_actif - intercompany_elim, 2),
            "capitaux_propres": round(tot_cp, 2),
            "tresorerie": round(tot_cash, 2),
        },
        "entities": entities,
    }


def get_or_create_lab(db: Session, company_id: int) -> LabAssessment:
    query = db.query(LabAssessment).filter(LabAssessment.company_id == company_id)
    return get_or_create(db, company_id, query, lambda: LabAssessment(company_id=company_id))
