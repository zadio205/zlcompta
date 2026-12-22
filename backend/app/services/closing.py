"""
Moteur de Clôture d'Exercice Réelle, Affectation du Résultat & Génération des À-Nouveaux N+1 :
- Contrôles pré-clôture bloquants (Balance équilibrée, FEC 18 col. conforme, Chaîne PAF SHA-256 intacte)
- Validation & scellement définitif PAF de toutes les Écritures Ouvertes
- Verrouillage définitif de l'exercice (`is_closed = True`)
- Création automatique de l'Exercice N+1 + Journal d'À-Nouveaux (`AN`) reprenant les soldes classes 1 à 5
- Affectation du résultat (Réserve légale 5% plafonnée à 10% capital, Autres réserves, RAN, Dividendes 457000)
"""
from datetime import date, datetime
from typing import Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..millesimes import get_millesime
from ..models import Company, FiscalYear, JournalEntry
from ..schemas import JournalEntryCreate
from .accounting import compute_financial_statements, compute_trial_balance, create_journal_entry, validate_entry
from .fec import generate_fec
from .paf import append_audit_block, verify_audit_chain


def check_pre_closing(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    _, _, fec_report = generate_fec(db, company_id, fiscal_year_id)
    paf = verify_audit_chain(db, company_id)
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    open_entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.status != "VALIDE",
        )
        .count()
    )
    checks = [
        {"code": "BALANCE", "label": "Équilibre Bilan Actif = Passif", "ok": abs(stmts["bilan"]["ecart_equilibre"]) < 0.05},
        {"code": "FEC", "label": "FEC sans erreur bloquante (18 colonnes)", "ok": not fec_report["errors"]},
        {"code": "PAF", "label": "Intégrité Chaîne PAF SHA-256", "ok": paf["is_intact"]},
    ]
    can_close = all(c["ok"] for c in checks) and not fy.is_closed
    return {
        "fiscal_year_id": fy.id,
        "is_closed": fy.is_closed,
        "open_entries_to_seal": open_entries,
        "resultat_net": stmts["compte_de_resultat"]["resultat_net"],
        "checks": checks,
        "can_close": can_close,
    }


def close_fiscal_year_and_open_next(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    reserve_legale_pct: float = 5.0,
    dividendes_amount: float = 0.0,
    actor_name: Optional[str] = None,
    actor_role: str = "EXPERT_COMPTABLE",
) -> dict:
    if actor_role != "EXPERT_COMPTABLE":
        raise HTTPException(status_code=403, detail="Seul le rôle Expert-Comptable est autorisé à clôturer un exercice.")

    # Une seule clôture à la fois, enregistrée d'un bloc : tout passe, ou rien ne change
    take_write_lock(db, company_id)
    db.expire_all()
    pre = check_pre_closing(db, company_id, fiscal_year_id)
    if pre["is_closed"]:
        raise HTTPException(status_code=400, detail="Cet exercice est déjà clôturé.")
    if not pre["can_close"]:
        raise HTTPException(status_code=400, detail="Contrôles pré-clôture en échec : impossible de clôturer.")

    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()

    # 1. Valider & sceller toutes les Écritures Ouvertes
    open_entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.status != "VALIDE",
        )
        .order_by(JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
        .all()
    )
    for e in open_entries:
        validate_entry(db, company_id, e.id, commit=False)

    # 2. Calcul de la balance de clôture classes 1..5 + résultat net
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    resultat_net = stmts["compte_de_resultat"]["resultat_net"]

    # 3. Verrouiller l'exercice N
    fy.is_closed = True
    fy.closed_at = datetime.utcnow()
    append_audit_block(
        db,
        company_id=company_id,
        event_type="CLOTURE_EXERCICE",
        reference=f"CLOTURE-{fy.millesime}",
        payload={"fiscal_year": fy.label, "resultat_net": resultat_net, "sealed_entries": len(open_entries)},
        actor_name=actor_name,
        actor_role=actor_role,
    )

    # 4. Créer ou récupérer l'exercice N+1
    next_year = fy.millesime + 1
    next_fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == next_year)
        .first()
    )
    if not next_fy:
        m_cfg = get_millesime(next_year)
        next_fy = FiscalYear(
            company_id=company_id,
            label=f"Exercice {next_year}",
            millesime=next_year,
            start_date=date(next_year, 1, 1),
            end_date=date(next_year, 12, 31),
            is_closed=False,
            pcg_version=m_cfg["pcg_version"],
        )
        db.add(next_fy)
        db.flush()

    # 5. Générer le journal d'À-Nouveaux (AN) sur N+1 (reprise classes 1 à 5 + résultat en 120000/129000)
    an_lines = []
    for r in balance:
        if r["account_class"] in (1, 2, 3, 4, 5) and abs(r["solde_net"]) >= 0.01:
            an_lines.append({
                "account_num": r["account_num"],
                "line_label": f"À-Nouveau {r['account_label']}",
                "debit": r["solde_debiteur"],
                "credit": r["solde_crediteur"],
            })
    if abs(resultat_net) >= 0.01:
        an_lines.append({
            "account_num": "120000" if resultat_net > 0 else "129000",
            "line_label": f"Résultat exercice {fy.millesime} à affecter",
            "debit": abs(resultat_net) if resultat_net < 0 else 0.0,
            "credit": resultat_net if resultat_net > 0 else 0.0,
        })

    an_entry = None
    if len(an_lines) >= 2:
        an_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=next_fy.id,
                journal_code="AN",
                ecriture_date=next_fy.start_date,
                piece_ref=f"AN-{next_year}",
                piece_date=next_fy.start_date,
                label=f"À-Nouveaux automatiques issus de {fy.label}",
                validate_immediately=True,
                source="CLOTURE",
                lines=an_lines,
            ),
            commit=False,
        )

    # 6. Affectation du résultat sur N+1 (si bénéfice > 0)
    aff_entry = None
    if resultat_net > 0:
        plafond_res_leg = round(company.capital_social * 0.10, 2)
        res_leg_actuelle = stmts["bilan"]["passif"]["reserves"]
        dot_res_leg = round(min(max(0.0, plafond_res_leg - res_leg_actuelle), resultat_net * (reserve_legale_pct / 100.0)), 2)
        div = round(min(max(0.0, resultat_net - dot_res_leg), max(0.0, dividendes_amount)), 2)
        ran = round(resultat_net - dot_res_leg - div, 2)
        aff_lines = [{"account_num": "120000", "line_label": f"Affectation résultat {fy.millesime}", "debit": resultat_net, "credit": 0.0}]
        if dot_res_leg > 0:
            aff_lines.append({"account_num": "106100", "line_label": "Dotation réserve légale (5%)", "debit": 0.0, "credit": dot_res_leg})
        if div > 0:
            aff_lines.append({"account_num": "457000", "line_label": "Dividendes attribués aux associés", "debit": 0.0, "credit": div})
        if ran > 0:
            aff_lines.append({"account_num": "110000", "line_label": "Report à nouveau créditeur", "debit": 0.0, "credit": ran})
        aff_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=next_fy.id,
                journal_code="OD",
                ecriture_date=date(next_year, 6, 30),
                piece_ref=f"AGO-{next_year}",
                piece_date=date(next_year, 6, 30),
                label=f"Affectation du résultat {fy.millesime} (AGO)",
                validate_immediately=False,
                source="CLOTURE",
                lines=aff_lines,
            ),
            commit=False,
        )

    db.commit()
    return {
        "closed_fiscal_year": fy.label,
        "next_fiscal_year_id": next_fy.id,
        "next_fiscal_year_label": next_fy.label,
        "an_ecriture_num": an_entry.ecriture_num if an_entry else None,
        "affectation_ecriture_num": aff_entry.ecriture_num if aff_entry else None,
        "resultat_net": resultat_net,
    }
