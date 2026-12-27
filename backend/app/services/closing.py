"""
Moteur de Clôture d'Exercice Réelle, Affectation du Résultat & Génération des À-Nouveaux N+1 :
- Contrôles pré-clôture bloquants (Balance équilibrée, FEC 18 col. conforme, Chaîne PAF SHA-256 intacte)
- Validation & scellement définitif PAF de toutes les Écritures Ouvertes
- Verrouillage définitif de l'exercice (`is_closed = True`)
- Création automatique de l'Exercice N+1 + Journal d'À-Nouveaux (`AN`) reprenant les soldes classes 1 à 5, tiers par tiers
- Affectation du résultat : jamais automatique, sur demande après la décision de l'assemblée (Réserve légale, RAN, Dividendes)
"""
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..millesimes import get_millesime
from ..models import Company, EntryLine, FiscalYear, JournalEntry
from ..schemas import JournalEntryCreate
from .accounting import compute_financial_statements, compute_trial_balance, create_journal_entry, validate_all_open_entries
from .fec import generate_fec
from .paf import append_audit_block, verify_audit_chain


# Seules ces sociétés doivent doter une réserve légale (art. L232-10 du code de commerce)
_LEGAL_RESERVE_FORMS = {"SA", "SAS", "SASU", "SARL", "EURL", "SELARL", "SELAS", "SCA"}
_AUX_KEY = Tuple[str, str]


def _next_period(fy: FiscalYear) -> Tuple[date, date]:
    """Exercice suivant : du lendemain de la clôture, pour douze mois."""
    start = fy.end_date + timedelta(days=1)
    try:
        end = start.replace(year=start.year + 1) - timedelta(days=1)
    except ValueError:  # clôture un 28 février, suivie d'un 29
        end = date(start.year + 1, 2, 28)
    return start, end


def _find_next_fiscal_year(db: Session, fy: FiscalYear) -> Optional[FiscalYear]:
    """Exercice N+1 déjà ouvert. Refuse un exercice qui laisserait un trou ou un chevauchement avec N."""
    start, end = _next_period(fy)
    later = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == fy.company_id, FiscalYear.id != fy.id, FiscalYear.end_date > fy.end_date)
        .order_by(FiscalYear.start_date.asc())
        .first()
    )
    if not later or later.start_date == start:
        return later
    has_entries = db.query(JournalEntry.id).filter(JournalEntry.fiscal_year_id == later.id).first() is not None
    if has_entries or later.is_closed:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{later.label} commence le {later.start_date:%d/%m/%Y}, alors que l'exercice à clôturer se termine le "
                f"{fy.end_date:%d/%m/%Y}. Corrigez les dates de l'exercice suivant avant de clôturer."
            ),
        )
    later.start_date, later.end_date, later.millesime, later.label = start, end, end.year, f"Exercice {end.year}"
    return later


def balance_by_auxiliary(db: Session, fiscal_year_id: int, journal_codes: tuple = ()) -> Dict[_AUX_KEY, dict]:
    """Soldes des classes 1 à 5 par compte et par tiers."""
    q = (
        db.query(
            EntryLine.account_num,
            func.coalesce(EntryLine.comp_aux_num, ""),
            func.max(EntryLine.account_label),
            func.max(EntryLine.comp_aux_lib),
            func.sum(EntryLine.debit - EntryLine.credit),
        )
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.fiscal_year_id == fiscal_year_id)
        .group_by(EntryLine.account_num, func.coalesce(EntryLine.comp_aux_num, ""))
    )
    if journal_codes:
        q = q.filter(JournalEntry.journal_code.in_(journal_codes))
    return {
        (num, aux): {"account_label": label or num, "aux_label": aux_lib or "", "net": round(net or 0.0, 2)}
        for num, aux, label, aux_lib, net in q.all()
        if num[:1] in ("1", "2", "3", "4", "5")
    }


def _opening_lines(db: Session, fy: FiscalYear, next_fy: FiscalYear, resultat_net: float) -> List[dict]:
    """
    À-nouveaux à passer sur N+1, tiers par tiers. Ceux déjà présents (FEC importé, saisie provisoire) sont déduits :
    seule la différence est reprise, pour ne jamais compter deux fois le même solde.
    """
    target = balance_by_auxiliary(db, fy.id)
    if abs(resultat_net) >= 0.01:
        key = ("120000" if resultat_net > 0 else "129000", "")
        slot = target.setdefault(key, {"account_label": f"Résultat exercice {fy.millesime} à affecter", "aux_label": "", "net": 0.0})
        slot["net"] = round(slot["net"] - resultat_net, 2)
    already = balance_by_auxiliary(db, next_fy.id, journal_codes=("AN", "RAN"))
    lines = []
    for key in sorted(set(target) | set(already)):
        info = target.get(key) or already[key]
        net = round((target[key]["net"] if key in target else 0.0) - (already[key]["net"] if key in already else 0.0), 2)
        if abs(net) < 0.01:
            continue
        lines.append({
            "account_num": key[0],
            "comp_aux_num": key[1],
            "comp_aux_lib": info["aux_label"],
            "line_label": f"À-Nouveau {info['aux_label'] or info['account_label']}"[:200],
            "debit": net if net > 0 else 0.0,
            "credit": -net if net < 0 else 0.0,
        })
    return lines


def check_pre_closing(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    _, _, fec_report = generate_fec(db, company_id, fiscal_year_id)
    paf = verify_audit_chain(db, company_id)
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    bal = compute_trial_balance(db, company_id, fiscal_year_id)
    solde_471 = round(sum(r["solde_net"] for r in bal if r["account_num"].startswith("471")), 2)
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
        {"code": "ATTENTE_471", "label": "Comptes d'attente 471 soldés", "ok": abs(solde_471) < 0.01},
    ]
    unclassified = stmts["bilan"]["comptes_non_classes"]
    if unclassified:
        nums = ", ".join(c["account_num"] for c in unclassified[:5])
        checks[0]["label"] += f" (comptes hors plan comptable à corriger : {nums})"
    can_close = all(c["ok"] for c in checks) and not fy.is_closed
    return {
        "fiscal_year_id": fy.id,
        "is_closed": fy.is_closed,
        "open_entries_to_seal": open_entries,
        "resultat_net": stmts["compte_de_resultat"]["resultat_net"],
        "checks": checks,
        "next_start_date": str(_next_period(fy)[0]),
        "next_end_date": str(_next_period(fy)[1]),
        "result_allocated": fy.is_closed and allocation_entry(db, fy) is not None,
        "can_close": can_close,
    }


def close_fiscal_year_and_open_next(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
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

    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    next_fy = _find_next_fiscal_year(db, fy)  # avant tout scellement : un refus ne doit rien laisser à moitié fait

    # 1. Valider & sceller toutes les Écritures Ouvertes
    sealed = validate_all_open_entries(db, fy)

    # 2. Résultat net de l'exercice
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
        payload={"fiscal_year": fy.label, "resultat_net": resultat_net, "sealed_entries": sealed},
        actor_name=actor_name,
        actor_role=actor_role,
    )

    # 4. Ouvrir l'exercice N+1, au lendemain de la clôture
    if not next_fy:
        start, end = _next_period(fy)
        next_fy = FiscalYear(
            company_id=company_id,
            label=f"Exercice {end.year}",
            millesime=end.year,
            start_date=start,
            end_date=end,
            is_closed=False,
            pcg_version=get_millesime(end.year)["pcg_version"],
        )
        db.add(next_fy)
        db.flush()

    # 5. Générer le journal d'À-Nouveaux (AN) sur N+1 (classes 1 à 5 par tiers + résultat en 120000/129000)
    an_lines = _opening_lines(db, fy, next_fy, resultat_net)

    an_entry = None
    if len(an_lines) >= 2:
        an_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=next_fy.id,
                journal_code="AN",
                ecriture_date=next_fy.start_date,
                piece_ref=f"AN-{next_fy.millesime}",
                piece_date=next_fy.start_date,
                label=f"À-Nouveaux automatiques issus de {fy.label}",
                validate_immediately=True,
                source="CLOTURE",
                lines=an_lines,
            ),
            commit=False,
            ignore_vat_lock=True,  # la TVA du premier mois peut déjà être déclarée
        )

    db.commit()
    return {
        "closed_fiscal_year": fy.label,
        "next_fiscal_year_id": next_fy.id,
        "next_fiscal_year_label": next_fy.label,
        "next_start_date": str(next_fy.start_date),
        "next_end_date": str(next_fy.end_date),
        "an_ecriture_num": an_entry.ecriture_num if an_entry else None,
        "resultat_net": resultat_net,
    }


def allocation_entry(db: Session, fy: FiscalYear) -> Optional[JournalEntry]:
    """Affectation déjà passée pour cet exercice (hors extourne)."""
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == fy.company_id,
            JournalEntry.source.in_(("AFFECTATION", "CLOTURE")),
            JournalEntry.piece_ref.in_((f"AFF-{fy.millesime}", f"AGO-{fy.millesime + 1}")),
        )
        .first()
    )


def plan_allocation(
    resultat: float,
    legal_form: str,
    capital: float,
    credit_of: Callable[[str], float],
    dividendes: float = 0.0,
    autres_reserves: float = 0.0,
    reserve_legale_pct: float = 5.0,
) -> dict:
    """
    Répartition du résultat : pertes antérieures, réserve légale jusqu'à 10 % du capital, autres réserves, dividendes, et le
    reste en report à nouveau. `credit_of(racine)` donne le solde créditeur d'un compte avant l'affectation. Les montants par
    compte (`amounts`) sont positifs au crédit.
    """
    dividendes, autres_reserves = round(dividendes, 2), round(autres_reserves, 2)
    if dividendes < 0 or autres_reserves < 0 or not 0 <= reserve_legale_pct <= 100:
        raise HTTPException(status_code=400, detail="Dividendes et réserves doivent être positifs.")
    amounts: Dict[str, float] = defaultdict(float)
    dot_reserve = pertes_imputees = 0.0
    ran_anterieur = max(0.0, credit_of("110"))
    if resultat < 0:
        if dividendes > 0 or autres_reserves > 0:
            raise HTTPException(status_code=400, detail="Aucun dividende ne peut être pris sur une perte.")
        distribuable = 0.0
        amounts["129000"] += -resultat
        amounts["119000"] -= -resultat
    else:
        pertes = max(0.0, -credit_of("119"))
        pertes_imputees = min(pertes, resultat)
        benefice_net_pertes = round(max(0.0, resultat - pertes), 2)
        if (legal_form or "").upper() in _LEGAL_RESERVE_FORMS:
            plafond = round(float(capital or 0.0) * 0.10, 2)
            dot_reserve = round(min(max(0.0, plafond - credit_of("1061")), benefice_net_pertes * reserve_legale_pct / 100.0), 2)
        distribuable = round(benefice_net_pertes - dot_reserve + ran_anterieur, 2)
        if dividendes + autres_reserves > distribuable + 0.009:
            raise HTTPException(
                status_code=400,
                detail=f"Dividendes et autres réserves supérieurs au bénéfice distribuable ({distribuable:.2f} € après pertes antérieures et réserve légale).",
            )
        amounts["120000"] -= resultat
        amounts["119000"] += pertes_imputees
        amounts["106100"] += dot_reserve
        amounts["106800"] += autres_reserves
        amounts["457000"] += dividendes
        amounts["110000"] += round(benefice_net_pertes - dot_reserve - autres_reserves - dividendes, 2)
    return {
        "amounts": {num: round(amt, 2) for num, amt in amounts.items() if abs(amt) >= 0.01},
        "reserve_legale": dot_reserve,
        "autres_reserves": autres_reserves,
        "dividendes": dividendes,
        "pertes_imputees": round(pertes_imputees, 2),
        "report_a_nouveau": round(amounts["110000"] + amounts["119000"], 2),
        "ran_anterieur": ran_anterieur,
        "distribuable": distribuable,
    }


def allocate_result(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    assembly_date: date,
    dividendes_amount: float = 0.0,
    reserve_legale_pct: float = 5.0,
    actor_role: str = "EXPERT_COMPTABLE",
    autres_reserves: float = 0.0,
) -> dict:
    """
    Affecte le résultat d'un exercice clôturé, à la date de l'assemblée qui l'a décidé (écriture en brouillard) :
    la répartition est celle de `plan_allocation`.
    """
    if actor_role != "EXPERT_COMPTABLE":
        raise HTTPException(status_code=403, detail="Seul le rôle Expert-Comptable est autorisé à affecter le résultat.")
    # Deux demandes simultanées (double clic) : la seconde attend, puis voit l'écriture de la première
    take_write_lock(db, company_id)
    db.expire_all()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if not fy.is_closed:
        raise HTTPException(status_code=400, detail="Clôturez l'exercice avant d'affecter son résultat.")
    existing = allocation_entry(db, fy)
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"Le résultat {fy.millesime} est déjà affecté (écriture {existing.ecriture_num} du {existing.ecriture_date:%d/%m/%Y}).",
        )
    target = (
        db.query(FiscalYear)
        .filter(
            FiscalYear.company_id == company_id,
            FiscalYear.start_date <= assembly_date,
            FiscalYear.end_date >= assembly_date,
            FiscalYear.start_date > fy.end_date,
        )
        .first()
    )
    if not target or target.is_closed:
        raise HTTPException(
            status_code=400,
            detail=f"Aucun exercice ouvert après la clôture ne contient la date du {assembly_date:%d/%m/%Y}.",
        )
    company = db.query(Company).filter(Company.id == company_id).first()
    resultat = compute_financial_statements(db, company_id, fy.id)["compte_de_resultat"]["resultat_net"]
    opening = balance_by_auxiliary(db, target.id)

    def credit_of(prefix: str) -> float:
        return round(-sum(v["net"] for (num, _aux), v in opening.items() if num.startswith(prefix)), 2)

    label = f"Affectation résultat {fy.millesime}"
    if abs(resultat) < 0.01:
        raise HTTPException(status_code=400, detail=f"Le résultat {fy.millesime} est nul : rien à affecter.")

    plan = plan_allocation(
        resultat, company.legal_form, company.capital_social, credit_of, dividendes_amount, autres_reserves, reserve_legale_pct
    )

    labels = {
        "106100": "Dotation à la réserve légale",
        "106800": "Dotation aux autres réserves",
        "457000": "Dividendes attribués aux associés",
        "110000": "Report à nouveau créditeur",
        "119000": "Report à nouveau débiteur",
    }
    lines = [
        {
            "account_num": num,
            "line_label": labels.get(num, label),
            "debit": round(-amt, 2) if amt < 0 else 0.0,
            "credit": round(amt, 2) if amt > 0 else 0.0,
        }
        for num, amt in plan["amounts"].items()
    ]
    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=target.id,
            journal_code="OD",
            ecriture_date=assembly_date,
            piece_ref=f"AFF-{fy.millesime}",
            piece_date=assembly_date,
            label=f"{label} (assemblée du {assembly_date:%d/%m/%Y})",
            validate_immediately=False,
            source="AFFECTATION",
            lines=lines,
        ),
    )
    return {
        "ecriture_num": entry.ecriture_num,
        "entry_id": entry.id,
        "fiscal_year_label": target.label,
        "resultat_net": resultat,
        "reserve_legale": plan["reserve_legale"],
        "autres_reserves": plan["autres_reserves"],
        "dividendes": plan["dividendes"],
        "report_a_nouveau": plan["report_a_nouveau"],
    }
