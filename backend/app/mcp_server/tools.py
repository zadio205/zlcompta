"""Outils MCP exposés aux assistants IA.

Trois périmètres :
- zlcompta:lecture  → consultation (aucune modification) ;
- zlcompta:revision → notes / statuts de révision, questions client, pointage, suivi CRM ;
- zlcompta:saisie   → écritures en brouillard, lettrage, rapprochement bancaire, immobilisations, retraitements fiscaux.

Garde-fous :
- chaque appel est contrôlé (périmètre + dossiers autorisés) et journalisé (mcp_call_logs) ;
- chaque modification est inscrite dans la piste d'audit chaînée SHA-256 (PAF) au nom de l'IA ;
- l'IA ne valide jamais une écriture (statut OUVERTE / brouillard) et ne pose jamais le statut
  « VALIDE_EC » réservé à l'expert-comptable ;
- partie double contrôlée avant toute saisie (+ mode simulation).
"""
from __future__ import annotations

import json
import re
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
    CrmActivity,
    CrmOpportunity,
    CrmPipelineStage,
    CrmProspect,
    CrmTask,
    EntryLine,
    FiscalYear,
    FixedAsset,
    GedDocument,
    Journal,
    JournalEntry,
    McpCallLog,
    RevisionCycle,
    ThirdParty,
)
from ..schemas import ApiModel, EntryLineCreate, JournalEntryCreate
from ..services.annexe_review import review_annex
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
from ..services.asset_file import import_assets_file, preview_assets_file
from ..services.assets import create_fixed_asset, depreciation_lines, get_assets_full_overview
from ..services.bank_file import read_bank_file
from ..services.banking import book_bank_transaction, get_bank_reconciliation_state, ingest_bank_transactions, preview_statement_file, statement_target
from ..services.cash_forecast import cash_forecast
from ..services.continuous import run_auto_depreciation
from ..services.crm_mzc import move_opportunity_stage
from ..services.crm_review import review_crm
from ..services.dividend_capacity import dividend_capacity
from ..services.fec import generate_fec
from ..services.file_import import FileOptions, refuse_problems
from ..services.invoice_search import search_invoices
from ..services.liasse_review import liasse_cell, liasse_form, review_liasse
from ..services.loans_analytics import (
    book_leasing_rent,
    book_loan_icne,
    book_loan_installment,
    get_leasings_overview,
    get_loans_overview,
    loan_maturities,
)
from ..services.paf import append_audit_block, verify_audit_chain
from ..services.payroll_import import PayrollFileOptions, import_payroll_file, preview_payroll_file
from ..services.result_change import result_change
from ..services.tax_calendar import tax_deadlines
from ..services.tax_forms import get_or_create_adjustment
from ..services.tva import SIMPLIFIED_VAT_END, find_vat_lock, is_vat_neutral, vat_regime, vat_regime_from
from ..services.vat_due import vat_due
from ..services.revision import (
    get_account_workpaper,
    get_revision_dossier,
    update_account_revision_state,
    update_revision_cycle,
)
from .security import SCOPE_LECTURE, SCOPE_REVISION, SCOPE_SAISIE, Principal, current_principal, is_token_active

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
        # En stdio, l'assistant garde la clé lue à son démarrage : une révocation doit l'arrêter tout de suite
        if p.client_id == "stdio" and not is_token_active(db, p.token_id):
            raise ToolError("Accès refusé : cette clé ZLCompta a été révoquée ou a expiré.")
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


def _in_months(month: str, fy: FiscalYear) -> bool:
    year, num = (int(x) for x in month.split("-")[:2])
    return (fy.start_date.year, fy.start_date.month) <= (year, num) <= (fy.end_date.year, fy.end_date.month)


def _book_installments(db: Session, p: Principal, fy: FiscalYear, schedule: list, numbers: list, dry_run: bool, event: str, reference: str, book: Callable) -> dict:
    """Passe des échéances une par une : celles qui sont refusées sont rendues avec leur motif, les autres sont enregistrées."""
    if fy.is_closed:
        raise ToolError(f"{fy.label} est clôturé : écritures interdites.")
    rows = {int(r["installment"]): r for r in schedule}
    wanted = sorted(set(numbers))
    if not wanted:
        raise ToolError("Indiquez au moins un numéro d'échéance.")
    done, refused = [], []
    for n in wanted:
        row = rows.get(n)
        if row is None:
            refused.append({"echeance": n, "motif": "échéance inconnue"})
        elif not _in_months(row["month"], fy):
            refused.append({"echeance": n, "motif": f"échéance de {row['month']}, hors de {fy.label}"})
        elif row["booked"]:
            refused.append({"echeance": n, "motif": f"déjà comptabilisée (écriture {row['booked_ecriture_num']})"})
        elif dry_run:
            done.append(row)
        else:
            try:
                done.append(book(n))
            except (ValueError, HTTPException) as e:
                db.rollback()
                refused.append({"echeance": n, "motif": str(getattr(e, "detail", e))})
    if dry_run:
        return {"simulation": True, "echeances": done, "refusees": refused}
    out = {"comptabilisees": done, "refusees": refused}
    if done:
        out["audit_hash"] = _audit(db, p, fy.company_id, event, reference, {"ecritures": [d["ecriture_num"] for d in done]})
    return out


def _crm_target(db: Session, company_id: int, prospect_id: Optional[int], client_id: Optional[int]) -> None:
    if (prospect_id is None) == (client_id is None):
        raise ToolError("Indiquez soit prospect_id, soit client_id.")
    if prospect_id is not None:
        found = db.query(CrmProspect.id).filter(CrmProspect.id == prospect_id, CrmProspect.company_id == company_id, CrmProspect.anonymise_le.is_(None)).first()
    else:
        found = db.query(ThirdParty.id).filter(ThirdParty.id == client_id, ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT").first()
    if not found:
        raise ToolError("Prospect ou client introuvable dans ce dossier (voir revue_crm).")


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


class ReglagesImport(ApiModel):
    colonnes: Optional[dict[str, int]] = Field(None, description="Rôle -> rang de la colonne, à partir de 0. Remplace toute la reconnaissance : redonner aussi les colonnes déjà justes. Rôles : voir `roles` et `colonnes` de analyser_fichier_import.")
    ligne_titres: Optional[int] = Field(None, description="Rang de la ligne de titres, à partir de 0 ; -1 si le fichier n'en a pas.")
    positions: Optional[list[int]] = Field(None, description="Texte à largeur fixe : position du premier caractère de chaque colonne, à partir de 1.")
    centimes: bool = Field(False, description="Montants écrits en centimes, sans virgule.")
    valeurs_par_defaut: dict[str, str] = Field(default_factory=dict, description="Rôle -> valeur des colonnes absentes ou des cellules vides. Date au format AAAA-MM-JJ, ex. {\"date\": \"2025-03-31\"}.")
    journal: str = Field("", description="PAIE : code du journal.")
    comptes: dict[str, str] = Field(default_factory=dict, description="PAIE : compte du fichier -> compte du dossier.")
    creer_comptes: bool = Field(False, description="PAIE : crée les comptes absents du plan comptable.")
    une_ligne_par_compte: bool = Field(False, description="PAIE : regroupe les lignes d'un même compte, sans le détail par salarié.")


TypeImport = Literal["PAIE", "IMMOBILISATIONS", "BANQUE"]
MAX_FILE_TEXT = 2_000_000
SHOWN_SHEETS = 100


def _check_bank_account(number: str) -> None:
    if not re.fullmatch(r"512[0-9A-Za-z]{0,9}", number):
        raise ToolError("Le compte de banque commence par 512.")


def _file_options(type_fichier: str, r: ReglagesImport) -> FileOptions | PayrollFileOptions:
    common = {"header_row": r.ligne_titres, "columns": r.colonnes, "cuts": r.positions, "cents": r.centimes}
    if type_fichier != "PAIE":
        return FileOptions(**common, defaults=r.valeurs_par_defaut)
    unknown = set(r.valeurs_par_defaut) - {"date", "label", "piece"}
    if unknown:
        raise ToolError(f"Valeur par défaut impossible en paie : {', '.join(sorted(unknown))}. Choix : date, label, piece.")
    try:
        day = date.fromisoformat(r.valeurs_par_defaut["date"]) if r.valeurs_par_defaut.get("date") else None
    except ValueError as e:
        raise ToolError("Date par défaut illisible : AAAA-MM-JJ attendu.") from e
    return PayrollFileOptions(
        **common, entry_date=day, label=r.valeurs_par_defaut.get("label", ""), piece_ref=r.valeurs_par_defaut.get("piece", ""), journal_code=r.journal,
        accounts=r.comptes, create_accounts=r.creer_comptes, one_line_per_account=r.une_ligne_par_compte,
    )


def _file_bytes(contenu: str) -> bytes:
    if len(contenu) > MAX_FILE_TEXT:
        raise ToolError("Fichier trop long pour le connecteur : importez-le depuis l'écran de ZLCompta.")
    return contenu.encode("utf-8")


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
                        {"fiscal_year_id": f.id, "libelle": f.label, "millesime": f.millesime, "debut": str(f.start_date), "fin": str(f.end_date), "cloture": bool(f.is_closed), "regime_tva": vat_regime(c, f)}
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
                "regime_tva_exercices_ouverts_des_2027": vat_regime_from(c, SIMPLIFIED_VAT_END),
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

    @mcp.tool(title="Retrouver une facture", annotations=READ)
    def rechercher_factures(
        company_id: int,
        montant: Optional[float] = None,
        tiers: str = "",
        numero: str = "",
        sens: Optional[Literal["FOURNISSEUR", "CLIENT"]] = None,
        date_debut: Optional[date] = None,
        date_fin: Optional[date] = None,
        limite: int = 20,
    ) -> dict:
        """Factures et avoirs, tous exercices confondus, par montant (TTC, HT ou TVA, au centime), nom ou code du tiers, numéro, période.
        Rend le lettrage, les pièces jointes, les pièces déposées mais pas encore saisies, et des factures proches si rien ne correspond."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            if montant is None and not tiers.strip() and not numero.strip():
                raise ToolError("Indiquez au moins un montant, un tiers ou un numéro de facture.")
            return search_invoices(db, company_id, amount=montant, party=tiers, number=numero, side=sens, start=date_debut, end=date_fin, limit=_lim(limite, 20))

        return _run("rechercher_factures", SCOPE_LECTURE, company_id, args, fn)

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

    @mcp.tool(title="Immobilisations", annotations=READ)
    def immobilisations(company_id: int, fiscal_year_id: int) -> dict:
        """Fichier des immobilisations de l'exercice : biens, dotation, cumul et valeur nette, sorties, rapprochement avec les comptes
        20/21/28/681/145, et dotations qui restent à comptabiliser."""

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            data = get_assets_full_overview(db, company_id, fiscal_year_id)
            active = db.query(FixedAsset).filter(FixedAsset.company_id == company_id, FixedAsset.is_active.is_(True)).order_by(FixedAsset.id.asc()).all()
            lines, total = depreciation_lines(db, fy, active)
            return {
                "exercice": fy.label, "cloture": bool(fy.is_closed), "synthese": data["summary"],
                "biens": [{k: v for k, v in b.items() if k != "plan"} for b in data["inventory"]],
                "sorties": data["disposals"], "rapprochement": data["reconciliation"],
                "dotations_a_passer": {"total": total, "lignes": lines},
            }

        return _run("immobilisations", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id}, fn)

    @mcp.tool(title="Emprunts", annotations=READ)
    def emprunts(company_id: int, fiscal_year_id: int, tableau_complet: bool = False) -> dict:
        """Emprunts du dossier : échéances de l'exercice (toutes avec tableau_complet=true) et écriture de chacune, capital restant dû et sa
        répartition par échéance, intérêts courus à la clôture, écart avec le compte 164."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "tableau_complet": tableau_complet}

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            data = get_loans_overview(db, company_id, fiscal_year_id)
            accrued = dict(
                db.query(JournalEntry.piece_ref, JournalEntry.ecriture_num)
                .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, JournalEntry.piece_ref.like("ICNE-EMP-%"))
                .all()
            )
            out = []
            for loan in data["loans"]:
                rows = loan.pop("schedule")
                loan["repartition_capital_restant"] = loan_maturities(rows, fy.end_date) if loan["crd_fin_exercice"] else None
                loan["icne_ecriture"] = accrued.get(f"ICNE-EMP-{loan['id']}")
                loan["echeances"] = [r for r in rows if tableau_complet or _in_months(r["month"], fy)]
                out.append(loan)
            return {"exercice": fy.label, "cloture": bool(fy.is_closed), "emprunts": out, "rapprochement_164": data["reconciliation_164"]}

        return _run("emprunts", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Crédits-bails", annotations=READ)
    def credits_bails(company_id: int, fiscal_year_id: int, tableau_complet: bool = False) -> dict:
        """Contrats de crédit-bail : loyers de l'exercice et écriture de chacun, engagements restants (moins d'un an, un à cinq ans, plus de
        cinq ans), option d'achat, amortissement théorique, écart avec le compte 612."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "tableau_complet": tableau_complet}

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            data = get_leasings_overview(db, company_id, fiscal_year_id)
            for c in data["contracts"]:
                c["echeances"] = [r for r in c.pop("schedule") if tableau_complet or _in_months(r["month"], fy)]
            return {"exercice": fy.label, "cloture": bool(fy.is_closed), "contrats": data["contracts"], "synthese": data["summary"],
                    "rapprochement_612": data["reconciliation_612"]}

        return _run("credits_bails", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Contrôler le FEC", annotations=READ)
    def controler_fec(company_id: int, fiscal_year_id: int) -> dict:
        """Génère le FEC (18 colonnes, article A. 47 A-1 du LPF) et rend le rapport de contrôle : erreurs, ruptures de numérotation, anomalies
        regroupées par nature, premières lignes. Le fichier lui-même se télécharge dans ZLCompta."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            _filename, content, report = generate_fec(db, company_id, fiscal_year_id)
            report.pop("warnings")
            return {**report, "errors": report["errors"][:50], "errors_count": len(report["errors"]), "preview": content.splitlines()[:4]}

        return _run("controler_fec", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id}, fn)

    @mcp.tool(title="TVA à payer", annotations=READ)
    def tva_a_payer(company_id: int, fiscal_year_id: int, periode: Optional[str] = None, exigibilite: Optional[Literal["DEBITS", "ENCAISSEMENTS"]] = None) -> dict:
        """TVA à payer ou crédit à reporter d'une période, comme sur la déclaration (CA3 ou CA12), et ce qui peut encore changer le montant.
        periode : AAAA-MM, T1 à T4 ou ANNUEL selon le régime de l'exercice (AAAA-T1 pour un trimestre touché deux fois) ; sans elle, la dernière période terminée. Ne déclare rien."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "periode": periode, "exigibilite": exigibilite}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return vat_due(db, company_id, fiscal_year_id, periode, exigibilite)

        return _run("tva_a_payer", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Échéances fiscales", annotations=READ)
    def echeances_fiscales(company_id: int, a_partir_du: Optional[date] = None, jours: int = 90) -> dict:
        """Prochaines échéances fiscales du dossier (IS, TVA, liasse, CFE, CVAE, dividendes) avec leur date légale et leur montant quand les
        comptes le donnent ; montant nul (null) = à préciser, avec la base à consulter. a_partir_du : aujourd'hui par défaut. Ne déclare rien."""

        def fn(db: Session, p: Principal):
            return tax_deadlines(db, company_id, a_partir_du, jours)

        return _run("echeances_fiscales", SCOPE_LECTURE, company_id, {"company_id": company_id, "a_partir_du": a_partir_du, "jours": jours}, fn)

    @mcp.tool(title="Prévision de trésorerie", annotations=READ)
    def prevision_tresorerie(company_id: int, date_depart: Optional[date] = None, jours: int = 30) -> dict:
        """Solde de trésorerie, puis mouvements datés déjà connus jour par jour : factures ouvertes, emprunts, crédit-bail, impôts, banque saisie.
        Donne le point bas et ce qui n'est pas compté (clients en retard, dettes sans date). date_depart : aujourd'hui par défaut."""

        def fn(db: Session, p: Principal):
            return cash_forecast(db, company_id, date_depart, jours)

        return _run("prevision_tresorerie", SCOPE_LECTURE, company_id, {"company_id": company_id, "date_depart": date_depart, "jours": jours}, fn)

    @mcp.tool(title="Évolution du résultat", annotations=READ)
    def evolution_resultat(company_id: int, fiscal_year_id: int, jusqu_au: Optional[date] = None) -> dict:
        """Écart de résultat avec l'exercice précédent, sur les mêmes mois : effet de chaque famille et de chaque compte (négatif = fait baisser le
        résultat), et ce qui fausse la comparaison. jusqu_au : fin de l'exercice, ou dernière écriture s'il est en cours."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return result_change(db, company_id, fiscal_year_id, jusqu_au)

        return _run("evolution_resultat", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "jusqu_au": jusqu_au}, fn)

    @mcp.tool(title="Dividendes possibles", annotations=READ)
    def dividendes_possibles(company_id: int, fiscal_year_id: int, montant: Optional[float] = None) -> dict:
        """Maximum distribuable d'un exercice (résultat après impôt, pertes, réserve légale, report à nouveau, capitaux propres) et trésorerie.
        Avec montant : possible ou non, prélèvements et net par associé. Ne décide ni ne comptabilise rien."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return dividend_capacity(db, company_id, fiscal_year_id, montant)

        return _run("dividendes_possibles", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "montant": montant}, fn)

    @mcp.tool(title="Liasse fiscale", annotations=READ)
    def liasse_fiscale(company_id: int, fiscal_year_id: int, formulaire: Optional[str] = None) -> dict:
        """Liasse calculée depuis la balance : formulaires, contrôles DGFiP, résultat fiscal, impôt, retraitements, cases modifiées à la main et
        points à régler avant dépôt. Avec formulaire (ex. '2058-A-SD'), les cases renseignées de ce formulaire."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "formulaire": formulaire}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return liasse_form(db, company_id, fiscal_year_id, formulaire) if formulaire else review_liasse(db, company_id, fiscal_year_id)

        return _run("liasse_fiscale", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Annexe des comptes annuels", annotations=READ)
    def annexe_comptable(company_id: int, fiscal_year_id: int) -> dict:
        """Annexe que ZLCompta imprime dans la plaquette : notes, tableaux chiffrés, concordance avec le bilan et le compte de résultat, points à
        régler, et phrases types que le cabinet doit confirmer. Dit aussi si la taille de l'entreprise la dispense d'annexe."""

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return review_annex(db, company_id, fiscal_year_id)

        return _run("annexe_comptable", SCOPE_LECTURE, company_id, {"company_id": company_id, "fiscal_year_id": fiscal_year_id}, fn)

    @mcp.tool(title="Origine d'une case de la liasse", annotations=READ)
    def detail_case_liasse(company_id: int, fiscal_year_id: int, formulaire: str, case: str) -> dict:
        """Comptes, sens et formule qui composent une case de la liasse, avec sa valeur calculée et sa valeur retenue."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "formulaire": formulaire, "case": case}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            return liasse_cell(db, company_id, fiscal_year_id, formulaire, case)

        return _run("detail_case_liasse", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Revue du CRM", annotations=READ)
    def revue_crm(company_id: int, jours_sans_echange: int = 30) -> dict:
        """Suivi commercial du cabinet tenu dans ce dossier : pipeline par étape, opportunités à relancer, prospects sans opportunité,
        propositions en attente ou expirées, tâches en retard, réclamations, clients à risque. Sans coordonnées ni notes personnelles."""
        args = {"company_id": company_id, "jours_sans_echange": jours_sans_echange}

        def fn(db: Session, p: Principal):
            return review_crm(db, company_id, max(1, min(int(jours_sans_echange), 365)))

        return _run("revue_crm", SCOPE_LECTURE, company_id, args, fn)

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

    @mcp.tool(title="Créer une tâche CRM", annotations=WRITE)
    def creer_tache_crm(
        company_id: int,
        titre: str,
        echeance: date,
        prospect_id: Optional[int] = None,
        client_id: Optional[int] = None,
        description: str = "",
        priorite: Literal["basse", "normale", "haute"] = "normale",
    ) -> dict:
        """Ajoute une tâche de suivi sur un prospect ou un client du CRM. Rien n'est envoyé. Refusé si la même tâche est déjà ouverte."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            _crm_target(db, company_id, prospect_id, client_id)
            if not titre.strip():
                raise ToolError("Le titre de la tâche est vide.")
            same = db.query(CrmTask).filter(
                CrmTask.company_id == company_id, CrmTask.prospect_id == prospect_id, CrmTask.third_party_id == client_id,
                CrmTask.titre == titre.strip()[:200], CrmTask.fait.is_(False),
            ).first()
            if same:
                raise ToolError(f"Cette tâche est déjà ouverte (tâche {same.id}, échéance {same.echeance}).")
            task = CrmTask(company_id=company_id, prospect_id=prospect_id, third_party_id=client_id, titre=titre.strip()[:200],
                           description=description.strip(), echeance=echeance, priorite=priorite)
            db.add(task)
            db.flush()
            h = _audit(db, p, company_id, "MCP_CRM_TACHE", f"tache-{task.id}", {"prospect_id": prospect_id, "client_id": client_id, "echeance": str(echeance)})
            return {"tache_id": task.id, "titre": task.titre, "echeance": str(echeance), "audit_hash": h}

        return _run("creer_tache_crm", SCOPE_REVISION, company_id, args, fn)

    @mcp.tool(title="Noter un échange CRM", annotations=WRITE)
    def noter_echange_crm(
        company_id: int,
        type_echange: Literal["appel", "email", "rendez_vous", "compte_rendu", "note"],
        objet: str,
        date_echange: date,
        contenu: str = "",
        sens: Literal["sortant", "entrant"] = "sortant",
        prospect_id: Optional[int] = None,
        client_id: Optional[int] = None,
    ) -> dict:
        """Consigne un échange qui a eu lieu avec un prospect ou un client (visible du cabinet seulement). N'envoie aucun message."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            _crm_target(db, company_id, prospect_id, client_id)
            if not objet.strip():
                raise ToolError("L'objet de l'échange est vide.")
            if date_echange > date.today():
                raise ToolError("Un échange se note une fois passé : créez plutôt une tâche.")
            act = CrmActivity(company_id=company_id, prospect_id=prospect_id, third_party_id=client_id, type_activite=type_echange,
                              sens=sens if type_echange in ("appel", "email") else "", objet=objet.strip()[:200], contenu=contenu.strip(),
                              debut=datetime.combine(date_echange, datetime.min.time()), visibilite="interne", created_by_name=p.actor_name[:150])
            db.add(act)
            db.flush()
            h = _audit(db, p, company_id, "MCP_CRM_ECHANGE", f"echange-{act.id}", {"prospect_id": prospect_id, "client_id": client_id, "type": type_echange})
            return {"echange_id": act.id, "objet": act.objet, "date": str(date_echange), "audit_hash": h}

        return _run("noter_echange_crm", SCOPE_REVISION, company_id, args, fn)

    @mcp.tool(title="Déplacer une opportunité", annotations=WRITE_IDEMPOTENT)
    def deplacer_opportunite_crm(company_id: int, opportunite_id: int, etape_id: int) -> dict:
        """Change l'étape d'une opportunité en cours (etape_id vient de revue_crm). Déclarer une affaire gagnée ou perdue reste humain."""
        args = {"company_id": company_id, "opportunite_id": opportunite_id, "etape_id": etape_id}

        def fn(db: Session, p: Principal):
            opp = db.query(CrmOpportunity).filter(CrmOpportunity.id == opportunite_id, CrmOpportunity.company_id == company_id).first()
            if not opp:
                raise ToolError(f"Opportunité {opportunite_id} introuvable dans ce dossier.")
            stages = {s.id: s for s in db.query(CrmPipelineStage).filter(CrmPipelineStage.company_id == company_id).all()}
            if etape_id not in stages:
                raise ToolError(f"Étape {etape_id} introuvable (voir revue_crm).")
            before = stages.get(opp.stage_id)
            if stages[etape_id].nature != "en_cours" or (before and before.nature != "en_cours"):
                raise ToolError("Une affaire gagnée ou perdue se déclare dans ZLCompta : l'IA ne déplace que les opportunités en cours.")
            if opp.stage_id == etape_id:
                return {"opportunite_id": opp.id, "etape": stages[etape_id].nom, "message": "Opportunité déjà à cette étape : rien n'a été modifié."}
            res = move_opportunity_stage(db, company_id, opportunite_id, etape_id, actor=p.actor_name[:150])
            h = _audit(db, p, company_id, "MCP_CRM_ETAPE", f"opportunite-{opportunite_id}", {"avant": before.nom if before else None, "apres": res["stage_nom"]})
            return {"opportunite_id": opportunite_id, "etape_avant": before.nom if before else None, "etape": res["stage_nom"],
                    "probabilite": res["probabilite"], "audit_hash": h}

        return _run("deplacer_opportunite_crm", SCOPE_REVISION, company_id, args, fn)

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

    @mcp.tool(title="Créer une fiche d'immobilisation", annotations=WRITE)
    def creer_immobilisation(
        company_id: int,
        nom: str,
        compte: str,
        date_mise_en_service: date,
        valeur_ht: float,
        duree_annees: int,
        methode: Literal["LINEAIRE", "DEGRESSIF", "DEROGATOIRE", "NON_AMORTISSABLE"] = "LINEAIRE",
        valeur_residuelle: float = 0.0,
        numero_serie: str = "",
    ) -> dict:
        """Ajoute au fichier des immobilisations un bien déjà comptabilisé en classe 2. Ne passe aucune écriture.
        Refusé si un bien de même compte, même date et même valeur existe déjà."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            if not nom.strip():
                raise ToolError("Le nom du bien est vide.")
            twin = db.query(FixedAsset).filter(
                FixedAsset.company_id == company_id, FixedAsset.asset_account == compte.strip(),
                FixedAsset.acquisition_date == date_mise_en_service, FixedAsset.acquisition_value == valeur_ht,
            ).first()
            if twin:
                raise ToolError(f"Bien déjà au fichier : « {twin.name} » (fiche {twin.id}).")
            if not db.query(Account).filter(Account.company_id == company_id, Account.number == compte.strip()).first():
                raise ToolError(f"Compte {compte} absent du plan du dossier (voir plan_comptable).")
            asset = create_fixed_asset(db, company_id, {
                "name": nom.strip()[:200], "serial_number": numero_serie[:80], "asset_account": compte, "expense_account": "",
                "acquisition_date": date_mise_en_service, "acquisition_value": valeur_ht, "residual_value": valeur_residuelle,
                "useful_life_years": duree_annees, "method": methode,
            })
            h = _audit(db, p, company_id, "MCP_IMMOBILISATION", f"immo-{asset.id}",
                       {"nom": asset.name, "compte": asset.asset_account, "valeur": valeur_ht, "duree": duree_annees, "methode": asset.method})
            return {"immobilisation_id": asset.id, "nom": asset.name, "compte": asset.asset_account, "compte_amortissement": asset.depreciation_account,
                    "compte_dotation": asset.expense_account, "methode": asset.method, "audit_hash": h}

        return _run("creer_immobilisation", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Analyser un fichier à importer", annotations=READ)
    def analyser_fichier_import(
        company_id: int, type_fichier: TypeImport, contenu: str, fiscal_year_id: Optional[int] = None, compte_banque: str = "512000",
        reglages: Optional[ReglagesImport] = None,
    ) -> dict:
        """Lit un fichier TXT ou CSV de paie, d'immobilisations ou de banque et montre ce que l'import donnerait, sans rien enregistrer :
        colonnes reconnues, `valeurs_ajoutees` pour les colonnes absentes, `colonnes_retirees` pour celles en trop, avertissements, problèmes, doublons, premières lignes.
        `contenu` est le texte intégral du fichier, recopié tel quel. fiscal_year_id est obligatoire pour la PAIE."""
        settings = reglages or ReglagesImport()
        args = {"company_id": company_id, "type_fichier": type_fichier, "caracteres": len(contenu), "fiscal_year_id": fiscal_year_id}

        def fn(db: Session, p: Principal):
            raw, options = _file_bytes(contenu), _file_options(type_fichier, settings)
            if type_fichier == "PAIE":
                if fiscal_year_id is None:
                    raise ToolError("Indiquez fiscal_year_id pour un fichier de paie.")
                preview = preview_payroll_file(db, company_id, _fy(db, company_id, fiscal_year_id).id, raw, options)
                details = {
                    "journal": preview["journal_code"], "ecritures": preview["entries"], "totaux_a_comparer_au_livre_de_paie": preview["totals"],
                    "comptes": preview["accounts"], "roles": ["account", "debit", "credit", "amount", "sense", "date", "label", "account_label", "piece", "entry_num", "journal", "aux"],
                }
            else:
                if type_fichier == "BANQUE":
                    _check_bank_account(compte_banque)
                    preview = preview_statement_file(db, company_id, raw, options, compte_banque)
                else:
                    preview = preview_assets_file(db, company_id, raw, options)
                details = {
                    "nombre": preview["count"], "deja_importes": preview["duplicates"], "total": preview["total"], "lignes": preview["rows"],
                    "roles": {f["role"]: f["name"] for f in preview["fields"]},
                }
            return {
                "pret_a_importer": not preview["problems"], "colonnes": preview["columns"], "colonnes_reconnues": preview["recognised"],
                "colonnes_deduites_du_contenu": preview["guessed"], "ligne_titres": preview["header_row"], "apercu_brut": preview["raw_lines"] or preview["sample"],
                "positions": preview["cuts"], "valeurs_ajoutees": preview["defaults"],
                "colonnes_retirees": preview["removed"], "avertissements": preview["warnings"],
                "problemes": preview["problems"], "nombre_problemes": preview["problems_count"], **details,
            }

        return _run("analyser_fichier_import", SCOPE_LECTURE, company_id, args, fn)

    @mcp.tool(title="Importer un fichier TXT ou CSV", annotations=WRITE_IDEMPOTENT)
    def importer_fichier(
        company_id: int, type_fichier: TypeImport, contenu: str, fiscal_year_id: Optional[int] = None, compte_banque: str = "512000",
        reglages: Optional[ReglagesImport] = None,
    ) -> dict:
        """Enregistre un fichier déjà vu avec analyser_fichier_import, avec les mêmes réglages : écritures de paie en brouillard, fiches
        d'immobilisation, ou opérations bancaires à rapprocher. Tout ou rien : refusé s'il reste un problème. Ce qui est déjà importé n'est pas doublé."""
        settings = reglages or ReglagesImport()
        args = {"company_id": company_id, "type_fichier": type_fichier, "caracteres": len(contenu), "fiscal_year_id": fiscal_year_id}

        def fn(db: Session, p: Principal):
            raw, options = _file_bytes(contenu), _file_options(type_fichier, settings)
            if type_fichier == "PAIE":
                if fiscal_year_id is None:
                    raise ToolError("Indiquez fiscal_year_id pour un fichier de paie.")
                res = import_payroll_file(db, company_id, _fy(db, company_id, fiscal_year_id).id, raw, options)
                out = {"ecritures": res["entries"], "comptes_crees": res["accounts_created"], "journal": res["journal_code"], "avertissements": res["warnings"]}
                trace = {"ecritures": [e["ecriture_num"] for e in res["entries"]], "comptes_crees": res["accounts_created"]}
            elif type_fichier == "IMMOBILISATIONS":
                res = import_assets_file(db, company_id, raw, options)
                out = {"creees": res["imported_count"], "deja_au_fichier": res["skipped_count"], "fiches": res["assets"][:SHOWN_SHEETS], "avertissements": res["warnings"]}
                trace = {"fiches": [a["id"] for a in res["assets"]]}
            else:
                _check_bank_account(compte_banque)
                preview, movements = read_bank_file(raw, options)
                refuse_problems(preview)
                target, iban = statement_target(db, company_id, None)
                res = ingest_bank_transactions(db, company_id, target.id if target else None, iban, movements, compte_banque)
                out = {"ajoutees": res["inserted"], "deja_importees": res["skipped_duplicates"], "avertissements": preview["warnings"]}
                trace = {"operations": res["inserted"], "compte": compte_banque}
            trace["valeurs_par_defaut"] = settings.valeurs_par_defaut
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_IMPORT_FICHIER", type_fichier, trace)}

        return _run("importer_fichier", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Comptabiliser les dotations aux amortissements", annotations=WRITE_IDEMPOTENT)
    def comptabiliser_dotations(company_id: int, fiscal_year_id: int, simulation: bool = False, avec_derogatoire: bool = True) -> dict:
        """Passe en brouillard les dotations de l'exercice qui manquent encore (journal OD, dernier jour). Un second appel ne passe rien de plus.
        Refusé si une reprise rendrait le compte 145 débiteur : avec_derogatoire=false passe alors les seules dotations économiques.
        simulation=true montre les lignes sans enregistrer."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "simulation": simulation, "avec_derogatoire": avec_derogatoire}

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            if fy.is_closed:
                raise ToolError(f"{fy.label} est clôturé : comptabilisation des dotations interdite.")
            active = db.query(FixedAsset).filter(FixedAsset.company_id == company_id, FixedAsset.is_active.is_(True)).order_by(FixedAsset.id.asc()).all()
            lines, total = depreciation_lines(db, fy, active, avec_derogatoire)
            reversal = round(sum(l["debit"] for l in lines if l["account_num"].startswith("145")), 2)
            available = round(-sum(r["solde_net"] for r in compute_trial_balance(db, company_id, fiscal_year_id) if r["account_num"].startswith("145")), 2)
            blocked = (
                f"Reprise dérogatoire de {reversal:.2f} € impossible : le compte 145 n'a que {available:.2f} € au crédit. Vérifiez son à-nouveau, "
                "ou passez les seules dotations économiques avec avec_derogatoire=false."
            ) if reversal > available + 0.01 else None
            if simulation:
                return {"simulation": True, "total": total, "lignes": lines, "blocage": blocked}
            if blocked:
                raise ToolError(blocked)
            res = run_auto_depreciation(db, company_id, fiscal_year_id, avec_derogatoire)
            if not res["created"]:
                return res
            h = _audit(db, p, company_id, "MCP_DOTATIONS", res["ecriture_num"], {"ecriture_id": res["entry_id"], "total": res["total_depreciation"]})
            return {**res, "audit_hash": h}

        return _run("comptabiliser_dotations", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Comptabiliser des échéances d'emprunt", annotations=WRITE)
    def comptabiliser_echeances_emprunt(company_id: int, fiscal_year_id: int, emprunt_id: int, numeros: list[int], simulation: bool = False) -> dict:
        """Passe en brouillard des échéances d'emprunt (capital, intérêts, assurance, banque). Une échéance déjà passée ici est refusée ; vérifiez
        d'abord que le prélèvement n'est pas déjà comptabilisé depuis la banque. simulation=true montre les montants sans enregistrer."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "emprunt_id": emprunt_id, "numeros": numeros, "simulation": simulation}

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            loan = next((x for x in get_loans_overview(db, company_id, fiscal_year_id)["loans"] if x["id"] == emprunt_id), None)
            if not loan:
                raise ToolError(f"Emprunt {emprunt_id} introuvable dans ce dossier.")
            return _book_installments(db, p, fy, loan["schedule"], numeros, simulation, "MCP_ECHEANCE_EMPRUNT", f"emprunt-{emprunt_id}",
                                      lambda n: book_loan_installment(db, company_id, emprunt_id, fiscal_year_id, n))

        return _run("comptabiliser_echeances_emprunt", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Comptabiliser les intérêts courus", annotations=WRITE)
    def comptabiliser_icne(company_id: int, fiscal_year_id: int, emprunt_id: int) -> dict:
        """Passe en brouillard les intérêts courus non échus d'un emprunt au dernier jour de l'exercice (montant : outil emprunts).
        Refusé s'ils sont déjà passés. L'extourne de l'exercice suivant se saisit avec saisir_ecriture."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "emprunt_id": emprunt_id}

        def fn(db: Session, p: Principal):
            _fy(db, company_id, fiscal_year_id)
            try:
                res = book_loan_icne(db, company_id, emprunt_id, fiscal_year_id)
            except ValueError as e:
                raise ToolError(str(e)) from e
            h = _audit(db, p, company_id, "MCP_ICNE", res["ecriture_num"], {"emprunt_id": emprunt_id, "montant": res["icne"]})
            return {**res, "audit_hash": h}

        return _run("comptabiliser_icne", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Comptabiliser des loyers de crédit-bail", annotations=WRITE)
    def comptabiliser_loyers_credit_bail(company_id: int, fiscal_year_id: int, contrat_id: int, numeros: list[int], simulation: bool = False) -> dict:
        """Passe en brouillard des loyers de crédit-bail (charge HT, TVA, crédit-bailleur). Un loyer déjà passé ici est refusé ; vérifiez d'abord
        que la facture du crédit-bailleur n'est pas déjà saisie. simulation=true montre les montants sans enregistrer."""
        args = {"company_id": company_id, "fiscal_year_id": fiscal_year_id, "contrat_id": contrat_id, "numeros": numeros, "simulation": simulation}

        def fn(db: Session, p: Principal):
            fy = _fy(db, company_id, fiscal_year_id)
            contract = next((x for x in get_leasings_overview(db, company_id, fiscal_year_id)["contracts"] if x["id"] == contrat_id), None)
            if not contract:
                raise ToolError(f"Contrat {contrat_id} introuvable dans ce dossier.")
            return _book_installments(db, p, fy, contract["schedule"], numeros, simulation, "MCP_LOYER_CREDIT_BAIL", f"credit-bail-{contrat_id}",
                                      lambda n: book_leasing_rent(db, company_id, contrat_id, fiscal_year_id, n))

        return _run("comptabiliser_loyers_credit_bail", SCOPE_SAISIE, company_id, args, fn)

    @mcp.tool(title="Enregistrer les retraitements fiscaux", annotations=WRITE_IDEMPOTENT)
    def enregistrer_retraitements_fiscaux(
        company_id: int,
        fiscal_year_id: int,
        justification: str,
        reintegrations: Optional[float] = None,
        deductions: Optional[float] = None,
        deficits_anterieurs: Optional[float] = None,
        acomptes_is: Optional[float] = None,
        effectif_moyen: Optional[int] = None,
    ) -> dict:
        """Remplace les totaux de retraitements extracomptables de la liasse et l'effectif moyen de l'annexe (les valeurs omises ne changent pas). justification : le détail,
        compte par compte, conservé dans la piste d'audit. Retourne les valeurs avant et après, le résultat fiscal et l'impôt."""
        args = {k: v for k, v in locals().items()}

        def fn(db: Session, p: Principal):
            if _fy(db, company_id, fiscal_year_id).is_closed:
                raise ToolError("Exercice clôturé : modification des retraitements interdite.")
            if not justification.strip():
                raise ToolError("Indiquez le détail des retraitements dans justification.")
            wanted = {"reintegrations_fiscales": reintegrations, "deductions_fiscales": deductions,
                      "deficits_anterieurs": deficits_anterieurs, "acomptes_is_verses": acomptes_is, "effectif_moyen": effectif_moyen}
            wanted = {k: round(v, 2) for k, v in wanted.items() if v is not None}
            if not wanted:
                raise ToolError("Indiquez au moins un montant.")
            if any(v < 0 for v in wanted.values()):
                raise ToolError("Les montants sont positifs : une déduction va dans deductions.")
            adj = get_or_create_adjustment(db, company_id, fiscal_year_id)
            before = {k: getattr(adj, k) or 0.0 for k in wanted}
            for k, v in wanted.items():
                setattr(adj, k, v)
            db.flush()
            h = _audit(db, p, company_id, "MCP_RETRAITEMENTS_FISCAUX", f"exercice-{fiscal_year_id}", {"avant": before, "apres": wanted, "justification": justification[:1500]})
            after = review_liasse(db, company_id, fiscal_year_id)
            return {"avant": before, "apres": wanted, "resultat_fiscal": after["resultat_fiscal"], "impot": after["impot"], "audit_hash": h}

        return _run("enregistrer_retraitements_fiscaux", SCOPE_SAISIE, company_id, args, fn)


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
