"""
Pack Différenciateurs Internationaux & Gouvernance Cabinet :
- Notes de Frais & Indemnités Kilométriques (Barème fiscal français 3 tranches 3CV à 7CV+ & majoration +20 % électrique)
- Multi-Devises & Écarts de Conversion Automatiques (476000 Actif / 477000 Passif, 411000 vs 401000, provision obligatoire 686500/151500 PCG art. 420-5)
- Consolidation Multi-Entités (Agrégation de tous les Dossiers du cabinet + Éliminations Intercompagnies)
- Conformité LAB / KYC (Lutte Anti-Blanchiment / Registre des Bénéficiaires Effectifs OEC)
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..database import get_or_create, take_write_lock
from ..models import Account, Company, ExpenseReport, FiscalYear, FxOperation, JournalEntry, LabAssessment
from ..schemas import JournalEntryCreate
from .accounting import compute_financial_statements, create_journal_entry
from .paf import append_audit_block

# Barème fiscal français IK officiel (arrêté 27/03/2023 reconduit)
IK_T1_RATE = {3: 0.529, 4: 0.606, 5: 0.636, 6: 0.665, 7: 0.697}  # <= 5 000 km
IK_T2_RATE = {3: 0.316, 4: 0.340, 5: 0.357, 6: 0.374, 7: 0.394}  # 5 001 à 20 000 km
IK_T2_FIXED = {3: 1065.0, 4: 1330.0, 5: 1395.0, 6: 1457.0, 7: 1515.0}
IK_T3_RATE = {3: 0.370, 4: 0.407, 5: 0.427, 6: 0.447, 7: 0.470}  # > 20 000 km


def _ensure_gov_account(db: Session, company_id: int, number: str, label: str, category: str = "TIERS") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number and number[0].isdigit() else 4
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


def compute_ik_amount(km: float, cv: int, is_electric: bool = False) -> float:
    d = max(0.0, float(km or 0.0))
    cv_c = max(3, min(7, int(cv or 5)))
    if d <= 5000.0:
        amt = d * IK_T1_RATE[cv_c]
    elif d <= 20000.0:
        amt = d * IK_T2_RATE[cv_c] + IK_T2_FIXED[cv_c]
    else:
        amt = d * IK_T3_RATE[cv_c]
    if is_electric:
        amt *= 1.20
    return round(amt, 2)


def book_expense_report(db: Session, company_id: int, report_id: int) -> dict:
    take_write_lock(db, company_id)
    rep = (
        db.query(ExpenseReport)
        .filter(ExpenseReport.id == report_id, ExpenseReport.company_id == company_id)
        .populate_existing()
        .first()
    )
    if not rep:
        raise HTTPException(status_code=404, detail="Note de frais introuvable.")
    if rep.status == "COMPTABILISE":
        return {"already_booked": True, "linked_entry_id": rep.linked_entry_id}

    fy = db.query(FiscalYear).filter(FiscalYear.id == rep.fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : comptabilisation NDF interdite.")

    ht = round(rep.amount_ttc - rep.tva_recoverable, 2)
    acc = "625100" if rep.expense_type in ("IK", "TRANSPORT", "PEAGE") else "625600"
    _ensure_gov_account(db, company_id, acc, "Voyages, déplacements & missions", "CHARGES")
    _ensure_gov_account(db, company_id, "421000", "Personnel - Rémunérations & NDF dues", "TIERS")
    lines = [{"account_num": acc, "line_label": f"NDF {rep.employee_name} — {rep.description}", "debit": ht, "credit": 0.0}]
    if rep.tva_recoverable > 0:
        _ensure_gov_account(db, company_id, "445660", "TVA déductible sur autres biens et services", "TIERS")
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
    append_audit_block(
        db,
        company_id,
        event_type="BOOK_EXPENSE_REPORT",
        reference=entry.ecriture_num,
        payload={"report_id": rep.id, "employee": rep.employee_name, "type": rep.expense_type, "amount_ttc": rep.amount_ttc},
    )
    db.commit()
    return {"ecriture_num": entry.ecriture_num, "amount_ttc": rep.amount_ttc}


def compute_fx_revaluation(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    ops = (
        db.query(FxOperation)
        .filter(FxOperation.company_id == company_id, FxOperation.fiscal_year_id == fiscal_year_id)
        .all()
    )
    items = []
    total_476 = 0.0
    total_477 = 0.0
    total_476_client = 0.0
    total_476_supplier = 0.0
    total_477_client = 0.0
    total_477_supplier = 0.0
    for o in ops:
        if (o.booking_rate or 0.0) <= 0 or (o.closing_rate or 0.0) <= 0:
            continue
        eur_booking = round(o.amount_fx / o.booking_rate, 2)
        eur_closing = round(o.amount_fx / o.closing_rate, 2)
        diff = round(eur_closing - eur_booking, 2)
        if o.op_type == "CREANCE_CLIENT":
            latent_loss = abs(diff) if diff < 0 else 0.0
            latent_gain = diff if diff > 0 else 0.0
            total_476_client = round(total_476_client + latent_loss, 2)
            total_477_client = round(total_477_client + latent_gain, 2)
        else:
            latent_loss = diff if diff > 0 else 0.0
            latent_gain = abs(diff) if diff < 0 else 0.0
            total_476_supplier = round(total_476_supplier + latent_loss, 2)
            total_477_supplier = round(total_477_supplier + latent_gain, 2)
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
            "counterpart_account": "411000" if o.op_type == "CREANCE_CLIENT" else "401000",
        })
    return {
        "total_476_perte_latente": total_476,
        "total_477_gain_latent": total_477,
        "total_476_client": total_476_client,
        "total_476_supplier": total_476_supplier,
        "total_477_client": total_477_client,
        "total_477_supplier": total_477_supplier,
        "provision_1515_required": total_476,
        "operations": items,
    }


def book_fx_conversion_entries(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    take_write_lock(db, company_id)  # avant de chercher des écritures existantes : un double clic les passerait deux fois
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).populate_existing().first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : comptabilisation des écarts de conversion interdite.")

    existing = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.piece_ref.in_([f"FX-476-{fy.millesime}", f"FX-477-{fy.millesime}", f"FX-PROV-{fy.millesime}"]),
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"Les OD d'écarts de conversion {fy.millesime} ont déjà été comptabilisées ({existing.ecriture_num}).",
        )

    reval = compute_fx_revaluation(db, company_id, fiscal_year_id)
    created = []
    if reval["total_476_perte_latente"] > 0:
        _ensure_gov_account(db, company_id, "476000", "Différences de conversion - Actif", "TIERS")
        lines_476 = [
            {"account_num": "476000", "line_label": "Écart de conversion Actif", "debit": reval["total_476_perte_latente"], "credit": 0.0},
        ]
        if reval["total_476_client"] > 0:
            _ensure_gov_account(db, company_id, "411000", "Clients", "TIERS")
            lines_476.append({"account_num": "411000", "line_label": "Ajustement créances clients devises", "debit": 0.0, "credit": reval["total_476_client"]})
        if reval["total_476_supplier"] > 0:
            _ensure_gov_account(db, company_id, "401000", "Fournisseurs", "TIERS")
            lines_476.append({"account_num": "401000", "line_label": "Ajustement dettes fournisseurs devises", "debit": 0.0, "credit": reval["total_476_supplier"]})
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
                lines=lines_476,
            ),
            commit=False,
        )
        created.append(e.ecriture_num)

        # PCG art. 420-5 : Provision obligatoire pour perte de change latente (686500 / 151500)
        _ensure_gov_account(db, company_id, "686500", "Dotations aux provisions financières", "CHARGES")
        _ensure_gov_account(db, company_id, "151500", "Provisions pour pertes de change", "PASSIF")
        ep = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fiscal_year_id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"FX-PROV-{fy.millesime}",
                piece_date=fy.end_date,
                label="Provision pour pertes de change (PCG art. 420-5)",
                validate_immediately=False,
                source="FX",
                lines=[
                    {"account_num": "686500", "line_label": "Dotation provision perte de change", "debit": reval["total_476_perte_latente"], "credit": 0.0},
                    {"account_num": "151500", "line_label": "Provision pour pertes de change", "debit": 0.0, "credit": reval["total_476_perte_latente"]},
                ],
            ),
            commit=False,
        )
        created.append(ep.ecriture_num)

    if reval["total_477_gain_latent"] > 0:
        _ensure_gov_account(db, company_id, "477000", "Différences de conversion - Passif", "TIERS")
        lines_477 = []
        if reval["total_477_client"] > 0:
            _ensure_gov_account(db, company_id, "411000", "Clients", "TIERS")
            lines_477.append({"account_num": "411000", "line_label": "Ajustement créances clients devises", "debit": reval["total_477_client"], "credit": 0.0})
        if reval["total_477_supplier"] > 0:
            _ensure_gov_account(db, company_id, "401000", "Fournisseurs", "TIERS")
            lines_477.append({"account_num": "401000", "line_label": "Ajustement dettes fournisseurs devises", "debit": reval["total_477_supplier"], "credit": 0.0})
        lines_477.append({"account_num": "477000", "line_label": "Écart de conversion Passif", "debit": 0.0, "credit": reval["total_477_gain_latent"]})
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
                lines=lines_477,
            ),
            commit=False,
        )
        created.append(e.ecriture_num)

    if created:
        append_audit_block(
            db,
            company_id,
            event_type="FX_REVALUATION",
            reference=f"FX-{fy.millesime}",
            payload={"created_entries": created, "total_476": reval["total_476_perte_latente"], "total_477": reval["total_477_gain_latent"]},
        )
        db.commit()
    return {
        "created_entries": created,
        "total_476": reval["total_476_perte_latente"],
        "total_477": reval["total_477_gain_latent"],
        "provision_1515": reval["total_476_perte_latente"],
    }


def compute_group_consolidation(db: Session, millesime: int = 2025, intercompany_elim: float = 0.0) -> dict:
    elim = max(0.0, float(intercompany_elim or 0.0))
    companies = db.query(Company).order_by(Company.id.asc()).all()
    entities = []
    tot_ca = 0.0
    tot_ebe = 0.0
    tot_rn = 0.0
    tot_actif = 0.0
    tot_passif = 0.0
    tot_cp = 0.0
    tot_dettes_fin = 0.0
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
        passif = s["bilan"]["passif"]["total_passif"]
        cp = s["bilan"]["passif"]["total_capitaux_propres"]
        dettes_fin = s["bilan"]["passif"]["dettes_financieres"]
        cash = s["bilan"]["actif"]["disponibilites"]
        tot_ca += ca
        tot_ebe += ebe
        tot_rn += rn
        tot_actif += actif
        tot_passif += passif
        tot_cp += cp
        tot_dettes_fin += dettes_fin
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
            "total_passif": passif,
            "capitaux_propres": cp,
            "dettes_financieres": dettes_fin,
            "tresorerie": cash,
        })

    return {
        "millesime": millesime,
        "entities_count": len(entities),
        "intercompany_eliminations": round(elim, 2),
        "consolidated": {
            "chiffre_affaires": round(tot_ca - elim, 2),
            "ebe": round(tot_ebe, 2),
            "resultat_net": round(tot_rn, 2),
            "total_actif": round(tot_actif - elim, 2),
            "total_passif": round(tot_passif - elim, 2),
            "capitaux_propres": round(tot_cp, 2),
            "dettes_financieres": round(tot_dettes_fin, 2),
            "tresorerie": round(tot_cash, 2),
        },
        "entities": entities,
    }


def get_or_create_lab(db: Session, company_id: int) -> LabAssessment:
    query = db.query(LabAssessment).filter(LabAssessment.company_id == company_id)
    return get_or_create(db, company_id, query, lambda: LabAssessment(company_id=company_id))
