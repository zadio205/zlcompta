"""Outils MCP exposés aux assistants IA.

Trois périmètres :
- zlcompta:lecture  → consultation (aucune modification) ;
- zlcompta:revision → notes / statuts de révision, questions client, pointage ;
- zlcompta:saisie   → écritures en brouillard, lettrage, rapprochement bancaire.

Garde-fous :
- chaque appel est contrôlé (périmètre + dossiers autorisés) et journalisé (mcp_call_logs) ;
- chaque modification est inscrite dans la piste d'audit chaînée SHA-256 (PAF) au nom de l'IA ;
- l'IA ne valide jamais une écriture (statut OUVERTE / brouillard) et ne pose jamais le statut
  « VALIDE_EC » réservé à l'expert-comptable ;
- partie double contrôlée avant toute saisie (+ mode simulation).
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Callable, Literal, Optional

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import (
    Account,
    AccountRevisionState,
    AuditChainBlock,
    BankTransaction,
    Company,
    EntryLine,
    FiscalYear,
    GedDocument,
    Journal,
    JournalEntry,
    McpCallLog,
    RevisionCycle,
)
from ..schemas import ApiModel, EntryLineCreate, JournalEntryCreate
from ..services.accounting import (
    PCG_2025_START,
    apply_lettrage,
    compute_auxiliary_and_aged_balance,
    compute_financial_statements,
    compute_general_ledger,
    compute_trial_balance,
    create_journal_entry,
    unlettrage_lines,
)
from ..services.banking import book_bank_transaction, get_bank_reconciliation_state
from ..services.paf import append_audit_block, verify_audit_chain
from ..services.tva import find_vat_lock, is_vat_neutral
from ..services.revision import (
    get_account_workpaper,
    get_revision_dossier,
    update_account_revision_state,
    update_revision_cycle,
)
from .security import SCOPE_LECTURE, SCOPE_REVISION, SCOPE_SAISIE, Principal, current_principal

ACTOR_ROLE = "IA_MCP"
MAX_LIMIT = 500

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
WRITE_IDEMPOTENT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WRITE_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)

REVISION_STATUSES_IA = ("A_REVISER", "EN_COURS", "REVISE", "A_JUSTIFIER")
CYCLE_STATUSES_IA = ("A_REVISER", "REVISE")


# --------------------------------------------------------------------------------------
# Exécution contrôlée : droits, session SQL, journalisation, erreurs lisibles par l'IA
# --------------------------------------------------------------------------------------

def _summarize_args(args: dict) -> str:
    try:
        raw = json.dumps(args, ensure_ascii=False, default=str)
    except Exception:  # pragma: no cover
        raw = str(args)
    return raw[:4000]


def _log_call(p: Optional[Principal], tool: str, company_id: Optional[int], args: dict, status: str, error: str, started: float) -> None:
    try:
        with SessionLocal() as db:
            db.add(
                McpCallLog(
                    token_id=p.token_id if p else None,
                    actor_name=p.actor_name if p else "",
                    client_id=p.client_id if p else "",
                    tool_name=tool,
                    company_id=company_id,
                    arguments_json=_summarize_args(args),
                    status=status,
                    error_message=error[:2000],
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            )
            db.commit()
    except Exception:  # la journalisation ne doit jamais faire échouer l'outil
        pass


def _run(tool: str, scope: str, company_id: Optional[int], args: dict, fn: Callable[[Session, Principal], Any]) -> Any:
    started = time.perf_counter()
    p = current_principal()
    if p is None:
        _log_call(None, tool, company_id, args, "REFUSE", "non authentifié", started)
        raise ToolError("Accès refusé : aucun jeton ZLCompta valide.")
    if not p.has_scope(scope):
        _log_call(p, tool, company_id, args, "REFUSE", f"périmètre {scope} manquant", started)
        raise ToolError(f"Accès refusé : cet outil nécessite le périmètre « {scope} », absent de votre jeton.")
    if company_id is not None and not p.can_access_company(company_id):
        _log_call(p, tool, company_id, args, "REFUSE", "dossier non autorisé", started)
        raise ToolError(f"Accès refusé : le dossier {company_id} n'est pas autorisé pour ce jeton.")
    db = SessionLocal()
    try:
        if company_id is not None and not db.query(Company.id).filter(Company.id == company_id).first():
            raise ToolError(f"Dossier {company_id} introuvable. Utilisez lister_dossiers.")
        result = fn(db, p)
        _log_call(p, tool, company_id, args, "OK", "", started)
        return result
    except ToolError as e:
        db.rollback()
        _log_call(p, tool, company_id, args, "ERREUR", str(e), started)
        raise
    except HTTPException as e:
        db.rollback()
        _log_call(p, tool, company_id, args, "ERREUR", str(e.detail), started)
        raise ToolError(str(e.detail)) from e
    except Exception as e:
        db.rollback()
        _log_call(p, tool, company_id, args, "ERREUR", repr(e), started)
        raise ToolError(f"Erreur interne ZLCompta : {e}") from e
    finally:
        db.close()


def _audit(db: Session, p: Principal, company_id: int, event: str, reference: str, payload: dict) -> str:
    payload = {**payload, "via": "MCP", "client_id": p.client_id, "token_id": p.token_id}
    block = append_audit_block(
        db,
        company_id=company_id,
        event_type=event,
        reference=str(reference)[:100],
        payload=payload,
        actor_name=p.actor_name[:120],
        actor_role=ACTOR_ROLE,
    )
    db.commit()
    return block.block_hash


def _fy(db: Session, company_id: int, fiscal_year_id: int) -> FiscalYear:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise ToolError(f"Exercice {fiscal_year_id} introuvable pour le dossier {company_id}. Utilisez lister_dossiers.")
    return fy


def _lim(n: int, default: int = 50) -> int:
    try:
        n = int(n)
    except Exception:
        n = default
    return max(1, min(n, MAX_LIMIT))


def _line_dict(l: EntryLine) -> dict:
    return {
        "ligne_id": l.id,
        "compte": l.account_num,
        "libelle_compte": l.account_label,
        "comp_aux_num": l.comp_aux_num or "",
        "comp_aux_lib": l.comp_aux_lib or "",
        "libelle": l.line_label,
        "debit": round(l.debit or 0.0, 2),
        "credit": round(l.credit or 0.0, 2),
        "lettrage": l.ecriture_let or "",
        "date_lettrage": str(l.date_let) if l.date_let else None,
        "pointe": bool(l.is_pointed),
        "taux_tva": l.tva_rate,
    }


def _entry_dict(e: JournalEntry, with_lines: bool = True) -> dict:
    d = {
        "ecriture_id": e.id,
        "numero": e.ecriture_num,
        "journal": e.journal_code,
        "date": str(e.ecriture_date),
        "piece_ref": e.piece_ref,
        "date_piece": str(e.piece_date) if e.piece_date else None,
        "libelle": e.label,
        "statut": e.status,
        "source": e.source,
        "total": round(sum(l.debit or 0.0 for l in e.lines), 2),
    }
    if with_lines:
        d["lignes"] = [_line_dict(l) for l in e.lines]
    return d


# --------------------------------------------------------------------------------------
# Schémas d'entrée
# --------------------------------------------------------------------------------------

class LigneEcriture(ApiModel):
    compte: str = Field(description="Numéro de compte PCG (ex. 401000, 606100, 445660, 512000).")
    libelle: str = Field(description="Libellé de la ligne.")
    debit: float = Field(0.0, ge=0, description="Montant au débit en euros (0 si crédit).")
    credit: float = Field(0.0, ge=0, description="Montant au crédit en euros (0 si débit).")
    comp_aux_num: str = Field("", description="Compte auxiliaire tiers (ex. F-ORANGE) pour 401/411, sinon vide.")
    comp_aux_lib: str = Field("", description="Libellé du tiers auxiliaire.")
    taux_tva: Optional[float] = Field(None, description="Taux de TVA de la ligne (20, 10, 5.5, 2.1) si pertinent.")


# --------------------------------------------------------------------------------------
# Enregistrement des outils
# --------------------------------------------------------------------------------------

def register_tools(mcp: MCPServer) -> None:  # noqa: C901 — liste d'outils déclarative

    # ============================ LECTURE ============================

    @mcp.tool(title="Lister les dossiers clients", annotations=READ)
    def lister_dossiers() -> dict:
        """Liste les dossiers (sociétés) accessibles avec leurs exercices comptables (id, millésime, dates, clôture).
        Point de départ : les autres outils demandent company_id et fiscal_year_id."""

        def fn(db: Session, p: Principal):
            q = db.query(Company).order_by(Company.name.asc())
            out = []
            for c in q.all():
                if not p.can_access_company(c.id):
                    continue
                fys = db.query(FiscalYear).filter(FiscalYear.company_id == c.id).order_by(FiscalYear.start_date.desc()).all()
                out.append({
                    "company_id": c.id,
                    "nom": c.name,
                    "siren": c.siren,
                    "forme": c.legal_form,
                    "regime_fiscal": f"{c.tax_system} / {c.tax_regime}",
                    "regime_tva": c.tva_regime,
                    "mission": c.mission_type,
                    "exercices": [
                        {"fiscal_year_id": f.id, "libelle": f.label, "millesime": f.millesime, "debut": str(f.start_date), "fin": str(f.end_date), "cloture": bool(f.is_closed)}
                        for f in fys
                    ],
                })
            return {"dossiers": out, "nombre": len(out), "vos_droits": p.scopes}

        return _run("lister_dossiers", SCOPE_LECTURE, None, {}, fn)

    @mcp.tool(title="Fiche dossier", annotations=READ)
    def fiche_dossier(company_id: int) -> dict:
        """Fiche d'identité d'un dossier : SIREN/SIRET, TVA, régimes, dirigeant, mission, notes internes du cabinet."""

        def fn(db: Session, p: Principal):
            c = db.query(Company).filter(Company.id == company_id).first()
            return {
                "company_id": c.id, "nom": c.name, "siren": c.siren, "siret": c.siret, "tva_intracom": c.tva_intracom,
                "ape": c.ape_code, "forme": c.legal_form, "capital": c.capital_social, "adresse": f"{c.address} {c.postal_code} {c.city}".strip(),
                "regime_fiscal": c.tax_regime, "imposition": c.tax_system, "regime_tva": c.tva_regime,
                "dirigeant": c.director_name, "activite": c.activity_description, "mission": c.mission_type,
                "honoraires_annuels": c.mission_fee_annual, "kyc": c.kyc_status, "sie": c.sie_name,
                "notes_internes": c.internal_notes or "",
            }

        return _run("fiche_dossier", SCOPE_LECTURE, company_id, {"company_id": company_id}, fn)

    @mcp.tool(title="Plan comptable", annotations=READ)
    def plan_comptable(company_id: int, prefixe: Optional[str] = None, recherche: Optional[str] = None, limite: int = 200) -> dict:
        """Comptes du plan comptable du dossier, filtrables par préfixe (ex. '6', '401') ou texte dans le libellé."""
        args = {"company_id": company_id, "prefixe": prefixe, "recherche": recherche, "limite": limite}

        def fn(db: Session, p: Principal):
            q = db.query(Account).filter(Account.company_id == company_id)
            if prefixe:
                q = q.filter(Account.number.startswith(prefixe))
            if recherche:
                q = q.filter(Account.label.ilike(f"%{recherche}%"))
            rows = q.order_by(Account.number.asc()).limit(_lim(limite, 200)).all()
            return {"comptes": [{"compte": a.number, "libelle": a.label, "classe": a.account_class, "categorie": a.category, "taux_tva_defaut": a.tva_default_rate} for a in rows]}

        return _run("plan_comptable", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Lister les journaux", annotations=READ)
    def lister_journaux(company_id: int) -> dict:
        """Journaux comptables du dossier (AC achats, VT ventes, BQ banque, OD…)."""

        def fn(db: Session, p: Principal):
            return {"journaux": [{"code": j.code, "libelle": j.label, "type": j.journal_type} for j in db.query(Journal).filter(Journal.company_id == company_id).all()]}

        return _run("lister_journaux", SCOPE_LECTURE, company_id, {"company_id": company_id}, fn)

    @mcp.tool(title="Rechercher des écritures", annotations=READ)
    def rechercher_ecritures(
        company_id: int,
        fiscal_year_id: int,
        journal: Optional[str] = None,
        date_debut: Optional[date] = None,
        date_fin: Optional[date] = None,
        compte_prefixe: Optional[str] = None,
        texte: Optional[str] = None,
        statut: Optional[Literal["OUVERTE", "VALIDE"]] = None,
        montant_min: Optional[float] = None,
        montant_max: Optional[float] = None,
        limite: int = 50,
        decalage: int = 0,
    ) -> dict:
        """Recherche d'écritures (journal, période, compte, texte dans libellé/pièce, statut, fourchette de montant).
        Retourne les écritures avec leurs lignes (ligne_id utiles pour lettrer/pointer). Pagination : limite / decalage."""
        args = {k: v for k, v in locals().items() if k not in ("fn",)}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            q = db.query(JournalEntry).filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
            if journal:
                q = q.filter(JournalEntry.journal_code == journal)
            if date_debut:
                q = q.filter(JournalEntry.ecriture_date >= date_debut)
            if date_fin:
                q = q.filter(JournalEntry.ecriture_date <= date_fin)
            if statut:
                q = q.filter(JournalEntry.status == statut)
            if texte:
                like = f"%{texte}%"
                q = q.filter((JournalEntry.label.ilike(like)) | (JournalEntry.piece_ref.ilike(like)) | (JournalEntry.ecriture_num.ilike(like)))
            if compte_prefixe:
                q = q.filter(JournalEntry.lines.any(EntryLine.account_num.startswith(compte_prefixe)))
            entries = q.order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc()).all()
            if montant_min is not None or montant_max is not None:
                def _ok(e):
                    t = sum(l.debit or 0.0 for l in e.lines)
                    return (montant_min is None or t >= montant_min - 0.005) and (montant_max is None or t <= montant_max + 0.005)
                entries = [e for e in entries if _ok(e)]
            total = len(entries)
            start = max(0, int(decalage or 0))
            page = entries[start:start + _lim(limite)]
            return {"total": total, "decalage": start, "ecritures": [_entry_dict(e) for e in page]}

        return _run("rechercher_ecritures", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Détail d'une écriture", annotations=READ)
    def detail_ecriture(company_id: int, ecriture_id: int) -> dict:
        """Détail complet d'une écriture : lignes (ligne_id, lettrage, pointage), statut, empreinte PAF, pièce GED liée."""

        def fn(db: Session, p: Principal):
            e = db.query(JournalEntry).filter(JournalEntry.id == ecriture_id, JournalEntry.company_id == company_id).first()
            if not e:
                raise ToolError(f"Écriture {ecriture_id} introuvable.")
            d = _entry_dict(e)
            d["empreinte_paf"] = e.paf_hash
            d["fiscal_year_id"] = e.fiscal_year_id
            ged = db.query(GedDocument).filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id == e.id).all()
            d["pieces_ged"] = [{"piece_id": g.id, "fichier": g.filename, "categorie": g.category} for g in ged]
            return d

        return _run("detail_ecriture", SCOPE_LECTURE, company_id, {"company_id": company_id, "ecriture_id": ecriture_id}, fn)

    @mcp.tool(title="Balance générale", annotations=READ)
    def balance_generale(company_id: int, fiscal_year_id: int, compte_prefixe: Optional[str] = None, seulement_anomalies: bool = False) -> dict:
        """Balance générale (débit, crédit, soldes, comparatif N-1, anomalies de sens de solde)."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "compte_prefixe": compte_prefixe, "seulement_anomalies": seulement_anomalies}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            rows = compute_trial_balance(db, company_id, fiscal_year_id)
            if compte_prefixe:
                rows = [r for r in rows if str(r["account_num"]).startswith(compte_prefixe)]
            if seulement_anomalies:
                rows = [r for r in rows if r.get("anomaly")]
            return {
                "lignes": rows,
                "total_debit": round(sum(r["debit"] for r in rows), 2),
                "total_credit": round(sum(r["credit"] for r in rows), 2),
                "anomalies": sum(1 for r in rows if r.get("anomaly")),
            }

        return _run("balance_generale", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Balance auxiliaire et âgée", annotations=READ)
    def balance_auxiliaire(company_id: int, fiscal_year_id: int) -> dict:
        """Balances auxiliaires clients/fournisseurs avec balance âgée (retards de paiement)."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return compute_auxiliary_and_aged_balance(db, company_id, fiscal_year_id)

        return _run("balance_auxiliaire", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id}, fn)

    @mcp.tool(title="Grand livre", annotations=READ)
    def grand_livre(
        company_id: int,
        fiscal_year_id: int,
        compte_prefixe: str,
        non_lettrees_seulement: bool = False,
        non_pointees_seulement: bool = False,
        limite_mouvements: int = 300,
    ) -> dict:
        """Grand livre d'un compte ou d'une racine (ex. '411', '512000') avec solde cumulé, lettrage et pièce GED liée."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            data = compute_general_ledger(db, company_id, fiscal_year_id, compte_prefixe)
            pointed_ids = set()
            if non_pointees_seulement:
                pointed_ids = {
                    lid for (lid,) in db.query(EntryLine.id).join(JournalEntry)
                    .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, EntryLine.is_pointed.is_(True))
                    .all()
                }
            budget = _lim(limite_mouvements, 300)
            tronque = False
            for acc in data:
                movs = acc["movements"]
                if non_lettrees_seulement:
                    movs = [m for m in movs if not m.get("ecriture_let")]
                if non_pointees_seulement:
                    movs = [m for m in movs if m["line_id"] not in pointed_ids]
                if len(movs) > budget:
                    movs, tronque = movs[:budget], True
                budget = max(0, budget - len(movs))
                acc["movements"] = movs
            return {"comptes": data, "tronque": tronque}

        return _run("grand_livre", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="États financiers", annotations=READ)
    def etats_financiers(company_id: int, fiscal_year_id: int) -> dict:
        """Bilan, compte de résultat et soldes intermédiaires de gestion de l'exercice."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return compute_financial_statements(db, company_id, fiscal_year_id)

        return _run("etats_financiers", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id}, fn)

    @mcp.tool(title="Propositions de lettrage", annotations=READ)
    def propositions_lettrage(company_id: int, fiscal_year_id: int, compte: str, comp_aux_num: Optional[str] = None, limite: int = 50) -> dict:
        """Propose des groupes de lignes non lettrées qui s'équilibrent sur un compte (ex. 411000, 401000, 471000) :
        même pièce, même tiers + même montant, ou montant identique débit/crédit. N'écrit rien : utilisez ensuite lettrer."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "compte": compte, "comp_aux_num": comp_aux_num}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            q = (
                db.query(EntryLine, JournalEntry).join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
                .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, EntryLine.account_num == compte)
            )
            rows = [(l, e) for l, e in q.all() if not l.ecriture_let and (not comp_aux_num or (l.comp_aux_num or "") == comp_aux_num)]
            used: set[int] = set()
            props = []

            def _push(group, motif):
                ids = [l.id for l, _ in group]
                if any(i in used for i in ids):
                    return
                d = round(sum(l.debit or 0 for l, _ in group), 2)
                c = round(sum(l.credit or 0 for l, _ in group), 2)
                if abs(d - c) > 0.009 or d <= 0:
                    return
                used.update(ids)
                props.append({
                    "motif": motif, "montant": d, "ligne_ids": ids,
                    "lignes": [{"ligne_id": l.id, "date": str(e.ecriture_date), "piece": e.piece_ref, "libelle": l.line_label, "debit": l.debit, "credit": l.credit, "tiers": l.comp_aux_num} for l, e in group],
                })

            by_piece = defaultdict(list)
            for l, e in rows:
                if e.piece_ref:
                    by_piece[(l.comp_aux_num or "", e.piece_ref)].append((l, e))
            for (_aux, piece), grp in by_piece.items():
                if len(grp) >= 2:
                    _push(grp, f"même pièce {piece}")
            debits = [(l, e) for l, e in rows if (l.debit or 0) > 0 and l.id not in used]
            credits = [(l, e) for l, e in rows if (l.credit or 0) > 0 and l.id not in used]
            for same_aux in (True, False):
                for ld in debits:
                    if ld[0].id in used:
                        continue
                    for lc in credits:
                        if lc[0].id in used:
                            continue
                        if same_aux and (ld[0].comp_aux_num or "") != (lc[0].comp_aux_num or ""):
                            continue
                        if abs((ld[0].debit or 0) - (lc[0].credit or 0)) < 0.005:
                            _push([ld, lc], "même tiers, même montant" if same_aux else "même montant")
                            break
            return {
                "compte": compte,
                "lignes_non_lettrees": len(rows),
                "solde_non_lettre": round(sum((l.debit or 0) - (l.credit or 0) for l, _ in rows), 2),
                "propositions": props[: _lim(limite)],
            }

        return _run("propositions_lettrage", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Banque et rapprochement", annotations=READ)
    def rapprochement_bancaire(company_id: int, fiscal_year_id: int, seulement_non_rapprochees: bool = True, limite: int = 100) -> dict:
        """État du rapprochement bancaire (solde 512 vs relevé, écart, suspens) et opérations bancaires importées
        (transaction_id, compte suggéré) à comptabiliser."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "seulement_non_rapprochees": seulement_non_rapprochees}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            state = get_bank_reconciliation_state(db, company_id, fiscal_year_id)
            q = db.query(BankTransaction).filter(BankTransaction.company_id == company_id)
            if seulement_non_rapprochees:
                q = q.filter(BankTransaction.reconciled.is_(False))
            txs = q.order_by(BankTransaction.booking_date.desc()).limit(_lim(limite, 100)).all()
            synthese = {k: v for k, v in state.items() if not isinstance(v, (list, dict))}
            return {
                "synthese": synthese,
                "regles_affectation": state.get("rules", []),
                "operations": [
                    {"transaction_id": t.id, "date": str(t.booking_date), "libelle": t.label, "montant": round(t.amount_cents / 100, 2),
                     "devise": t.currency, "en_cours": bool(t.is_pending), "rapprochee": bool(t.reconciled),
                     "compte_suggere": t.suggested_account, "ecriture_id": t.linked_entry_id, "canal": t.source_channel,
                     "compte_banque": t.bank_account or "512000"}
                    for t in txs
                ],
            }

        return _run("rapprochement_bancaire", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Pièces justificatives (GED)", annotations=READ)
    def lister_pieces(company_id: int, statut: Optional[Literal["A_TRAITER", "A_VALIDER", "COMPTABILISE"]] = None, categorie: Optional[str] = None, limite: int = 50) -> dict:
        """Pièces de la GED (factures, Kbis, statuts…) avec résumé OCR (fournisseur, montants, dates) et écriture liée.
        statut=A_TRAITER donne les pièces en attente de saisie."""
        args = {"company_id": company_id, "statut": statut, "categorie": categorie, "limite": limite}

        def fn(db: Session, p: Principal):
            q = db.query(GedDocument).filter(GedDocument.company_id == company_id)
            if statut:
                q = q.filter(GedDocument.status == statut)
            if categorie:
                q = q.filter(GedDocument.category == categorie)
            docs = q.order_by(GedDocument.uploaded_at.desc()).limit(_lim(limite)).all()
            out = []
            for g in docs:
                try:
                    ocr = json.loads(g.ocr_summary or "{}")
                except Exception:
                    ocr = {}
                out.append({"piece_id": g.id, "fichier": g.filename, "categorie": g.category, "dossier": g.folder, "statut": g.status,
                            "ecriture_id": g.linked_entry_id, "ocr": ocr, "depose_le": g.uploaded_at.isoformat() if g.uploaded_at else None})
            return {"pieces": out}

        return _run("lister_pieces", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Dossier de révision", annotations=READ)
    def dossier_revision(company_id: int, fiscal_year_id: int) -> dict:
        """Dossier de travail de révision : cycles (A..G) avec statut et guide, comptes avec soldes N/N-1, notes,
        questions client, alertes automatiques (non pointé, non lettré, sens de solde)."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return get_revision_dossier(db, company_id, fiscal_year_id)

        return _run("dossier_revision", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id}, fn)

    @mcp.tool(title="Feuille de travail d'un compte", annotations=READ)
    def feuille_travail_compte(company_id: int, fiscal_year_id: int, compte: str, comp_aux_num: Optional[str] = None) -> dict:
        """Feuille de travail d'un compte (ou d'un tiers sur 401/411) : mouvements, pointage, lettrage, note et statut de révision."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "compte": compte, "comp_aux_num": comp_aux_num}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return get_account_workpaper(db, company_id, fiscal_year_id, compte, comp_aux_num)

        return _run("feuille_travail_compte", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Vérifier la piste d'audit", annotations=READ)
    def verifier_piste_audit(company_id: int, derniers_evenements: int = 20) -> dict:
        """Vérifie l'intégrité de la piste d'audit chaînée SHA-256 (PAF) et liste les derniers événements (dont ceux de l'IA)."""

        def fn(db: Session, p: Principal):
            res = {k: v for k, v in verify_audit_chain(db, company_id).items() if k != "blocks"}
            blocks = (
                db.query(AuditChainBlock).filter(AuditChainBlock.company_id == company_id)
                .order_by(AuditChainBlock.block_index.desc()).limit(_lim(derniers_evenements, 20)).all()
            )
            return {
                "verification": res,
                "derniers_evenements": [
                    {"index": b.block_index, "date": b.timestamp.isoformat(), "auteur": b.actor_name, "role": b.actor_role,
                     "evenement": b.event_type, "reference": b.reference}
                    for b in blocks
                ],
            }

        return _run("verifier_piste_audit", SCOPE_LECTURE, company_id, {"company_id": company_id}, fn)

    # ============================ RÉVISION ============================

    @mcp.tool(title="Annoter un compte (révision)", annotations=WRITE)
    def annoter_compte(
        company_id: int,
        fiscal_year_id: int,
        compte: str,
        note: Optional[str] = None,
        mode_note: Literal["ajouter", "remplacer"] = "ajouter",
        statut: Optional[Literal["A_REVISER", "EN_COURS", "REVISE", "A_JUSTIFIER"]] = None,
        question_client: Optional[str] = None,
        reponse_client: Optional[str] = None,
        comp_aux_num: Optional[str] = None,
    ) -> dict:
        """Ajoute une note de révision sur un compte (ou un tiers), change son statut de révision, pose une question au client.
        Par défaut la note est AJOUTÉE (horodatée, signée) à la note existante. Le statut VALIDE_EC reste réservé à l'expert-comptable."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            if statut is not None and statut not in REVISION_STATUSES_IA:
                raise ToolError("Statut interdit pour l'IA : VALIDE_EC est réservé à l'expert-comptable.")
            new_note = note
            if note is not None and mode_note == "ajouter":
                skey = f"{compte}:{comp_aux_num}" if comp_aux_num else compte
                st = db.query(AccountRevisionState).filter(
                    AccountRevisionState.company_id == company_id,
                    AccountRevisionState.fiscal_year_id == fiscal_year_id,
                    AccountRevisionState.account_num == skey,
                ).first()
                previous = ((st.note if st else "") or "").strip()
                stamp = f"[{datetime.now().strftime('%d/%m/%Y %H:%M')} — {p.actor_name}] {note.strip()}"
                new_note = f"{previous}\n{stamp}" if previous else stamp
            res = update_account_revision_state(
                db, company_id, fiscal_year_id, compte, status=statut, note=new_note,
                client_question=question_client, client_answer=reponse_client, reviewed_by=p.actor_name[:120], comp_aux_num=comp_aux_num,
            )
            h = _audit(db, p, company_id, "MCP_REVISION_COMPTE", f"{compte}{'/' + comp_aux_num if comp_aux_num else ''}",
                       {"statut": statut, "note": (note or "")[:500], "question_client": (question_client or "")[:500]})
            return {**res, "note": new_note, "audit_hash": h}

        return _run("annoter_compte", SCOPE_REVISION, company_id, args, fn)

    @mcp.tool(title="Mettre à jour un cycle de révision", annotations=WRITE_IDEMPOTENT)
    def mettre_a_jour_cycle_revision(
        company_id: int,
        cycle_id: int,
        statut: Optional[Literal["A_REVISER", "REVISE"]] = None,
        commentaire: Optional[str] = None,
        question_client: Optional[str] = None,
        reponse_client: Optional[str] = None,
    ) -> dict:
        """Met à jour un cycle de révision (A trésorerie, B achats/fournisseurs, …) : statut, commentaire du réviseur,
        question/réponse client. cycle_id vient de dossier_revision. VALIDE_EC reste réservé à l'expert-comptable."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            if statut is not None and statut not in CYCLE_STATUSES_IA:
                raise ToolError("Statut interdit pour l'IA : VALIDE_EC est réservé à l'expert-comptable.")
            if not db.query(RevisionCycle).filter(RevisionCycle.id == cycle_id, RevisionCycle.company_id == company_id).first():
                raise ToolError(f"Cycle {cycle_id} introuvable dans ce dossier.")
            res = update_revision_cycle(db, company_id, cycle_id, status=statut, reviewer_comment=commentaire,
                                        client_question=question_client, client_answer=reponse_client)
            h = _audit(db, p, company_id, "MCP_REVISION_CYCLE", f"cycle-{cycle_id}", {"statut": statut, "commentaire": (commentaire or "")[:500]})
            return {**res, "audit_hash": h}

        return _run("mettre_a_jour_cycle_revision", SCOPE_REVISION, company_id, args, fn)

    @mcp.tool(title="Pointer des lignes", annotations=WRITE_IDEMPOTENT)
    def pointer_lignes(company_id: int, ligne_ids: list[int], pointe: bool = True) -> dict:
        """Pointe (ou dépointe avec pointe=false) des lignes d'écritures après contrôle (relevé bancaire, justificatif…).
        Les ligne_id viennent de grand_livre, rechercher_ecritures ou feuille_travail_compte."""
        args = {"company_id": company_id, "ligne_ids": ligne_ids, "pointe": pointe}

        def fn(db: Session, p: Principal):
            if not ligne_ids:
                raise ToolError("Indiquez au moins une ligne.")
            if len(ligne_ids) > MAX_LIMIT:
                raise ToolError(f"Maximum {MAX_LIMIT} lignes par appel.")
            lines = db.query(EntryLine).join(JournalEntry).filter(JournalEntry.company_id == company_id, EntryLine.id.in_(ligne_ids)).all()
            missing = sorted(set(ligne_ids) - {l.id for l in lines})
            if missing:
                raise ToolError(f"Lignes introuvables dans ce dossier : {missing}")
            closed = (
                db.query(FiscalYear.label)
                .filter(FiscalYear.id.in_({l.entry.fiscal_year_id for l in lines}), FiscalYear.is_closed.is_(True))
                .first()
            )
            if closed:
                raise ToolError(f"{closed[0]} est clôturé : modification du pointage interdite.")
            for l in lines:
                l.is_pointed = bool(pointe)
            db.commit()
            h = _audit(db, p, company_id, "MCP_POINTAGE", f"{len(lines)} lignes", {"ligne_ids": ligne_ids[:100], "pointe": pointe})
            return {"lignes_mises_a_jour": len(lines), "pointe": bool(pointe), "audit_hash": h}

        return _run("pointer_lignes", SCOPE_REVISION, company_id, args, fn)

    @mcp.tool(title="Ajouter une note au dossier", annotations=WRITE)
    def ajouter_note_dossier(company_id: int, note: str) -> dict:
        """Ajoute une note horodatée et signée aux notes internes du dossier (sans effacer les précédentes)."""

        def fn(db: Session, p: Principal):
            if not note or not note.strip():
                raise ToolError("La note est vide.")
            c = db.query(Company).filter(Company.id == company_id).first()
            stamp = f"[{datetime.now().strftime('%d/%m/%Y %H:%M')} — {p.actor_name}] {note.strip()}"
            c.internal_notes = f"{(c.internal_notes or '').rstrip()}\n{stamp}".strip()
            db.commit()
            h = _audit(db, p, company_id, "MCP_NOTE_DOSSIER", "notes-internes", {"note": note[:500]})
            return {"ajoutee": stamp, "audit_hash": h}

        return _run("ajouter_note_dossier", SCOPE_REVISION, company_id, {"company_id": company_id, "note": note}, fn)

    # ============================ SAISIE ============================

    @mcp.tool(title="Saisir une écriture (brouillard)", annotations=WRITE)
    def saisir_ecriture(
        company_id: int,
        fiscal_year_id: int,
        journal: str,
        date_ecriture: date,
        piece_ref: str,
        libelle: str,
        lignes: list[LigneEcriture],
        date_piece: Optional[date] = None,
        simulation: bool = False,
    ) -> dict:
        """Saisit une écriture en partie double, toujours au statut OUVERTE (brouillard) : la validation définitive
        reste humaine dans ZLCompta. Contrôles : équilibre débit = crédit, au moins 2 lignes, une ligne = débit OU crédit,
        exercice ouvert, période TVA non verrouillée, comptes 79x interdits (PCG 2025). simulation=true vérifie sans enregistrer."""
        args = {k: (v if k != "lignes" else [l.model_dump() for l in v]) for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            errors, warnings = [], []
            if fy.is_closed:
                errors.append("Exercice clôturé : saisie interdite.")
            if not (fy.start_date <= date_ecriture <= fy.end_date):
                errors.append(f"Date {date_ecriture} hors exercice ({fy.start_date} → {fy.end_date}).")
            if len(lignes) < 2:
                errors.append("Une écriture doit contenir au moins 2 lignes.")
            for i, l in enumerate(lignes, 1):
                if (l.debit > 0) == (l.credit > 0):
                    errors.append(f"Ligne {i} ({l.compte}) : renseignez soit un débit soit un crédit (strictement positif).")
                if not l.compte.strip() or not l.compte.strip()[0].isdigit():
                    errors.append(f"Ligne {i} : numéro de compte invalide « {l.compte} ».")
                if fy.start_date >= PCG_2025_START and l.compte.startswith("79"):
                    errors.append(f"Ligne {i} : comptes 79x supprimés par le PCG 2025 (ANC 2022-06).")
            td = round(sum(l.debit for l in lignes), 2)
            tc = round(sum(l.credit for l in lignes), 2)
            if abs(td - tc) > 0.009:
                errors.append(f"Écriture déséquilibrée : débit {td:.2f} € ≠ crédit {tc:.2f} € (écart {td - tc:+.2f} €).")
            lock = find_vat_lock(db, company_id, fy.id, date_ecriture)
            if lock and not is_vat_neutral([EntryLineCreate(account_num=l.compte, line_label=l.libelle, tva_rate=l.taux_tva) for l in lignes]):
                errors.append(f"Période de TVA {lock.period_code} verrouillée : saisie interdite pour une facture, un règlement ou un compte de TVA.")
            if not db.query(Journal).filter(Journal.company_id == company_id, Journal.code == journal).first():
                errors.append(f"Journal « {journal} » inconnu dans ce dossier (voir lister_journaux).")
            known = {a.number for a in db.query(Account.number).filter(Account.company_id == company_id).all()}
            unknown = sorted({l.compte for l in lignes if l.compte not in known})
            if unknown:
                errors.append(f"Comptes absents du plan du dossier : {', '.join(unknown)} (voir plan_comptable).")
            for l in lignes:
                if l.compte.startswith(("401", "411")) and not l.comp_aux_num:
                    warnings.append(f"Compte collectif {l.compte} sans compte auxiliaire tiers.")
            apercu = {"journal": journal, "date": str(date_ecriture), "piece_ref": piece_ref, "libelle": libelle, "total_debit": td, "total_credit": tc,
                      "lignes": [l.model_dump() for l in lignes]}
            if errors:
                raise ToolError("Écriture refusée :\n- " + "\n- ".join(errors))
            if simulation:
                return {"simulation": True, "valide": True, "avertissements": warnings, "apercu": apercu}
            entry = create_journal_entry(db, company_id, JournalEntryCreate(
                fiscal_year_id=fiscal_year_id, journal_code=journal, ecriture_date=date_ecriture, piece_ref=piece_ref,
                piece_date=date_piece or date_ecriture, label=libelle, validate_immediately=False, source="IA_MCP",
                lines=[EntryLineCreate(account_num=l.compte, line_label=l.libelle, debit=l.debit, credit=l.credit,
                                       comp_aux_num=l.comp_aux_num, comp_aux_lib=l.comp_aux_lib, tva_rate=l.taux_tva) for l in lignes],
            ), create_missing_accounts=False)
            h = _audit(db, p, company_id, "MCP_SAISIE_ECRITURE", entry.ecriture_num,
                       {"ecriture_id": entry.id, "journal": journal, "date": str(date_ecriture), "piece_ref": piece_ref, "total": td, "libelle": libelle[:200]})
            return {"ecriture": _entry_dict(entry), "avertissements": warnings, "audit_hash": h,
                    "message": "Écriture enregistrée en brouillard (OUVERTE) : à valider par un collaborateur dans ZLCompta."}

        return _run("saisir_ecriture", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Rattacher une pièce à une écriture", annotations=WRITE)
    def rattacher_piece(company_id: int, piece_id: int, ecriture_id: int) -> dict:
        """Rattache une pièce de la GED (lister_pieces) à l'écriture qu'elle justifie : elle n'est plus à traiter.
        Refusé si la pièce justifie déjà une autre écriture ou si l'exercice est clôturé."""
        args = {"company_id": company_id, "piece_id": piece_id, "ecriture_id": ecriture_id}

        def fn(db: Session, p: Principal):
            doc = db.query(GedDocument).filter(GedDocument.id == piece_id, GedDocument.company_id == company_id).first()
            if not doc:
                raise ToolError(f"Pièce {piece_id} introuvable dans ce dossier.")
            entry = db.query(JournalEntry).filter(JournalEntry.id == ecriture_id, JournalEntry.company_id == company_id).first()
            if not entry:
                raise ToolError(f"Écriture {ecriture_id} introuvable dans ce dossier.")
            if doc.linked_entry_id and doc.linked_entry_id != entry.id:
                raise ToolError(f"La pièce {piece_id} justifie déjà l'écriture {doc.linked_entry_id} : détachez-la d'abord dans ZLCompta.")
            if _fy(db, company_id, entry.fiscal_year_id).is_closed:
                raise ToolError("Exercice clôturé : rattachement interdit.")
            doc.linked_entry_id = entry.id
            doc.status = "RATTACHEE"
            h = _audit(db, p, company_id, "MCP_RATTACHEMENT_PIECE", entry.ecriture_num,
                       {"piece_id": doc.id, "fichier": doc.filename, "ecriture_id": entry.id})
            return {"piece_id": doc.id, "fichier": doc.filename, "ecriture_id": entry.id, "numero": entry.ecriture_num, "statut": doc.status, "audit_hash": h}

        return _run("rattacher_piece", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Lettrer des lignes", annotations=WRITE)
    def lettrer(company_id: int, ligne_ids: list[int], code_lettrage: Optional[str] = None) -> dict:
        """Lettre des lignes d'un même compte dont le total débit = total crédit (facture ↔ règlement, 471 ↔ affectation).
        Utilisez propositions_lettrage pour trouver les groupes."""
        args = {"company_id": company_id, "ligne_ids": ligne_ids, "code_lettrage": code_lettrage}

        def fn(db: Session, p: Principal):
            lines = db.query(EntryLine).join(JournalEntry).filter(JournalEntry.company_id == company_id, EntryLine.id.in_(ligne_ids or [])).all()
            already = [l.id for l in lines if l.ecriture_let]
            if already:
                raise ToolError(f"Lignes déjà lettrées : {already}. Délettrez-les d'abord si nécessaire.")
            res = apply_lettrage(db, company_id, ligne_ids, code_lettrage)
            h = _audit(db, p, company_id, "MCP_LETTRAGE", res["letter_code"], {"ligne_ids": ligne_ids[:100], "montant": res["amount"]})
            return {**res, "audit_hash": h}

        return _run("lettrer", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Délettrer", annotations=WRITE_DESTRUCTIVE)
    def delettrer(company_id: int, code_lettrage: Optional[str] = None, ligne_ids: Optional[list[int]] = None) -> dict:
        """Supprime un lettrage (par code, ou par lignes : tout le groupe de lettrage concerné est délettré)."""
        args = {"company_id": company_id, "code_lettrage": code_lettrage, "ligne_ids": ligne_ids}

        def fn(db: Session, p: Principal):
            res = unlettrage_lines(db, company_id, ligne_ids, code_lettrage)
            h = _audit(db, p, company_id, "MCP_DELETTRAGE", code_lettrage or "lignes", {"ligne_ids": (ligne_ids or [])[:100], "code": code_lettrage})
            return {**res, "audit_hash": h}

        return _run("delettrer", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Comptabiliser une opération bancaire", annotations=WRITE)
    def rapprocher_operation_bancaire(company_id: int, fiscal_year_id: int, transaction_id: int, compte_contrepartie: Optional[str] = None) -> dict:
        """Comptabilise une opération bancaire importée (journal BQ, brouillard) contre le compte de contrepartie
        (par défaut le compte suggéré, sinon 411000/401000) et la marque rapprochée."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "transaction_id": transaction_id, "compte_contrepartie": compte_contrepartie}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            res = book_bank_transaction(db, company_id, transaction_id, fiscal_year_id, compte_contrepartie)
            if res.get("already_reconciled"):
                return {**res, "message": "Opération déjà rapprochée : rien n'a été modifié."}
            h = _audit(db, p, company_id, "MCP_RAPPROCHEMENT_BANCAIRE", res.get("ecriture_num", str(transaction_id)),
                       {"transaction_id": transaction_id, "compte": compte_contrepartie, "ecriture_id": res.get("entry_id")})
            return {**res, "audit_hash": h}

        return _run("rapprocher_operation_bancaire", SCOPE_SAISIE, company_id, args, fn)


def register_prompts(mcp: MCPServer) -> None:
    @mcp.prompt(title="Réviser un compte")
    def reviser_compte(company_id: int, fiscal_year_id: int, compte: str) -> str:
        """Procédure de révision d'un compte avec ZLCompta."""
        return (
            f"Révise le compte {compte} du dossier {company_id} (exercice {fiscal_year_id}) dans ZLCompta.\n"
            "1. Lis la feuille de travail (feuille_travail_compte) et le grand livre du compte.\n"
            "2. Identifie les anomalies : sens de solde, lignes non lettrées anciennes, montants atypiques, pièces manquantes.\n"
            "3. Propose les lettrages possibles (propositions_lettrage) et demande-moi confirmation avant de lettrer.\n"
            "4. Rédige une note de révision synthétique avec annoter_compte (mode ajouter) et, si besoin, une question client.\n"
            "Ne saisis aucune écriture sans mon accord explicite et utilise d'abord simulation=true."
        )

    @mcp.prompt(title="Apurer le compte d'attente 471")
    def apurer_471(company_id: int, fiscal_year_id: int) -> str:
        """Analyse des suspens du compte 471 et propositions d'affectation."""
        return (
            f"Analyse le compte d'attente 471 du dossier {company_id} (exercice {fiscal_year_id}).\n"
            "Liste les lignes non lettrées (grand_livre avec non_lettrees_seulement=true), rapproche-les des pièces GED à traiter "
            "et des opérations bancaires, puis propose pour chacune une écriture d'affectation (simulation=true). "
            "Pour les suspens sans justificatif, prépare une question client avec annoter_compte."
        )
