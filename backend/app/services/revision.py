"""
Console de Révision Comptable Professionnelle — Compte par Compte (MyUnisoft / ACD / Pennylane / Fulll) :
- 7 cycles de révision (A → G) avec avancement réel calculé sur le nombre de comptes révisés
- Drill-down instantané dans le Grand Livre de chaque compte (mouvements individuels)
- Pointage persistant ligne par ligne (`is_pointed`) + Lettrage direct depuis la révision
- Réimputation en ligne d'une écriture ouverte sans quitter la révision
- Passage direct d'une OD de révision / cut-off (CCA, PCA, FNP, FAE, Provision, OD libre)
- Notes de révision, Questions collaboratives dirigeant et Statut individuel par compte (`AccountRevisionState`)
- Contrôles automatiques de cohérence par compte + Cadrage TVA auto
"""
import json
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import Account, AccountRevisionState, EntryLine, FiscalYear, GedDocument, JournalEntry, RevisionCycle
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry
from .paf import append_audit_block

DEFAULT_CYCLES = [
    ("A", "Cycle A — Trésorerie & Banques", "50,51,53,58,59"),
    ("B", "Cycle B — Clients, Ventes & Produits", "41,491,70,74,75,781,487"),
    ("C", "Cycle C — Fournisseurs, Achats & Charges Externes", "40,60,61,62,65,486"),
    ("D", "Cycle D — État, TVA & Impôts", "44,63,69"),
    ("E", "Cycle E — Personnel & Organismes Sociaux", "42,43,64"),
    ("F", "Cycle F — Immobilisations & Amortissements", "20,21,22,23,26,27,28,29,681,72"),
    ("G", "Cycle G — Capitaux Propres, Provisions & Emprunts", "10,11,12,13,14,15,16,17,45,46,47,495,496,66,67,686,687,76,77,786,787"),
    ("H", "Cycle H — Stocks & En-cours", "31,32,33,34,35,36,37,38,39,71"),
]

# Programmes de travail / Guides de révision OEC par cycle
CYCLE_GUIDE_TEMPLATES = {
    "A": [
        {"code": "A1", "question": "Rapprochement bancaire au 31/12 établi et concordant avec les relevés finaux", "reference": "NEP / OEC — Trésorerie"},
        {"code": "A2", "question": "Écritures en rapprochement de plus de 30 jours analysées et justifiées", "reference": "Contrôle suspens 512"},
        {"code": "A3", "question": "Comptes de virements internes (580) intégralement soldés à zéro", "reference": "PCG art. 945-58"},
        {"code": "A4", "question": "Solde de caisse (530) contrôlé avec le brouillard de caisse (jamais créditeur)", "reference": "LPF — Comptabilité probante"},
        {"code": "A5", "question": "Relevés bancaires de clôture et attestations de soldes archivés en GED", "reference": "Dossier annuel"},
    ],
    "B": [
        {"code": "B1", "question": "Lettrage complet des comptes clients (411) et justification des soldes anciens", "reference": "Balance âgée 411"},
        {"code": "B2", "question": "Créances douteuses ou litigieuses identifiées, reclassées (416) et dépréciées (491)", "reference": "PCG — Prudence"},
        {"code": "B3", "question": "Séparation des exercices (cut-off) vérifiée : FAE (4181) et PCA (487) comptabilisés", "reference": "PCG art. 512-4"},
        {"code": "B4", "question": "Concordance du chiffre d'affaires comptable (70x) avec les bases TVA déclarées (CA3/CA12)", "reference": "Cadrage TVA"},
        {"code": "B5", "question": "Examen analytique de la variation du CA et de la marge brute N vs N-1 documenté", "reference": "Revue analytique"},
    ],
    "C": [
        {"code": "C1", "question": "Lettrage et apurement des comptes fournisseurs (401) — aucun solde débiteur injustifié", "reference": "Balance âgée 401"},
        {"code": "C2", "question": "Césure des charges vérifiée : FNP (4081) et CCA (486) recensés et comptabilisés", "reference": "PCG — Indépendance exercices"},
        {"code": "C3", "question": "Exhaustivité des charges récurrentes contrôlée (12 mois loyers, assurances, honoraires)", "reference": "Test d'exhaustivité"},
        {"code": "C4", "question": "Vérification qu'aucune immobilisation (> 500 € HT) n'a été comptabilisée en charges", "reference": "BOI-BIC-CHG-20-30"},
        {"code": "C5", "question": "Comptes d'attente (471) intégralement soldés et pièces majeures archivées en GED", "reference": "Dossier de révision"},
    ],
    "D": [
        {"code": "D1", "question": "Cadrage complet TVA collectée (44571) et TVA déductible (44566/44562) vs CA3/CA12", "reference": "Cadrage TVA"},
        {"code": "D2", "question": "TVA sur factures non parvenues (44586) et sur FAE (44587) vérifiée et cohérente", "reference": "Exigibilité TVA"},
        {"code": "D3", "question": "Liquidation de l'IS (2572-SD), acomptes (2571-SD) et crédits d'impôt (2069-RCI) rapprochés", "reference": "Liasse fiscale"},
        {"code": "D4", "question": "Impôts locaux et taxes assises (CFE, CVAE 1329-DEF, TVTS, Taxe apprentissage) cadrés", "reference": "Comptes 635 / 447"},
        {"code": "D5", "question": "Concordance des paiements fiscaux avec le compte professionnel impots.gouv.fr", "reference": "Contrôle compte fiscal"},
    ],
    "E": [
        {"code": "E1", "question": "Rapprochement livre de paie annuel / DSN vs comptes 641, 645, 421 et 43x", "reference": "Cadrage social DSN"},
        {"code": "E2", "question": "Provision pour congés payés et charges sociales afférentes (4282/4382) actualisée", "reference": "PCG — Engagements personnel"},
        {"code": "E3", "question": "Compte Prélèvement à la source (442100) cadré avec la DSN de décembre", "reference": "PAS / DGFiP"},
        {"code": "E4", "question": "Rémunération du dirigeant et cotisations TNS conformes au PV d'AG", "reference": "Juridique & Social"},
        {"code": "E5", "question": "Notes de frais et indemnités kilométriques (barème fiscal) vérifiées et justifiées", "reference": "URSSAF / Fiscalité"},
    ],
    "F": [
        {"code": "F1", "question": "Rapprochement intégral du fichier des immobilisations vs balance (20, 21, 28)", "reference": "État rapprochement immo"},
        {"code": "F2", "question": "Dotations aux amortissements de l'exercice (6811) vérifiées (prorata temporis & modes)", "reference": "PCG art. 214-13"},
        {"code": "F3", "question": "Acquisitions et cessions de l'exercice contrôlées (PCG 2025 : comptes 657/757)", "reference": "ANC 2022-06"},
        {"code": "F4", "question": "Existence physique des immobilisations et absence d'indice de perte de valeur vérifiées", "reference": "Inventaire immo"},
        {"code": "F5", "question": "Tableaux fiscaux 2054 / 2055 / 2059 cohérents avec le tableau des immobilisations", "reference": "Liasse fiscale"},
    ],
    "G": [
        {"code": "G1", "question": "Concordance Capital, Réserves et RAN avec le PV d'AG d'affectation du résultat N-1", "reference": "Dossier permanent"},
        {"code": "G2", "question": "Rapprochement CRD des tableaux d'emprunts vs compte 164 et comptabilisation des ICNE (168840)", "reference": "Contrôle emprunts"},
        {"code": "G3", "question": "Comptes courants d'associés (455) contrôlés — jamais débiteurs en SAS/SARL, taux fiscal vérifié", "reference": "Code com. L.225-43"},
        {"code": "G4", "question": "Provisions pour risques & charges (151) et litiges en cours revus avec le dirigeant", "reference": "PCG art. 322-1"},
        {"code": "G5", "question": "Écarts de conversion devises (476/477) et engagements hors bilan recensés pour l'annexe", "reference": "Annexe légale"},
    ],
    "H": [
        {"code": "H1", "question": "Inventaire physique exhaustif réalisé à la clôture (quantités comptées et rapprochement)", "reference": "NEP 501 / C. com. L.123-12"},
        {"code": "H2", "question": "Valorisation conforme des stocks (coût d'achat, CUMP / FIFO, coûts directs de production)", "reference": "PCG art. 213-30 à 213-34"},
        {"code": "H3", "question": "Variation des stocks (603x / 713x) correctement comptabilisée en annulation SI / constatation SF", "reference": "PCG art. 946-60 / 947-71"},
        {"code": "H4", "question": "Dépréciations des stocks (39x / 68173 / 78173) justifiées, plafonnées au brut et sans compensation", "reference": "PCG art. 214-22 & 112-2"},
        {"code": "H5", "question": "Césure des réceptions et expéditions de fin d'exercice vérifiée (cohérence cut-off 4081/4181)", "reference": "PCG art. 512-4"},
    ],
}


def _default_guide_items(cycle_code: str) -> List[dict]:
    tpl = CYCLE_GUIDE_TEMPLATES.get(cycle_code, [])
    return [{**item, "answer": "NON_TRAITE", "comment": ""} for item in tpl]


def _parse_guide_items(c: RevisionCycle) -> List[dict]:
    try:
        parsed = json.loads(c.guide_json or "[]")
        if isinstance(parsed, list) and len(parsed) > 0:
            return parsed
    except Exception:
        pass
    return _default_guide_items(c.cycle_code)


def _ensure_cycles(db: Session, company_id: int, fiscal_year_id: int) -> List[RevisionCycle]:
    existing = (
        db.query(RevisionCycle)
        .filter(RevisionCycle.company_id == company_id, RevisionCycle.fiscal_year_id == fiscal_year_id)
        .order_by(RevisionCycle.cycle_code.asc())
        .all()
    )
    if existing:
        by_code = {c.cycle_code: c for c in existing}
        dirty = False
        for code, label, prefixes in DEFAULT_CYCLES:
            c = by_code.get(code)
            if c:
                if c.account_prefixes != prefixes:
                    c.account_prefixes = prefixes
                    dirty = True
                if c.label != label:
                    c.label = label
                    dirty = True
            else:
                new_c = RevisionCycle(
                    company_id=company_id,
                    fiscal_year_id=fiscal_year_id,
                    cycle_code=code,
                    label=label,
                    account_prefixes=prefixes,
                    status="A_REVISER",
                    guide_json=json.dumps(_default_guide_items(code), ensure_ascii=False),
                )
                db.add(new_c)
                existing.append(new_c)
                dirty = True
        if dirty:
            db.commit()
            existing.sort(key=lambda c: c.cycle_code)
        return existing
    cycles = []
    for code, label, prefixes in DEFAULT_CYCLES:
        c = RevisionCycle(
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            cycle_code=code,
            label=label,
            account_prefixes=prefixes,
            status="A_REVISER",
            guide_json=json.dumps(_default_guide_items(code), ensure_ascii=False),
        )
        db.add(c)
        cycles.append(c)
    db.commit()
    return cycles


def _is_collective(account_num: str) -> bool:
    return account_num.startswith(("401", "411", "416", "409", "419"))


def _is_lettrable_account(account_num: str) -> bool:
    return account_num.startswith(("40", "41", "42", "43", "44", "45", "46", "47", "58"))


def _norm_aux(line: EntryLine) -> str:
    return (line.comp_aux_num or "").strip() or "__NON_AFFECTE__"


def _aux_display_label(line: EntryLine, aux_num: str) -> str:
    if (line.comp_aux_lib or "").strip():
        return line.comp_aux_lib.strip()
    return "Tiers non affecté" if aux_num == "__NON_AFFECTE__" else aux_num


def _state_key(account_num: str, comp_aux_num: Optional[str] = None) -> str:
    return f"{account_num}:{comp_aux_num}" if comp_aux_num else account_num


def _build_auxiliaries_summary(
    account_num: str,
    lines_n: List[EntryLine],
    lines_n1: List[EntryLine],
    acc_states: dict,
) -> List[dict]:
    if not _is_collective(account_num):
        return []
    agg_n = {}
    for l in lines_n:
        if l.account_num != account_num:
            continue
        aux = _norm_aux(l)
        rec = agg_n.setdefault(
            aux,
            {
                "aux_num": aux,
                "aux_label": _aux_display_label(l, aux),
                "debit": 0.0,
                "credit": 0.0,
                "total": 0,
                "pointed": 0,
                "unlettred": 0,
            },
        )
        if rec["aux_label"] in ("", aux, "Tiers non affecté") and (l.comp_aux_lib or "").strip():
            rec["aux_label"] = l.comp_aux_lib.strip()
        rec["debit"] += l.debit
        rec["credit"] += l.credit
        rec["total"] += 1
        if l.is_pointed:
            rec["pointed"] += 1
        if not l.ecriture_let:
            rec["unlettred"] += 1

    agg_n1 = {}
    for l in lines_n1:
        if l.account_num != account_num:
            continue
        aux = _norm_aux(l)
        agg_n1[aux] = round(agg_n1.get(aux, 0.0) + l.debit - l.credit, 2)

    out = []
    for aux in sorted(agg_n.keys()):
        rec = agg_n[aux]
        solde_n = round(rec["debit"] - rec["credit"], 2)
        solde_n1 = agg_n1.get(aux, 0.0)
        var_eur = round(solde_n - solde_n1, 2)
        var_pct = round((var_eur / abs(solde_n1)) * 100, 1) if abs(solde_n1) >= 1.0 else (100.0 if abs(solde_n) > 0 else 0.0)
        st_rec = acc_states.get(_state_key(account_num, aux))
        status = st_rec.status if st_rec else "A_REVISER"
        warns = _account_auto_warnings(account_num, solde_n, rec["total"] - rec["pointed"], rec["unlettred"])
        out.append({
            "aux_num": aux,
            "aux_label": rec["aux_label"],
            "total_debit": round(rec["debit"], 2),
            "total_credit": round(rec["credit"], 2),
            "solde_n": solde_n,
            "solde_n1": solde_n1,
            "variation_eur": var_eur,
            "variation_pct": var_pct,
            "lines_total": rec["total"],
            "lines_pointed": rec["pointed"],
            "unlettred_count": rec["unlettred"],
            "revision_status": status,
            "has_note": bool(st_rec and st_rec.note),
            "has_question": bool(st_rec and st_rec.client_question),
            "warnings": warns,
        })
    return out


def _account_auto_warnings(
    account_num: str,
    solde_net: float,
    unpointed_count: int,
    unlettred_count: int,
    flux_alert: bool = False,
    var_pct: float = 0.0,
) -> List[str]:
    warns = []
    if account_num.startswith("401") and solde_net > 0.01:
        warns.append("Solde fournisseur débiteur anormal (vérifier acompte ou double règlement)")
    if account_num.startswith("411") and solde_net < -0.01:
        warns.append("Solde client créditeur anormal (vérifier acompte ou avoir à établir)")
    if account_num.startswith("53") and solde_net < -0.01:
        warns.append("Solde de caisse créditeur anormal (LPF — comptabilité non probante)")
    if account_num.startswith("455") and solde_net > 0.01:
        warns.append("Compte courant d'associé débiteur (interdit en SAS/SARL — C. com. art. L.225-43)")
    if account_num.startswith(("471", "580")) and abs(solde_net) > 0.01:
        warns.append("Compte d'attente / virement interne non soldé en fin d'exercice")
    if account_num.startswith(("401", "411", "416", "409", "419", "471", "580")) and unlettred_count > 0:
        warns.append(f"{unlettred_count} ligne(s) non lettrée(s)")
    if flux_alert:
        warns.append(f"Variation analytique significative N vs N-1 ({var_pct:+.1f} %) — à documenter")
    if unpointed_count > 0:
        warns.append(f"{unpointed_count} mouvement(s) non pointé(s)")
    return warns


def get_revision_dossier(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    cycles = _ensure_cycles(db, company_id, fiscal_year_id)
    bal_n = compute_trial_balance(db, company_id, fiscal_year_id)

    prev_fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == fy.millesime - 1)
        .first()
    )
    bal_n1 = compute_trial_balance(db, company_id, prev_fy.id) if prev_fy else []
    n1_map = {r["account_num"]: r["solde_net"] for r in bal_n1}

    # Fetch all per-account revision states
    acc_states = {
        s.account_num: s
        for s in db.query(AccountRevisionState)
        .filter(AccountRevisionState.company_id == company_id, AccountRevisionState.fiscal_year_id == fiscal_year_id)
        .all()
    }

    # Count lines / pointed / lettred per account (and N-1 lines for auxiliary comparison)
    lines_q = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .all()
    )
    lines_n1_q = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == prev_fy.id)
        .all()
        if prev_fy
        else []
    )
    stats_by_acc = {}
    for l in lines_q:
        st = stats_by_acc.setdefault(l.account_num, {"total": 0, "pointed": 0, "unlettred": 0})
        st["total"] += 1
        if l.is_pointed:
            st["pointed"] += 1
        if not l.ecriture_let:
            st["unlettred"] += 1

    total_accounts_all = 0
    reviewed_accounts_all = 0
    assigned_accounts = set()
    cycles_out = []

    def _build_lead_row(r: dict) -> dict:
        acc_num = r["account_num"]
        val_n = r["solde_net"]
        val_n1 = n1_map.get(acc_num, 0.0)
        var_eur = round(val_n - val_n1, 2)
        var_pct = round((var_eur / abs(val_n1)) * 100, 1) if abs(val_n1) >= 1.0 else (100.0 if abs(val_n) > 0 else 0.0)
        flux_flag = abs(var_pct) >= 20.0 and abs(var_eur) >= 1000.0
        st_rec = acc_states.get(acc_num)
        acc_status = st_rec.status if st_rec else "A_REVISER"
        lstats = stats_by_acc.get(acc_num, {"total": 0, "pointed": 0, "unlettred": 0})
        unpointed = lstats["total"] - lstats["pointed"]
        warns = _account_auto_warnings(
            acc_num, val_n, unpointed, lstats["unlettred"], flux_alert=flux_flag, var_pct=var_pct
        )
        auxiliaries = _build_auxiliaries_summary(acc_num, lines_q, lines_n1_q, acc_states)
        return {
            "account_num": acc_num,
            "account_label": r["account_label"],
            "is_collective": _is_collective(acc_num),
            "auxiliaries": auxiliaries,
            "aux_reviewed_count": sum(1 for a in auxiliaries if a["revision_status"] in ("REVISE", "VALIDE_EC")),
            "solde_n": val_n,
            "solde_n1": val_n1,
            "variation_eur": var_eur,
            "variation_pct": var_pct,
            "flux_alert": flux_flag,
            "revision_status": acc_status,
            "has_note": bool(st_rec and st_rec.note),
            "has_question": bool(st_rec and st_rec.client_question),
            "lines_total": lstats["total"],
            "lines_pointed": lstats["pointed"],
            "warnings": warns,
        }

    for c in cycles:
        prefixes = [p.strip() for p in c.account_prefixes.split(",") if p.strip()]
        lead_sheet = []
        tot_n = 0.0
        tot_n1 = 0.0
        reviewed_in_cycle = 0

        for r in bal_n:
            acc_num = r["account_num"]
            if acc_num in assigned_accounts:
                continue
            if any(acc_num.startswith(p) for p in prefixes):
                assigned_accounts.add(acc_num)
                row_obj = _build_lead_row(r)
                if row_obj["revision_status"] in ("REVISE", "VALIDE_EC"):
                    reviewed_in_cycle += 1
                    reviewed_accounts_all += 1
                total_accounts_all += 1
                tot_n += row_obj["solde_n"]
                tot_n1 += row_obj["solde_n1"]
                lead_sheet.append(row_obj)

        guide_items = _parse_guide_items(c)
        guide_completed = sum(1 for g in guide_items if g.get("answer") in ("OUI", "NON", "NA"))
        cycles_out.append({
            "id": c.id,
            "cycle_code": c.cycle_code,
            "label": c.label,
            "status": c.status,
            "reviewer_comment": c.reviewer_comment,
            "client_question": c.client_question,
            "client_answer": c.client_answer,
            "guide_items": guide_items,
            "guide_completed_count": guide_completed,
            "guide_total_count": len(guide_items),
            "accounts_count": len(lead_sheet),
            "reviewed_accounts_count": reviewed_in_cycle,
            "total_n": round(tot_n, 2),
            "total_n1": round(tot_n1, 2),
            "flux_alerts_count": sum(1 for x in lead_sheet if x["flux_alert"]),
            "lead_sheet": lead_sheet,
        })

    # Filet d'exhaustivité PCG : tout compte résiduel non couvert par un préfixe est rattaché au Cycle G
    residual_rows = [r for r in bal_n if r["account_num"] not in assigned_accounts]
    if residual_rows and cycles_out:
        target_cyc = next((co for co in cycles_out if co["cycle_code"] == "G"), cycles_out[-1])
        for r in residual_rows:
            assigned_accounts.add(r["account_num"])
            row_obj = _build_lead_row(r)
            if row_obj["revision_status"] in ("REVISE", "VALIDE_EC"):
                target_cyc["reviewed_accounts_count"] += 1
                reviewed_accounts_all += 1
            total_accounts_all += 1
            target_cyc["lead_sheet"].append(row_obj)
            target_cyc["accounts_count"] += 1
            target_cyc["total_n"] = round(target_cyc["total_n"] + row_obj["solde_n"], 2)
            target_cyc["total_n1"] = round(target_cyc["total_n1"] + row_obj["solde_n1"], 2)
            if row_obj["flux_alert"]:
                target_cyc["flux_alerts_count"] += 1
        target_cyc["lead_sheet"].sort(key=lambda x: x["account_num"])

    # Cadrage TVA Automatique multi-taux
    cadrage_tva = compute_detailed_tva_cadrage(db, company_id, fiscal_year_id, bal_n=bal_n)

    progress_accounts = round((reviewed_accounts_all / max(1, total_accounts_all)) * 100)

    return {
        "millesime": fy.millesime,
        "has_n1_comparison": prev_fy is not None,
        "progress_pct": progress_accounts,
        "reviewed_accounts_total": reviewed_accounts_all,
        "accounts_total": total_accounts_all,
        "cycles": cycles_out,
        "cadrage_tva": cadrage_tva,
    }


TVA_TOLERANCE_OK = 1.0
TVA_BLOCKING_THRESHOLD = 50.0
LEGAL_FRENCH_TVA_RATES = (20.0, 13.0, 10.0, 8.5, 5.5, 2.1, 1.75, 1.05, 0.9, 0.0)


def _round_euro_half_up(value: float) -> int:
    """Arrondi fiscal DGFiP au franc/euro le plus proche (0,50 -> supérieur)."""
    return int(Decimal(str(round(float(value or 0.0), 4))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def is_tva_liquidation_entry(entry: JournalEntry) -> bool:
    """Identifie les écritures d'OD de liquidation TVA (CA3 / CA12) à exclure des cumuls."""
    src = str(getattr(entry, "source", "") or "").strip().upper()
    ref = str(getattr(entry, "piece_ref", "") or "").strip().upper()
    jcode = str(getattr(entry, "journal_code", "") or "").strip().upper()
    return src == "TVA_CA3" or (jcode == "OD" and ref.startswith(("CA3-", "CA12-")))


def _infer_tva_account_rate(acc_num: str, label: str = "") -> Optional[float]:
    """Déduit le taux d'un compte 4457* / 4456* à partir de son libellé ou de son suffixe."""
    low = f"{acc_num} {label}".lower()
    checks = [
        (["1.75%", "1,75%", "1.75 %", "1,75 %"], 1.75),
        (["1.05%", "1,05%", "1.05 %", "1,05 %"], 1.05),
        (["0.9%", "0,9%", "0.90%", "0,90%", "0.9 %", "0,9 %"], 0.9),
        (["2.1%", "2,1%", "2.1 %", "2,1 %"], 2.1),
        (["5.5%", "5,5%", "5.5 %", "5,5 %"], 5.5),
        (["8.5%", "8,5%", "8.5 %", "8,5 %"], 8.5),
        (["13%", "13 %"], 13.0),
        (["10%", "10 %"], 10.0),
        (["20%", "20 %"], 20.0),
    ]
    for keys, r in checks:
        if any(k in low for k in keys):
            return r
    code = str(acc_num or "").strip()
    if code.endswith("55"):
        return 5.5
    if code.endswith("85"):
        return 8.5
    if code.endswith("21"):
        return 2.1
    if code.endswith("13"):
        return 13.0
    if code.endswith("10") and len(code) >= 7:
        return 10.0
    if code.endswith("20"):
        return 20.0
    if any(k in low for k in ["exonér", "exoner", "export", "intracom", "franchise", "0%"]):
        return 0.0
    return None


def _classify_zero_rate_operation(line: EntryLine, acc_obj: Optional[Account]) -> str:
    """Ventile les opérations à 0 % : export hors UE (E1), livraisons UE (F2), autres exonérations (E2)."""
    acc_num = str(line.account_num or "")
    low = f"{line.account_label or ''} {acc_obj.label if acc_obj else ''} {line.line_label or ''}".lower()
    if any(k in low for k in ["export", "hors ue", "hors-ue", "hors u.e", "pays tiers"]):
        return "export_ht"
    if any(k in low for k in ["intracom", "intra-ue", "intra ue", "livraison ue", "autoliq", "sous-traitan", "283-2"]):
        return "intracom_ht"
    if acc_num.endswith("03") and "export" in low:
        return "export_ht"
    return "autre_exonere_ht"


def _infer_revenue_tva_rate(line: EntryLine, acc_obj: Optional[Account]) -> float:
    """Détermine le taux de TVA applicable à une ligne de produit (classe 7)."""
    if line.tva_rate is not None:
        return round(float(line.tva_rate), 2)
    if acc_obj is not None and acc_obj.tva_default_rate is not None:
        return round(float(acc_obj.tva_default_rate), 2)
    label_low = f"{line.account_label or ''} {acc_obj.label if acc_obj else ''} {line.line_label or ''}".lower()
    if any(k in label_low for k in ["exonér", "exoner", "export", "intracom", "franchise", "0%", "0 %", "hors champ"]):
        return 0.0
    if any(k in label_low for k in ["0,9%", "0.9%", "0,9 %"]):
        return 0.9
    if any(k in label_low for k in ["1,05%", "1.05%", "1,05 %"]):
        return 1.05
    if any(k in label_low for k in ["1,75%", "1.75%", "1,75 %"]):
        return 1.75
    if any(k in label_low for k in ["2,1%", "2.1%", "2,1 %"]):
        return 2.1
    if any(k in label_low for k in ["5,5%", "5.5%", "5,5 %"]):
        return 5.5
    if any(k in label_low for k in ["8,5%", "8.5%", "8,5 %"]):
        return 8.5
    if any(k in label_low for k in ["13%", "13 %"]):
        return 13.0
    if "10%" in label_low or "10 %" in label_low:
        return 10.0
    return 20.0


def _ensure_account(db: Session, company_id: int, number: str, label: str, acc_class: int = 4, category: str = "TIERS") -> Account:
    acc = db.query(Account).filter(Account.company_id == company_id, Account.number == number).first()
    if not acc:
        acc = Account(company_id=company_id, number=number, label=label, account_class=acc_class, category=category)
        db.add(acc)
        db.flush()
    return acc


def compute_detailed_tva_cadrage(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    bal_n: Optional[List[dict]] = None,
    start_dt: Optional[date] = None,
    end_dt: Optional[date] = None,
) -> dict:
    """
    Cadrage de TVA automatisé multi-taux (Métropole, DOM, Corse, Exonéré 0 %) :
    - Croise les comptes de produits (classe 70* + produits taxables 71/72/75) ventilés par taux de TVA
      avec la TVA collectée (4457* / 44587 FAE / 4452 intracom) et la TVA déductible
      (44562 / 44566 / 44564 / 44567 / 44581 / 44583 / 44586).
    - Distingue le cumul d'exercice (hors OD de liquidation CA3/CA12) du solde restant à liquider.
    """
    if bal_n is None:
        bal_n = compute_trial_balance(db, company_id, fiscal_year_id)

    accounts_by_num = {
        a.number: a
        for a in db.query(Account).filter(Account.company_id == company_id).all()
    }

    # 1. Produits (classe 70* + lignes classe 71..75 explicitement soumises à TVA) ventilés par taux
    rev_q = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.account_num.like("7%"),
        )
    )
    if start_dt is not None:
        rev_q = rev_q.filter(JournalEntry.ecriture_date >= start_dt)
    if end_dt is not None:
        rev_q = rev_q.filter(JournalEntry.ecriture_date <= end_dt)
    rev_rows = rev_q.all()

    canonical_rates = [20.0, 10.0, 5.5, 2.1, 0.0]
    buckets: dict[float, dict] = {
        r: {"rate": r, "base_ht": 0.0, "accounts": {}}
        for r in canonical_rates
    }
    zero_rate_breakdown = {"export_ht": 0.0, "intracom_ht": 0.0, "autre_exonere_ht": 0.0}

    for line, entry in rev_rows:
        if is_tva_liquidation_entry(entry):
            continue
        acc_num = str(line.account_num or "")
        # Exclure comptes non soumis à TVA (reprises 78*, transferts 79*, financiers 76*, exceptionnels 77*, subventions 74*)
        if not acc_num.startswith("70"):
            if not (acc_num.startswith(("71", "72", "75")) and line.tva_rate is not None and float(line.tva_rate) > 0):
                continue
        acc_obj = accounts_by_num.get(acc_num)
        rate = _infer_revenue_tva_rate(line, acc_obj)
        if rate not in buckets:
            buckets[rate] = {"rate": rate, "base_ht": 0.0, "accounts": {}}
        delta_ht = round(float(line.credit or 0.0) - float(line.debit or 0.0), 2)
        buckets[rate]["base_ht"] = round(buckets[rate]["base_ht"] + delta_ht, 2)
        if abs(rate) < 0.001:
            z_cat = _classify_zero_rate_operation(line, acc_obj)
            zero_rate_breakdown[z_cat] = round(zero_rate_breakdown[z_cat] + delta_ht, 2)
        acc_entry = buckets[rate]["accounts"].setdefault(
            acc_num,
            {
                "account_num": acc_num,
                "account_label": line.account_label or (acc_obj.label if acc_obj else acc_num),
                "base_ht": 0.0,
            },
        )
        acc_entry["base_ht"] = round(acc_entry["base_ht"] + delta_ht, 2)

    rate_labels = {
        20.0: "Taux normal (20,0 %)",
        13.0: "Taux Corse pétrole (13,0 %)",
        10.0: "Taux intermédiaire (10,0 %)",
        8.5: "Taux normal DOM (8,5 %)",
        5.5: "Taux réduit (5,5 %)",
        2.1: "Taux super-réduit / DOM (2,1 %)",
        1.75: "Taux particulier DOM (1,75 %)",
        1.05: "Taux super-réduit DOM (1,05 %)",
        0.9: "Taux super-réduit Corse (0,9 %)",
        0.0: "Exonéré / Export / Intracom (0 %)",
    }

    by_rate_out = []
    ca_ht_total = 0.0
    tva_theorique_total = 0.0
    for rate in sorted(buckets.keys(), reverse=True):
        b = buckets[rate]
        base_ht = round(b["base_ht"], 2)
        tva_theo = round(base_ht * (rate / 100.0), 2)
        ca_ht_total = round(ca_ht_total + base_ht, 2)
        tva_theorique_total = round(tva_theorique_total + tva_theo, 2)
        acc_list = sorted(b["accounts"].values(), key=lambda x: x["account_num"])
        by_rate_out.append({
            "rate": rate,
            "label": rate_labels.get(rate, f"Taux {rate:g} %"),
            "base_ht": base_ht,
            "tva_theorique": tva_theo,
            "accounts_count": len(acc_list),
            "accounts": acc_list,
        })

    # 2. Comptes de TVA (445*) — cumul exercice hors OD CA3/CA12 vs solde restant à liquider
    tva_q = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.account_num.like("445%"),
        )
    )
    if start_dt is not None:
        tva_q = tva_q.filter(JournalEntry.ecriture_date >= start_dt)
    if end_dt is not None:
        tva_q = tva_q.filter(JournalEntry.ecriture_date <= end_dt)
    tva_lines = tva_q.all()

    ca3_entry_ids = set()
    cumul_excl_ca3: dict[str, float] = {}  # credit - debit hors OD CA3/CA12
    solde_reel: dict[str, dict] = {}
    for line, entry in tva_lines:
        is_ca3 = is_tva_liquidation_entry(entry)
        if is_ca3:
            ca3_entry_ids.add(entry.id)
        acc_num = str(line.account_num)
        slot = solde_reel.setdefault(
            acc_num,
            {
                "account_num": acc_num,
                "account_label": line.account_label or (accounts_by_num[acc_num].label if acc_num in accounts_by_num else acc_num),
                "debit": 0.0,
                "credit": 0.0,
            },
        )
        slot["debit"] = round(slot["debit"] + float(line.debit or 0.0), 2)
        slot["credit"] = round(slot["credit"] + float(line.credit or 0.0), 2)
        if not is_ca3:
            cumul_excl_ca3[acc_num] = round(
                cumul_excl_ca3.get(acc_num, 0.0) + float(line.credit or 0.0) - float(line.debit or 0.0),
                2,
            )

    collected_accounts = []
    deductible_accounts = []
    tva_collectee_exercice = 0.0
    tva_collectee_solde_restant = 0.0
    tva_intracom_due_4452 = 0.0
    tva_intracom_solde_restant = 0.0
    tva_attente_fae_44587 = 0.0
    tva_attente_fae_cumul = 0.0
    tva_ded_abs_44566 = 0.0
    tva_ded_immo_44562 = 0.0
    tva_credit_reporte_44567 = 0.0
    tva_acomptes_ca12_44581 = 0.0
    tva_remboursement_demande_44583 = 0.0
    tva_attente_fnp_44586 = 0.0
    tva_ded_solde_restant = 0.0
    tva_declaree_44551 = 0.0

    for acc_num in sorted(solde_reel.keys()):
        info = solde_reel[acc_num]
        solde_cr = round(info["credit"] - info["debit"], 2)
        solde_db = round(info["debit"] - info["credit"], 2)
        cumul_cr = round(cumul_excl_ca3.get(acc_num, 0.0), 2)
        cumul_db = round(-cumul_cr, 2)

        if acc_num.startswith("4457"):
            tva_collectee_exercice = round(tva_collectee_exercice + cumul_cr, 2)
            tva_collectee_solde_restant = round(tva_collectee_solde_restant + solde_cr, 2)
            collected_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_cr,
                "solde_restant": solde_cr,
                "category": "COLLECTEE",
            })
        elif acc_num.startswith("4452"):
            tva_intracom_due_4452 = round(tva_intracom_due_4452 + cumul_cr, 2)
            tva_intracom_solde_restant = round(tva_intracom_solde_restant + solde_cr, 2)
            collected_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_cr,
                "solde_restant": solde_cr,
                "category": "INTRACOM_4452",
            })
        elif acc_num.startswith("44587"):
            tva_attente_fae_44587 = round(tva_attente_fae_44587 + solde_cr, 2)
            tva_attente_fae_cumul = round(tva_attente_fae_cumul + cumul_cr, 2)
            collected_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_cr,
                "solde_restant": solde_cr,
                "category": "ATTENTE_FAE",
            })
        elif acc_num.startswith("44562"):
            tva_ded_immo_44562 = round(tva_ded_immo_44562 + cumul_db, 2)
            tva_ded_solde_restant = round(tva_ded_solde_restant + solde_db, 2)
            deductible_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_db,
                "solde_restant": solde_db,
                "category": "IMMOBILISATIONS",
            })
        elif acc_num.startswith("44566") or acc_num.startswith("44564"):
            tva_ded_abs_44566 = round(tva_ded_abs_44566 + cumul_db, 2)
            tva_ded_solde_restant = round(tva_ded_solde_restant + solde_db, 2)
            deductible_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_db,
                "solde_restant": solde_db,
                "category": "ABS",
            })
        elif acc_num.startswith("44567"):
            tva_credit_reporte_44567 = round(tva_credit_reporte_44567 + solde_db, 2)
            deductible_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_db,
                "solde_restant": solde_db,
                "category": "CREDIT_REPORTE",
            })
        elif acc_num.startswith("44581"):
            tva_acomptes_ca12_44581 = round(tva_acomptes_ca12_44581 + solde_db, 2)
            deductible_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_db,
                "solde_restant": solde_db,
                "category": "ACOMPTE_CA12",
            })
        elif acc_num.startswith("44583"):
            tva_remboursement_demande_44583 = round(tva_remboursement_demande_44583 + solde_db, 2)
            deductible_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_db,
                "solde_restant": solde_db,
                "category": "REMBOURSEMENT_3519",
            })
        elif acc_num.startswith("44586"):
            tva_attente_fnp_44586 = round(tva_attente_fnp_44586 + solde_db, 2)
            deductible_accounts.append({
                "account_num": acc_num,
                "account_label": info["account_label"],
                "cumul_exercice": cumul_db,
                "solde_restant": solde_db,
                "category": "ATTENTE_FNP",
            })
        elif acc_num.startswith("44551"):
            tva_declaree_44551 = round(tva_declaree_44551 + solde_cr, 2)

    # 3. Écarts & Liquidation CA3 / CA12
    ecart_collectee = round((tva_collectee_exercice + tva_attente_fae_cumul) - tva_theorique_total, 2)
    tva_brute_totale = round(tva_collectee_exercice + tva_intracom_due_4452, 2)
    tva_deductible_exercice = round(tva_ded_abs_44566 + tva_ded_immo_44562, 2)
    tva_nette_theorique = round(tva_brute_totale - tva_deductible_exercice, 2)

    net_ca3_liquidation = round(
        (tva_collectee_solde_restant + tva_intracom_solde_restant)
        - tva_ded_solde_restant
        - max(0.0, tva_credit_reporte_44567)
        - max(0.0, tva_acomptes_ca12_44581),
        2,
    )
    tva_a_decaisser_ca3 = round(max(0.0, net_ca3_liquidation), 2)
    credit_tva_ca3 = round(max(0.0, -net_ca3_liquidation), 2)

    def _sum_p(pref: str) -> float:
        return round(sum((r["debit"] - r["credit"]) for r in bal_n if r["account_num"].startswith(pref)), 2)

    achats_60_62 = max(0.0, round(_sum_p("60") + _sum_p("61") + _sum_p("62"), 2))
    status_collectee = "OK" if abs(ecart_collectee) < TVA_TOLERANCE_OK else "ECART_A_JUSTIFIER"
    can_generate_ca3 = (
        abs(tva_collectee_solde_restant) >= 0.05
        or abs(tva_intracom_solde_restant) >= 0.05
        or abs(tva_ded_solde_restant) >= 0.05
        or abs(tva_acomptes_ca12_44581) >= 0.05
    )
    can_generate_regul = abs(ecart_collectee) >= 0.05

    return {
        # Clés historiques préservées pour compatibilité
        "ca_ht_70": max(0.0, ca_ht_total),
        "tva_theorique_20": tva_theorique_total,
        "tva_collectee_44571": max(0.0, tva_collectee_exercice),
        "ecart_collectee": ecart_collectee,
        "status_collectee": status_collectee,
        "base_charges_60_62": achats_60_62,
        "tva_deductible_abs_44566": max(0.0, tva_ded_abs_44566),
        "tva_deductible_immo_44562": max(0.0, tva_ded_immo_44562),
        "tva_nette_theorique": tva_nette_theorique,
        # Données enrichies multi-taux & CA3 / CA12
        "by_rate": by_rate_out,
        "zero_rate_breakdown": zero_rate_breakdown,
        "collected_accounts": collected_accounts,
        "deductible_accounts": deductible_accounts,
        "tva_theorique_total": tva_theorique_total,
        "tva_collectee_total": tva_collectee_exercice,
        "tva_intracom_due_4452": tva_intracom_due_4452,
        "tva_intracom_solde_restant": tva_intracom_solde_restant,
        "tva_brute_totale": tva_brute_totale,
        "tva_collectee_solde_restant": tva_collectee_solde_restant,
        "tva_deductible_total": tva_deductible_exercice,
        "tva_deductible_solde_restant": tva_ded_solde_restant,
        "tva_credit_reporte_44567": tva_credit_reporte_44567,
        "tva_acomptes_ca12_44581": tva_acomptes_ca12_44581,
        "tva_remboursement_demande_44583": tva_remboursement_demande_44583,
        "tva_attente_fae_44587": tva_attente_fae_44587,
        "tva_attente_fnp_44586": tva_attente_fnp_44586,
        "tva_declaree_44551": tva_declaree_44551,
        "tva_a_decaisser_ca3": tva_a_decaisser_ca3,
        "credit_tva_ca3": credit_tva_ca3,
        "tva_collectee_arrondie_euro": _round_euro_half_up(tva_collectee_exercice),
        "tva_intracom_arrondie_euro": _round_euro_half_up(tva_intracom_due_4452),
        "tva_deductible_arrondie_euro": _round_euro_half_up(tva_deductible_exercice),
        "tva_a_decaisser_arrondie_euro": max(0, _round_euro_half_up(tva_a_decaisser_ca3)),
        "credit_tva_arrondi_euro": max(0, _round_euro_half_up(credit_tva_ca3)),
        "ca3_entries_count": len(ca3_entry_ids),
        "can_generate_ca3": can_generate_ca3,
        "can_generate_regularisation": can_generate_regul,
    }


def generate_tva_od(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    mode: str = "CA3",
    period_label: Optional[str] = None,
    od_date: Optional[date] = None,
    actor_name: str = "Claire Moreau (Expert-Comptable)",
    period_code: Optional[str] = None,
    round_to_euro: bool = False,
) -> dict:
    """
    Génère en 1 clic une écriture d'OD de TVA équilibrée et scellée PAF :
    - `mode == "CA3"` : liquide les comptes de TVA collectée (4457*, 4452) et déductible
      (44562/44564/44566/44567/44581) vers 445510 (TVA à décaisser) ou 445670 (Crédit de TVA à reporter).
      Si `round_to_euro=True`, arrondit 445510/445670 à l'euro entier DGFiP avec écart en 658000/758000.
    - `mode == "REGULARISATION"` : comptabilise l'écart détecté entre TVA théorique et TVA collectée
      entre 445710 et 445800 (TVA à régulariser).
    """
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")

    start_dt: Optional[date] = None
    end_dt: Optional[date] = None
    resolved_period_label: Optional[str] = None
    if period_code and str(period_code).strip().upper() not in ("", "ANNUEL"):
        from .revision_pro import resolve_tva_period_bounds
        start_dt, end_dt, resolved_period_label = resolve_tva_period_bounds(fy, period_code)

    cadrage = compute_detailed_tva_cadrage(db, company_id, fiscal_year_id, start_dt=start_dt, end_dt=end_dt)
    target_date = od_date or end_dt or fy.end_date
    mode_u = (mode or "CA3").strip().upper()
    p_label = (period_label or resolved_period_label or f"Clôture {fy.millesime}").strip()

    if mode_u == "REGULARISATION":
        ecart = round(float(cadrage["ecart_collectee"]), 2)
        if abs(ecart) < 0.05:
            raise HTTPException(
                status_code=400,
                detail="Aucun écart de TVA collectée significatif à régulariser (< 0,05 €).",
            )
        _ensure_account(db, company_id, "445710", "TVA collectée", 4)
        _ensure_account(db, company_id, "445800", "Taxes sur le chiffre d'affaires à régulariser ou en attente", 4)
        amt = round(abs(ecart), 2)
        # Si ecart < 0 : collectée comptabilisée < théorique -> on crédite 445710 et on débite 445800
        # Si ecart > 0 : collectée comptabilisée > théorique -> on débite 445710 et on crédite 445800
        if ecart < 0:
            lines = [
                {"account_num": "445800", "line_label": f"Régularisation écart TVA collectée ({p_label})", "debit": amt, "credit": 0.0},
                {"account_num": "445710", "line_label": f"Complément TVA collectée ({p_label})", "debit": 0.0, "credit": amt},
            ]
        else:
            lines = [
                {"account_num": "445710", "line_label": f"Extourne excédent TVA collectée ({p_label})", "debit": amt, "credit": 0.0},
                {"account_num": "445800", "line_label": f"Régularisation écart TVA collectée ({p_label})", "debit": 0.0, "credit": amt},
            ]

        entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fiscal_year_id,
                journal_code="OD",
                ecriture_date=target_date,
                piece_ref=f"REGUL-TVA-{fy.millesime}",
                piece_date=target_date,
                label=f"OD Régularisation écart TVA — {p_label}",
                validate_immediately=False,
                source="TVA_REGUL",
                lines=lines,
            ),
        )
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="OD_TVA_REGUL",
            reference=entry.ecriture_num,
            payload={
                "mode": "REGULARISATION",
                "period_label": p_label,
                "ecart_regule": ecart,
                "amount": amt,
            },
            actor_name=actor_name,
        )
        db.commit()
        updated_cadrage = compute_detailed_tva_cadrage(db, company_id, fiscal_year_id)
        return {
            "mode": "REGULARISATION",
            "entry_id": entry.id,
            "ecriture_num": entry.ecriture_num,
            "amount": amt,
            "label": entry.label,
            "cadrage_tva": updated_cadrage,
        }

    if mode_u == "CA3":
        lines = []
        total_debit = 0.0
        total_credit = 0.0

        for acc in cadrage["collected_accounts"]:
            if acc["category"] not in ("COLLECTEE", "INTRACOM_4452"):
                continue
            solde = round(float(acc["solde_restant"]), 2)
            if abs(solde) < 0.01:
                continue
            if solde > 0:
                lines.append({
                    "account_num": acc["account_num"],
                    "line_label": f"Liquidation CA3 — {acc['account_label']} ({p_label})",
                    "debit": solde,
                    "credit": 0.0,
                })
                total_debit = round(total_debit + solde, 2)
            else:
                amt = abs(solde)
                lines.append({
                    "account_num": acc["account_num"],
                    "line_label": f"Liquidation CA3 — {acc['account_label']} ({p_label})",
                    "debit": 0.0,
                    "credit": amt,
                })
                total_credit = round(total_credit + amt, 2)

        for acc in cadrage["deductible_accounts"]:
            if acc["category"] not in ("ABS", "IMMOBILISATIONS", "CREDIT_REPORTE", "ACOMPTE_CA12"):
                continue
            solde = round(float(acc["solde_restant"]), 2)
            if abs(solde) < 0.01:
                continue
            if solde > 0:
                lines.append({
                    "account_num": acc["account_num"],
                    "line_label": f"Liquidation CA3 — {acc['account_label']} ({p_label})",
                    "debit": 0.0,
                    "credit": solde,
                })
                total_credit = round(total_credit + solde, 2)
            else:
                amt = abs(solde)
                lines.append({
                    "account_num": acc["account_num"],
                    "line_label": f"Liquidation CA3 — {acc['account_label']} ({p_label})",
                    "debit": amt,
                    "credit": 0.0,
                })
                total_debit = round(total_debit + amt, 2)

        if not lines:
            raise HTTPException(
                status_code=400,
                detail="Les comptes de TVA collectée (4457* / 4452) et déductible (4456*) sont déjà soldés — aucune OD CA3 à générer.",
            )

        diff = round(total_debit - total_credit, 2)
        booked_decaisser = 0.0
        booked_credit = 0.0
        rounding_diff = 0.0

        if round_to_euro and abs(diff) > 0.01:
            rounded_abs = float(_round_euro_half_up(abs(diff)))
            signed_rounded = rounded_abs if diff > 0 else -rounded_abs
            if signed_rounded > 0:
                _ensure_account(db, company_id, "445510", "TVA à décaisser", 4)
                lines.append({
                    "account_num": "445510",
                    "line_label": f"TVA nette à décaisser CA3 arrondie ({p_label})",
                    "debit": 0.0,
                    "credit": rounded_abs,
                })
                booked_decaisser = rounded_abs
            elif signed_rounded < 0:
                _ensure_account(db, company_id, "445670", "Crédit de TVA à reporter", 4)
                lines.append({
                    "account_num": "445670",
                    "line_label": f"Crédit de TVA à reporter CA3 arrondi ({p_label})",
                    "debit": rounded_abs,
                    "credit": 0.0,
                })
                booked_credit = rounded_abs

            rounding_diff = round(diff - signed_rounded, 2)
            if rounding_diff > 0.005:
                _ensure_account(db, company_id, "758000", "Produits divers de gestion courante", 7, category="PRODUITS")
                lines.append({
                    "account_num": "758000",
                    "line_label": f"Différence d'arrondi DGFiP TVA ({p_label})",
                    "debit": 0.0,
                    "credit": round(rounding_diff, 2),
                })
            elif rounding_diff < -0.005:
                _ensure_account(db, company_id, "658000", "Charges diverses de gestion courante", 6, category="CHARGES")
                lines.append({
                    "account_num": "658000",
                    "line_label": f"Différence d'arrondi DGFiP TVA ({p_label})",
                    "debit": round(abs(rounding_diff), 2),
                    "credit": 0.0,
                })
        else:
            if diff > 0.01:
                _ensure_account(db, company_id, "445510", "TVA à décaisser", 4)
                lines.append({
                    "account_num": "445510",
                    "line_label": f"TVA nette à décaisser CA3 ({p_label})",
                    "debit": 0.0,
                    "credit": diff,
                })
                booked_decaisser = diff
            elif diff < -0.01:
                _ensure_account(db, company_id, "445670", "Crédit de TVA à reporter", 4)
                lines.append({
                    "account_num": "445670",
                    "line_label": f"Crédit de TVA à reporter CA3 ({p_label})",
                    "debit": round(abs(diff), 2),
                    "credit": 0.0,
                })
                booked_credit = round(abs(diff), 2)

        suffix = (period_code or target_date.strftime("%m")).strip().upper()
        entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fiscal_year_id,
                journal_code="OD",
                ecriture_date=target_date,
                piece_ref=f"CA3-{fy.millesime}-{suffix}",
                piece_date=target_date,
                label=f"OD Déclaration & Liquidation TVA CA3 — {p_label}",
                validate_immediately=False,
                source="TVA_CA3",
                lines=lines,
            ),
        )
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="OD_TVA_CA3",
            reference=entry.ecriture_num,
            payload={
                "mode": "CA3",
                "period_code": period_code or "ANNUEL",
                "period_label": p_label,
                "round_to_euro": round_to_euro,
                "rounding_diff": rounding_diff,
                "tva_a_decaisser": booked_decaisser,
                "credit_tva": booked_credit,
                "lines_count": len(lines),
            },
            actor_name=actor_name,
        )
        db.commit()
        updated_cadrage = compute_detailed_tva_cadrage(db, company_id, fiscal_year_id)
        return {
            "mode": "CA3",
            "entry_id": entry.id,
            "ecriture_num": entry.ecriture_num,
            "tva_a_decaisser": round(booked_decaisser, 2),
            "credit_tva": round(booked_credit, 2),
            "round_to_euro": round_to_euro,
            "rounding_diff": rounding_diff,
            "label": entry.label,
            "cadrage_tva": updated_cadrage,
        }

    raise HTTPException(status_code=400, detail=f"Mode OD TVA inconnu : '{mode}'. Utilisez 'CA3' ou 'REGULARISATION'.")


def get_account_workpaper(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    account_num: str,
    comp_aux_num: Optional[str] = None,
) -> dict:
    """Drill-down complet Compte par Compte (et par Tiers Auxiliaire sur 401/411)."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    acc = db.query(Account).filter(Account.company_id == company_id, Account.number == account_num).first()

    q_all = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.account_num == account_num,
        )
        .order_by(JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
        .all()
    )

    prev_fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == fy.millesime - 1)
        .first()
    )
    lines_n1_acc = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == prev_fy.id,
            EntryLine.account_num == account_num,
        )
        .all()
        if prev_fy
        else []
    )
    acc_states = {
        s.account_num: s
        for s in db.query(AccountRevisionState)
        .filter(AccountRevisionState.company_id == company_id, AccountRevisionState.fiscal_year_id == fiscal_year_id)
        .all()
    }
    auxiliaries = _build_auxiliaries_summary(account_num, [l for l, _ in q_all], lines_n1_acc, acc_states)

    q = [(l, e) for l, e in q_all if not comp_aux_num or _norm_aux(l) == comp_aux_num]

    entry_ids = [e.id for _, e in q]
    ged_by_entry = {}
    if entry_ids:
        for gd in (
            db.query(GedDocument)
            .filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id.in_(entry_ids))
            .all()
        ):
            if gd.linked_entry_id and gd.linked_entry_id not in ged_by_entry:
                ged_by_entry[gd.linked_entry_id] = gd

    movements = []
    running = 0.0
    total_d = 0.0
    total_c = 0.0
    pointed_count = 0
    unlettred_count = 0
    aux_lib_resolved = None

    for line, entry in q:
        running = round(running + line.debit - line.credit, 2)
        total_d += line.debit
        total_c += line.credit
        if line.is_pointed:
            pointed_count += 1
        if not line.ecriture_let:
            unlettred_count += 1
        if comp_aux_num and not aux_lib_resolved:
            aux_lib_resolved = _aux_display_label(line, comp_aux_num)
        gd = ged_by_entry.get(entry.id)
        movements.append({
            "line_id": line.id,
            "entry_id": entry.id,
            "ecriture_num": entry.ecriture_num,
            "journal_code": entry.journal_code,
            "ecriture_date": str(entry.ecriture_date),
            "piece_ref": entry.piece_ref,
            "comp_aux_num": line.comp_aux_num,
            "comp_aux_lib": line.comp_aux_lib,
            "line_label": line.line_label,
            "debit": line.debit,
            "credit": line.credit,
            "solde_cumule": running,
            "ecriture_let": line.ecriture_let,
            "is_pointed": bool(line.is_pointed),
            "entry_status": entry.status,
            "can_reclassify": entry.status != "VALIDE" and not fy.is_closed,
            "ged_doc_id": gd.id if gd else None,
            "ged_filename": gd.filename if gd else None,
        })

    skey = _state_key(account_num, comp_aux_num)
    st = acc_states.get(skey)

    solde_n1 = 0.0
    if prev_fy:
        if comp_aux_num:
            solde_n1 = round(sum(l.debit - l.credit for l in lines_n1_acc if _norm_aux(l) == comp_aux_num), 2)
        else:
            solde_n1 = round(sum(l.debit - l.credit for l in lines_n1_acc), 2)

    var_eur = round(running - solde_n1, 2)
    var_pct = round((var_eur / abs(solde_n1)) * 100, 1) if abs(solde_n1) >= 1.0 else (100.0 if abs(running) > 0 else 0.0)
    flux_flag = abs(var_pct) >= 20.0 and abs(var_eur) >= 1000.0

    return {
        "account_num": account_num,
        "account_label": acc.label if acc else (movements[0]["line_label"] if movements else account_num),
        "is_collective": _is_collective(account_num),
        "is_lettrable": _is_lettrable_account(account_num),
        "is_fy_closed": bool(fy.is_closed),
        "comp_aux_num": comp_aux_num,
        "comp_aux_lib": aux_lib_resolved or (comp_aux_num if comp_aux_num else None),
        "auxiliaries": auxiliaries,
        "total_debit": round(total_d, 2),
        "total_credit": round(total_c, 2),
        "solde_n": running,
        "solde_n1": solde_n1,
        "variation_eur": var_eur,
        "pointed_count": pointed_count,
        "total_movements": len(movements),
        "warnings": _account_auto_warnings(
            account_num, running, len(movements) - pointed_count, unlettred_count, flux_alert=flux_flag, var_pct=var_pct
        ),
        "revision_state": {
            "status": st.status if st else "A_REVISER",
            "note": st.note if st else "",
            "client_question": st.client_question if st else "",
            "client_answer": st.client_answer if st else "",
            "reviewed_by": st.reviewed_by if st else "",
            "updated_at": st.updated_at.isoformat() if st and st.updated_at else None,
        },
        "movements": movements,
    }


def update_account_revision_state(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    account_num: str,
    status: Optional[str] = None,
    note: Optional[str] = None,
    client_question: Optional[str] = None,
    client_answer: Optional[str] = None,
    reviewed_by: str = "Claire Moreau (EC)",
    comp_aux_num: Optional[str] = None,
    role: Optional[str] = None,
) -> dict:
    if status == "VALIDE_EC" and role and role.strip().upper() != "EXPERT_COMPTABLE":
        raise HTTPException(
            status_code=403,
            detail="Le visa Expert-Comptable (VALIDE_EC) est réservé au rôle Expert-Comptable (NP 2300).",
        )
    skey = _state_key(account_num, comp_aux_num)
    st = (
        db.query(AccountRevisionState)
        .filter(
            AccountRevisionState.company_id == company_id,
            AccountRevisionState.fiscal_year_id == fiscal_year_id,
            AccountRevisionState.account_num == skey,
        )
        .first()
    )
    if not st:
        st = AccountRevisionState(
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            account_num=skey,
        )
        db.add(st)
    if status is not None:
        st.status = status
    if note is not None:
        st.note = note
    if client_question is not None:
        st.client_question = client_question
    if client_answer is not None:
        st.client_answer = client_answer
    st.reviewed_by = reviewed_by
    st.updated_at = datetime.utcnow()
    if status is not None:
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="REVISION_ACCOUNT_STATUS",
            reference=skey,
            payload={"fiscal_year_id": fiscal_year_id, "status": st.status, "has_note": bool(st.note)},
            actor_name=reviewed_by,
        )
    db.commit()
    return {"account_num": account_num, "comp_aux_num": comp_aux_num, "status": st.status, "reviewed_by": st.reviewed_by}


def toggle_line_pointage(db: Session, company_id: int, line_id: int) -> dict:
    row = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company_id, EntryLine.id == line_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Ligne introuvable.")
    line, entry = row
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : modification du pointage interdite.")
    line.is_pointed = not bool(line.is_pointed)
    db.commit()
    return {"line_id": line.id, "is_pointed": line.is_pointed}


def point_all_account_lines(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    account_num: str,
    pointed: bool = True,
    comp_aux_num: Optional[str] = None,
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : modification du pointage interdite.")
    lines = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.account_num == account_num,
        )
        .all()
    )
    if comp_aux_num:
        lines = [l for l in lines if _norm_aux(l) == comp_aux_num]
    for l in lines:
        l.is_pointed = pointed
    db.commit()
    return {"account_num": account_num, "comp_aux_num": comp_aux_num, "updated_lines": len(lines), "is_pointed": pointed}


def reclassify_single_line(
    db: Session,
    company_id: int,
    line_id: int,
    new_account_num: str,
    actor_name: str = "Cabinet",
) -> dict:
    row = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company_id, EntryLine.id == line_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Ligne introuvable.")
    line, entry = row
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : réimputation interdite.")
    if entry.status == "VALIDE":
        raise HTTPException(
            status_code=400,
            detail="Écriture validée et scellée PAF : passez une OD de reclassement pour préserver l'intangibilité.",
        )
    target_acc = (new_account_num or "").strip()
    if not target_acc:
        raise HTTPException(status_code=400, detail="Le nouveau compte comptable est obligatoire.")
    if target_acc.startswith("79"):
        raise HTTPException(status_code=400, detail="Compte 79x interdit en PCG 2025 (ANC 2022-06).")
    acc = db.query(Account).filter(Account.company_id == company_id, Account.number == target_acc).first()
    old_acc = line.account_num
    line.account_num = target_acc
    line.account_label = acc.label if acc else f"Compte {target_acc}"
    append_audit_block(
        db=db,
        company_id=company_id,
        event_type="REVISION_RECLASSIFY",
        reference=entry.ecriture_num,
        payload={"line_id": line.id, "from_account": old_acc, "to_account": target_acc},
        actor_name=actor_name,
    )
    db.commit()
    return {"line_id": line.id, "from_account": old_acc, "to_account": target_acc}


def post_revision_od_for_account(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    od_type: str,  # CCA, PCA, FNP, FAE, PROVISION, RECLASSEMENT
    account_num: str,
    counterpart_account: str,
    label: str,
    amount_ht: float,
    tva_rate: float = 0.0,
    auto_extourne_n1: bool = True,
    direction: str = "CREDIT_ACCOUNT",
    actor_name: str = "Cabinet",
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : passation d'OD de révision interdite.")
    amt = round(float(amount_ht or 0.0), 2)
    if amt <= 0:
        raise HTTPException(status_code=400, detail="Le montant HT de l'OD doit être strictement positif.")

    if od_type in ("CCA", "PCA", "FNP", "FAE"):
        from .revision_pro import generate_cutoff_prorata_with_extourne
        res = generate_cutoff_prorata_with_extourne(
            db=db,
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            cutoff_type=od_type,
            base_account=account_num,
            label=label,
            total_amount_ht=amt,
            period_start=None,
            period_end=None,
            tva_rate=tva_rate,
            auto_extourne_n1=auto_extourne_n1,
            actor=actor_name,
        )
        return {
            "ecriture_num": res["ecriture_num"],
            "od_type": od_type,
            "extourne_ecriture_num": res.get("extourne_ecriture_num"),
            "extourne_date": res.get("extourne_date"),
        }

    # PROVISION ou RECLASSEMENT direct depuis le compte révisé
    cp_acc = (counterpart_account or "").strip()
    if not cp_acc:
        raise HTTPException(status_code=400, detail="Le compte de contrepartie est obligatoire.")
    if cp_acc.startswith("79") or account_num.startswith("79"):
        raise HTTPException(status_code=400, detail="Compte 79x interdit en PCG 2025 (ANC 2022-06).")

    _ensure_account(db, company_id, cp_acc, f"Compte {cp_acc}", int(cp_acc[0]) if cp_acc[0].isdigit() else 6, "GENERAL")
    _ensure_account(db, company_id, account_num, f"Compte {account_num}", int(account_num[0]) if account_num[0].isdigit() else 4, "GENERAL")

    if (direction or "").strip().upper() == "DEBIT_ACCOUNT":
        lines = [
            {"account_num": account_num, "line_label": label, "debit": amt, "credit": 0.0},
            {"account_num": cp_acc, "line_label": label, "debit": 0.0, "credit": amt},
        ]
    else:
        lines = [
            {"account_num": cp_acc, "line_label": label, "debit": amt, "credit": 0.0},
            {"account_num": account_num, "line_label": label, "debit": 0.0, "credit": amt},
        ]
    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=fy.end_date,
            piece_ref=f"REV-{od_type}-{account_num}",
            piece_date=fy.end_date,
            label=f"OD Révision ({od_type}) — {label}",
            validate_immediately=False,
            source="REVISION",
            lines=lines,
        ),
    )
    append_audit_block(
        db=db,
        company_id=company_id,
        event_type="REVISION_OD",
        reference=entry.ecriture_num,
        payload={"od_type": od_type, "account_num": account_num, "counterpart": cp_acc, "amount_ht": amt, "direction": direction},
        actor_name=actor_name,
    )
    db.commit()
    return {"ecriture_num": entry.ecriture_num, "od_type": od_type}


def update_revision_cycle(
    db: Session,
    company_id: int,
    cycle_id: int,
    status: str | None = None,
    reviewer_comment: str | None = None,
    client_question: str | None = None,
    client_answer: str | None = None,
    guide_items: list | None = None,
    actor_name: str = "Cabinet",
    role: Optional[str] = None,
) -> dict:
    if status == "VALIDE_EC" and role and role.strip().upper() != "EXPERT_COMPTABLE":
        raise HTTPException(
            status_code=403,
            detail="Le visa Expert-Comptable (VALIDE_EC) est réservé au rôle Expert-Comptable (NP 2300).",
        )
    c = db.query(RevisionCycle).filter(RevisionCycle.id == cycle_id, RevisionCycle.company_id == company_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Cycle introuvable.")
    if status is not None:
        c.status = status
    if reviewer_comment is not None:
        c.reviewer_comment = reviewer_comment
    if client_question is not None:
        c.client_question = client_question
    if client_answer is not None:
        c.client_answer = client_answer
    if guide_items is not None:
        c.guide_json = json.dumps(guide_items, ensure_ascii=False)
    c.updated_at = datetime.utcnow()
    parsed = _parse_guide_items(c)
    completed = sum(1 for g in parsed if g.get("answer") in ("OUI", "NON", "NA"))
    if status is not None:
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="REVISION_CYCLE_STATUS",
            reference=c.cycle_code,
            payload={"fiscal_year_id": c.fiscal_year_id, "status": c.status, "guide_completed": completed},
            actor_name=actor_name,
        )
    db.commit()
    return {
        "id": c.id,
        "cycle_code": c.cycle_code,
        "status": c.status,
        "guide_completed_count": completed,
        "guide_total_count": len(parsed),
    }
