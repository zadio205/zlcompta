"""
Router consolidé ZLCompta v2 :
- Utilisateurs locaux & Rôles PAF
- Immobilisations (vue complète, cession PCG 2025, 5 éditions PDF dédiées)
- Catalogue Fiscal Complet (2571..2573, 2069, 1329, 2501/2502, 2067, 2054..2059) + Éditions PDF
- Éditions PDF États Financiers (Bilan, CR, Balance, Grand Livre, Liasse, TVA)
- Factur-X Hybride PDF/A-3 (Téléchargement & Import PDF entrant)
- Clôture d'exercice réelle, Affectation du résultat & À-Nouveaux N+1
"""
import re
from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session
from ..cerfa_editions import filing_edition
from ..database import get_db
from ..auth.context import current_user, is_server_mode
from ..models import Company, FacturXInvoice, FiscalYear, FixedAsset, LocalUser, TaxFormAdjustment, UserCredential
from ..schemas import ApiModel, FacturXImportXMLRequest, FixedAssetUpdate
from ..services.accounting import compute_financial_statements, compute_general_ledger, compute_trial_balance
from ..services.asset_file import assets_csv_template, import_assets_file, preview_assets_file
from ..services.assets import (
    derive_depreciation_account,
    dispose_fixed_asset,
    get_assets_full_overview,
    is_non_depreciable_account,
)
from ..services.cerfa_officiel import render_official_forms
from ..services.closing import allocate_result, check_pre_closing, close_fiscal_year_and_open_next
from ..services.continuous import run_auto_depreciation
from ..services.edi import build_tva_pdf, compute_liasse_fiscale
from ..services.cii import InvalidInvoice, parse_cii
from ..services.file_import import parse_options
from ..services.facturx import import_facturx_xml, import_warnings
from ..services.logo import get_logo
from ..services.pdf_engine import _eur, build_facturx_hybrid_pdf, build_table_pdf, extract_facturx_from_pdf
from ..services.tax_forms import compute_all_tax_forms, get_or_create_adjustment

router = APIRouter(prefix="/api", tags=["ZLCompta v2 — PDF, Immo, Fiscalité Complète, Clôture & Rôles"])


class AssetDisposalRequest(ApiModel):
    fiscal_year_id: int
    disposal_date: date
    disposal_price: float = 0.0
    disposal_type: str = "CESSION"
    tva_rate: Optional[float] = None  # None : taux normal du dossier


class TaxAdjustmentUpdate(ApiModel):
    reintegrations_fiscales: float = 0.0
    deductions_fiscales: float = 0.0
    deficits_anterieurs: float = 0.0
    acomptes_is_verses: float = 0.0
    depenses_cir_personnel: float = 0.0
    depenses_cir_amort: float = 0.0
    depenses_cii_pme: float = 0.0
    dons_mecenat: float = 0.0
    carry_back_rad: float = 0.0
    effectif_moyen: int = 0
    frais_reception: float = 0.0
    cadeaux_clients: float = 0.0


class AllocateResultRequest(ApiModel):
    assembly_date: date
    dividendes_amount: float = 0.0
    reserve_legale_pct: float = 5.0


# --- Rôles Locaux & Paramètres de Profil (avec photo de profil) ---
class LocalUserUpdateRequest(ApiModel):
    full_name: Optional[str] = None
    role: Optional[str] = None
    email: Optional[str] = None
    avatar_url: Optional[str] = None


class LocalUserCreateRequest(ApiModel):
    full_name: str
    role: str = "COLLABORATEUR"
    email: str = ""
    avatar_url: str = ""


def _serialize_local_user(u: LocalUser) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "role": u.role,
        "email": u.email,
        "avatar_url": getattr(u, "avatar_url", "") or "",
    }


@router.get("/users")
def list_local_users(db: Session = Depends(get_db)):
    users = db.query(LocalUser).filter(LocalUser.is_active == True).order_by(LocalUser.id.asc()).all()  # noqa: E712
    if not is_server_mode():
        # Un client invité par code ne travaille pas sur ce poste : ce n'est pas un profil à choisir
        invited = {i for (i,) in db.query(UserCredential.user_id)}
        users = [u for u in users if u.role != "DIRIGEANT" or u.id not in invited]
    return [_serialize_local_user(u) for u in users]


@router.put("/users/{user_id}")
def update_local_user(user_id: int, payload: LocalUserUpdateRequest, db: Session = Depends(get_db)):
    u = db.query(LocalUser).filter(LocalUser.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="Profil utilisateur introuvable.")
    me = current_user()
    if me is not None:
        if not me.is_admin:
            if me.id != u.id:
                raise HTTPException(status_code=403, detail="Vous ne pouvez modifier que votre propre profil.")
            # Le nom et le rôle signent la piste d'audit : seul l'expert-comptable les change.
            payload = payload.model_copy(update={"full_name": None, "role": None})
        else:
            # Le rôle se change dans « Comptes du cabinet », qui vérifie qu'il reste un expert-comptable actif.
            payload = payload.model_copy(update={"role": None})
    if payload.full_name is not None:
        clean_name = payload.full_name.strip()
        if not clean_name:
            raise HTTPException(status_code=400, detail="Le nom complet ne peut pas être vide.")
        u.full_name = clean_name[:120]
    if payload.role is not None:
        role_up = payload.role.strip().upper()
        if role_up not in ("EXPERT_COMPTABLE", "COLLABORATEUR", "DIRIGEANT"):
            raise HTTPException(status_code=400, detail="Rôle invalide (EXPERT_COMPTABLE, COLLABORATEUR ou DIRIGEANT).")
        u.role = role_up
    if payload.email is not None:
        u.email = payload.email.strip()[:150]
    if payload.avatar_url is not None:
        av = payload.avatar_url.strip()
        if av and not av.startswith("data:image/"):
            raise HTTPException(status_code=400, detail="Format de photo de profil invalide (image requise).")
        if len(av) > 1_500_000:
            raise HTTPException(status_code=400, detail="Photo de profil trop volumineuse (max 1 Mo après compression).")
        u.avatar_url = av
    db.commit()
    db.refresh(u)
    return _serialize_local_user(u)


@router.post("/users")
def create_local_user(payload: LocalUserCreateRequest, db: Session = Depends(get_db)):
    import re
    import uuid

    clean_name = payload.full_name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Le nom complet est obligatoire.")
    role_up = payload.role.strip().upper()
    if role_up not in ("EXPERT_COMPTABLE", "COLLABORATEUR", "DIRIGEANT"):
        raise HTTPException(status_code=400, detail="Rôle invalide.")
    av = (payload.avatar_url or "").strip()
    if av and not av.startswith("data:image/"):
        raise HTTPException(status_code=400, detail="Format de photo de profil invalide.")
    if len(av) > 1_500_000:
        raise HTTPException(status_code=400, detail="Photo de profil trop volumineuse.")

    slug = re.sub(r"[^a-z0-9]+", ".", clean_name.lower()).strip(".")[:35] or "membre"
    username = f"{slug}.{uuid.uuid4().hex[:4]}"
    u = LocalUser(
        username=username,
        full_name=clean_name[:120],
        role=role_up,
        email=(payload.email or f"{slug}@cabinet-zl.fr").strip()[:150],
        avatar_url=av,
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return _serialize_local_user(u)


# --- Immobilisations & 5 Éditions PDF ---
@router.get("/companies/{company_id}/assets/full")
def assets_overview(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_assets_full_overview(db, company_id, fiscal_year_id)


@router.get("/companies/{company_id}/assets/import-template")
def assets_import_template(company_id: int):
    csv_bytes = assets_csv_template()
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="modele_immobilisations_zlcompta.csv"'},
    )


@router.post("/companies/{company_id}/assets/preview-file")
def assets_preview_file(company_id: int, file: UploadFile = File(...), options: str = Form("{}"), db: Session = Depends(get_db)):
    return preview_assets_file(db, company_id, file.file.read(), parse_options(options))


@router.post("/companies/{company_id}/assets/import-file")
def assets_import_file(company_id: int, file: UploadFile = File(...), options: str = Form("{}"), db: Session = Depends(get_db)):
    return import_assets_file(db, company_id, file.file.read(), parse_options(options))


@router.post("/companies/{company_id}/assets/book-depreciations")
def assets_book_depreciations(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return run_auto_depreciation(db, company_id, fiscal_year_id)


@router.put("/companies/{company_id}/assets/{asset_id}")
def asset_update(company_id: int, asset_id: int, payload: FixedAssetUpdate, db: Session = Depends(get_db)):
    asset = db.query(FixedAsset).filter(FixedAsset.id == asset_id, FixedAsset.company_id == company_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Immobilisation introuvable.")
    if not asset.is_active:
        raise HTTPException(status_code=400, detail="Impossible de modifier une immobilisation déjà sortie.")
    updates = payload.model_dump(exclude_unset=True)
    if "asset_account" in updates and updates["asset_account"]:
        acc = updates["asset_account"].strip()
        if not acc.startswith("2"):
            raise HTTPException(status_code=400, detail="Le compte d'immobilisation doit appartenir à la classe 2.")
        asset.asset_account = acc
    if "acquisition_value" in updates and updates["acquisition_value"] is not None:
        if float(updates["acquisition_value"]) <= 0:
            raise HTTPException(status_code=400, detail="La valeur d'acquisition HT doit être strictement positive.")
        asset.acquisition_value = round(float(updates["acquisition_value"]), 2)
    if "residual_value" in updates and updates["residual_value"] is not None:
        rv = round(float(updates["residual_value"]), 2)
        if rv < 0 or rv >= asset.acquisition_value:
            raise HTTPException(status_code=400, detail="La valeur résiduelle doit être comprise entre 0 et la valeur brute.")
        asset.residual_value = rv
    if "useful_life_years" in updates and updates["useful_life_years"] is not None:
        yrs = int(updates["useful_life_years"])
        if yrs < 1 or yrs > 50:
            raise HTTPException(status_code=400, detail="La durée doit être comprise entre 1 et 50 ans.")
        asset.useful_life_years = yrs
    if "method" in updates and updates["method"]:
        m = updates["method"].strip().upper()
        if m not in ("LINEAIRE", "DEGRESSIF", "DEROGATOIRE", "NON_AMORTISSABLE"):
            raise HTTPException(status_code=400, detail="Mode d'amortissement invalide.")
        asset.method = m
    for k in ("name", "serial_number", "location", "expense_account", "acquisition_date"):
        if k in updates and updates[k] is not None:
            setattr(asset, k, updates[k].strip() if isinstance(updates[k], str) else updates[k])
    if is_non_depreciable_account(asset.asset_account, asset.method):
        asset.method = "NON_AMORTISSABLE"
        asset.depreciation_account = ""
    elif "depreciation_account" in updates and updates["depreciation_account"] is not None:
        raw_d = updates["depreciation_account"].strip()
        asset.depreciation_account = derive_depreciation_account(asset.asset_account, asset.method) if (not raw_d or len(raw_d) > 6) else raw_d
    elif "asset_account" in updates:
        asset.depreciation_account = derive_depreciation_account(asset.asset_account, asset.method)
    db.commit()
    db.refresh(asset)
    return {
        "id": asset.id,
        "name": asset.name,
        "asset_account": asset.asset_account,
        "depreciation_account": asset.depreciation_account,
        "acquisition_value": asset.acquisition_value,
        "method": asset.method,
    }


@router.delete("/companies/{company_id}/assets/{asset_id}")
def asset_delete(
    company_id: int,
    asset_id: int,
    fiscal_year_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    asset = db.query(FixedAsset).filter(FixedAsset.id == asset_id, FixedAsset.company_id == company_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Immobilisation introuvable.")
    if not asset.is_active:
        raise HTTPException(status_code=400, detail="Impossible de supprimer une immobilisation déjà sortie.")
    if fiscal_year_id is not None:
        fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if fy and fy.is_closed:
            raise HTTPException(status_code=400, detail="Exercice clôturé : suppression interdite.")
    db.delete(asset)
    db.commit()
    return {"status": "deleted", "id": asset_id}


@router.post("/companies/{company_id}/assets/{asset_id}/dispose")
def asset_dispose(company_id: int, asset_id: int, payload: AssetDisposalRequest, db: Session = Depends(get_db)):
    return dispose_fixed_asset(
        db, company_id, asset_id, payload.fiscal_year_id, payload.disposal_date, payload.disposal_price, payload.disposal_type, payload.tva_rate
    )


@router.get("/companies/{company_id}/assets/pdf/{report_type}")
def assets_pdf(
    company_id: int,
    report_type: str,  # dotations, rapprochement, inventaire, plan, cessions
    fiscal_year_id: int = Query(...),
    db: Session = Depends(get_db),
):
    if report_type not in ("dotations", "rapprochement", "inventaire", "plan", "cessions"):
        raise HTTPException(status_code=400, detail=f"Type d'état PDF invalide : {report_type}.")
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    data = get_assets_full_overview(db, company_id, fiscal_year_id)
    hdr = f"{company.name} • SIREN {company.siren} • Millésime {data['millesime']}"

    if report_type == "dotations":
        rows = [
            [r["name"], r["asset_account"], r["method"], _eur(r["acquisition_value"]), _eur(r["dotation_economique"]), _eur(r["dotation_derogatoire"]), _eur(r["cumul_fin"]), _eur(r["vnc_fin"])]
            for r in data["dotations"]
        ] or [["Aucune immobilisation active sur cet exercice", "—", "—", "—", "—", "—", "—", "—"]]
        pdf = build_table_pdf(
            title="ÉTAT DES DOTATIONS AUX AMORTISSEMENTS",
            subtitle=f"Exercice {data['millesime']} — Linéaire, Dégressif & Dérogatoire",
            company_header=hdr,
            headers=["Immobilisation", "Compte", "Méthode", "Brut", "Dot. Éco.", "Dot. Dérog.", "Cumul Fin", "VNC Fin"],
            rows=rows,
            landscape_mode=True,
        )
    elif report_type == "rapprochement":
        rows = [
            [r["type"], r["account_num"], _eur(r["montant_fichier_immo"]), _eur(r["montant_comptabilite"]), _eur(r["ecart"]), r["status"]]
            for r in data["reconciliation"]
        ] or [["Aucun compte d'immobilisation mouvementé", "—", "—", "—", "—", "OK"]]
        pdf = build_table_pdf(
            title="ÉTAT DE RAPPROCHEMENT IMMOBILISATIONS ↔ COMPTABILITÉ GÉNÉRALE",
            subtitle=f"Contrôle des classes 20/21, 28, 681 et 145 — Écarts détectés : {data['summary']['reconciliation_gaps']}",
            company_header=hdr,
            headers=["Catégorie", "Compte PCG", "Fichier Immobilisations", "Comptabilité Générale", "Écart", "Statut"],
            rows=rows,
            landscape_mode=True,
        )
    elif report_type == "inventaire":
        rows = [
            [r["serial_number"], r["name"], r["location"], r["asset_account"], r["acquisition_date"], _eur(r["acquisition_value"]), _eur(r["cumul_amortissements"]), _eur(r["vnc"])]
            for r in data["inventory"]
        ] or [["—", "Aucune donnée sur cet exercice", "—", "—", "—", "—", "—", "—"]]
        pdf = build_table_pdf(
            title="INVENTAIRE DÉTAILLÉ DES IMMOBILISATIONS",
            subtitle=f"Total Brut : {_eur(data['summary']['total_brut'])} • Total VNC : {_eur(data['summary']['total_vnc'])}",
            company_header=hdr,
            headers=["N° Inventaire", "Désignation", "Localisation", "Compte", "Acquis le", "Valeur Brute", "Cumul Amort.", "VNC"],
            rows=rows,
            landscape_mode=True,
        )
    elif report_type == "plan":
        rows = []
        for a in data["inventory"]:
            for p in a["plan"]:
                rows.append([a["name"], str(p["year"]), _eur(p["dotation_economique"]), _eur(p["dotation_fiscale"]), _eur(p["dotation_derogatoire"]), _eur(p["reprise_derogatoire"]), _eur(p["cumul_derogatoire"]), _eur(p["vnc_fin"])])
        if not rows:
            rows = [["Aucune donnée amortissable sur cet exercice", "—", "—", "—", "—", "—", "—", "—"]]
        pdf = build_table_pdf(
            title="PLAN D'AMORTISSEMENT PLURIANNUEL DES IMMOBILISATIONS",
            subtitle="Échéancier économique, fiscal et dérogatoire (solde 145) par bien",
            company_header=hdr,
            headers=["Immobilisation", "Année", "Dot. Éco.", "Dot. Fiscale", "Dot. Dérog.", "Rep. Dérog.", "Solde 145", "VNC Fin"],
            rows=rows,
            landscape_mode=True,
        )
    else:  # cessions
        rows = [
            [r["name"], r["disposal_type"], r["disposal_date"], _eur(r["acquisition_value"]), _eur(r["cumul_amortissements"]), _eur(r["vnc_cession"]), _eur(r["disposal_price"]), _eur(r["plus_moins_value"]), r["qualification_2059a"]]
            for r in data["disposals"]
        ] or [["Aucune cession ou sortie enregistrée sur cet exercice", "—", "—", "—", "—", "—", "—", "—", "—"]]
        pdf = build_table_pdf(
            title="TABLEAU DES CESSIONS & SORTIES D'IMMOBILISATIONS (PCG 2025 / 2059-A)",
            subtitle="Qualification Plus/Moins-Values Court Terme & Long Terme (CGI art. 39 duodecies)",
            company_header=hdr,
            headers=["Immobilisation", "Type", "Date Sortie", "Brut", "Amort.", "VNC (657)", "Prix (757)", "PV / MV", "2059-A"],
            rows=rows,
            landscape_mode=True,
        )
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="immo-{report_type}-{data["millesime"]}.pdf"'})


# --- Catalogue Fiscal Complet & PDF ---
@router.get("/companies/{company_id}/tax-forms")
def get_tax_forms(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return compute_all_tax_forms(db, company_id, fiscal_year_id)


@router.put("/companies/{company_id}/tax-forms/adjustments")
def update_tax_adjustments(company_id: int, fiscal_year_id: int = Query(...), payload: TaxAdjustmentUpdate = ..., db: Session = Depends(get_db)):
    adj = get_or_create_adjustment(db, company_id, fiscal_year_id)
    for k, v in payload.model_dump().items():
        setattr(adj, k, v)
    db.commit()
    return compute_all_tax_forms(db, company_id, fiscal_year_id)


@router.get("/companies/{company_id}/tax-forms/{form_code}/pdf")
def download_tax_form_pdf(company_id: int, form_code: str, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    data = compute_all_tax_forms(db, company_id, fiscal_year_id)
    form = next((f for f in data["forms"] if f["code"].lower() == form_code.lower()), None)
    if not form:
        raise HTTPException(status_code=404, detail=f"Formulaire {form_code} introuvable.")
    if form["code"] == "2572-SD":
        fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
        pdf = render_official_forms(["2572-SD"], filing_edition("2572-SD", fy.end_date), {"2572-SD": form["cells"]}, company, fy)
        return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="2572-SD-{data["millesime"]}.pdf"'})
    pdf = build_table_pdf(
        title=f"FORMULAIRE DGFiP {form['code']} — {form['title']}",
        subtitle=f"Millésime {data['millesime']} • Filière {form['edi_channel']}",
        company_header=f"{company.name} • SIREN {company.siren} • Régime {company.tax_regime}",
        headers=["Code Rubrique", "Désignation", "Montant / Valeur"],
        rows=[[l["code"], l["label"], _eur(l["value"])] for l in form["lines"]],
    )
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{form["code"]}-{data["millesime"]}.pdf"'})


# --- Éditions PDF Comptables (Bilan, CR, Balance, Grand Livre, Liasse, TVA) ---
@router.get("/companies/{company_id}/statements/pdf/{doc_type}")
def download_statement_pdf(
    company_id: int,
    doc_type: str,  # bilan, cr, balance, grand-livre, liasse, tva
    fiscal_year_id: int = Query(...),
    db: Session = Depends(get_db),
):
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    hdr = f"{company.name} • SIREN {company.siren} • {fy.label} (Millésime {fy.millesime})"

    if doc_type == "bilan":
        stmts = compute_financial_statements(db, company_id, fiscal_year_id)
        a, p = stmts["bilan"]["actif"], stmts["bilan"]["passif"]
        rows = [
            ["ACTIF IMMOBILISÉ", _eur(a["total_actif_immobilise"]), "CAPITAUX PROPRES", _eur(p["total_capitaux_propres"])],
            ["  Immobilisations incorporelles", _eur(a["immobilisations_incorporelles"]["net"]), "  Capital social", _eur(p["capital_social"])],
            ["  Immobilisations corporelles", _eur(a["immobilisations_corporelles"]["net"]), "  Réserves & RAN", _eur(p["reserves"] + p["report_a_nouveau"])],
            ["ACTIF CIRCULANT", _eur(a["total_actif_circulant"]), "  Résultat de l'exercice", _eur(p["resultat_exercice"])],
            ["  Créances clients", _eur(a["creances_clients"]), "PROVISIONS & DETTES", _eur(p["provisions_risques_charges"] + p["total_dettes"])],
            ["  Créances fiscales / CCA", _eur(a["creances_fiscales_sociales"] + a["charges_constatees_avance"]), "  Dettes financières", _eur(p["dettes_financieres"])],
            ["  Disponibilités", _eur(a["disponibilites"]), "  Dettes fournisseurs/fisc./soc.", _eur(p["dettes_fournisseurs"] + p["dettes_fiscales"] + p["dettes_sociales"])],
            ["TOTAL GÉNÉRAL ACTIF", _eur(a["total_actif"]), "TOTAL GÉNÉRAL PASSIF", _eur(p["total_passif"])],
        ]
        pdf = build_table_pdf("BILAN COMPTABLE AVANT RÉPARTITION (PCG 2025)", f"Norme {fy.pcg_version}", hdr, ["Actif", "Net N", "Passif", "Net N"], rows, landscape_mode=True)
    elif doc_type == "cr":
        stmts = compute_financial_statements(db, company_id, fiscal_year_id)
        cr = stmts["compte_de_resultat"]
        rows = [
            ["Chiffre d'affaires net", _eur(cr["chiffre_affaires"])],
            ["Total produits d'exploitation", _eur(cr["total_produits_exploitation"])],
            ["Achats consommés & charges externes", _eur(-cr["achats_consommes"] - cr["autres_achats_charges_externes"])],
            ["Impôts, taxes et charges de personnel", _eur(-cr["impots_taxes"] - cr["charges_personnel"])],
            ["Dotations aux amortissements", _eur(-cr["dotations_amortissements"])],
            ["RÉSULTAT D'EXPLOITATION", _eur(cr["resultat_exploitation"])],
            ["Résultat financier", _eur(cr["resultat_financier"])],
            ["Résultat exceptionnel (majeur & inhabituel)", _eur(cr["resultat_exceptionnel"])],
            ["Impôt sur les bénéfices (IS)", _eur(-cr["impot_sur_benefices"])],
            ["RÉSULTAT NET DE L'EXERCICE", _eur(cr["resultat_net"])],
        ]
        pdf = build_table_pdf("COMPTE DE RÉSULTAT EN LISTE (ANC 2022-06)", f"Norme {fy.pcg_version}", hdr, ["Rubrique", "Montant N"], rows)
    elif doc_type == "balance":
        rows_b = compute_trial_balance(db, company_id, fiscal_year_id)
        pdf = build_table_pdf(
            "BALANCE GÉNÉRALE DES COMPTES",
            f"{len(rows_b)} comptes mouvementés",
            hdr,
            ["Compte", "Libellé", "Débit", "Crédit", "Solde Déb.", "Solde Créd."],
            [[r["account_num"], r["account_label"][:42], _eur(r["debit"]), _eur(r["credit"]), _eur(r["solde_debiteur"]), _eur(r["solde_crediteur"])] for r in rows_b],
            landscape_mode=True,
        )
    elif doc_type == "grand-livre":
        gl = compute_general_ledger(db, company_id, fiscal_year_id)
        rows_gl = []
        for acc in gl:
            for m in acc["movements"]:
                rows_gl.append([acc["account_num"], m["ecriture_date"], m["piece_ref"], m["line_label"][:40], _eur(m["debit"]), _eur(m["credit"]), _eur(m["solde_cumule"])])
        pdf = build_table_pdf("GRAND LIVRE GÉNÉRAL", f"{len(rows_gl)} lignes comptables", hdr, ["Compte", "Date", "Pièce", "Libellé", "Débit", "Crédit", "Cumul"], rows_gl, landscape_mode=True)
    elif doc_type == "liasse":
        liasse = compute_liasse_fiscale(db, company_id, fiscal_year_id)
        rows_l = []
        for t in liasse["tables"]:
            for c in t["codes"]:
                rows_l.append([t["form"], c["code"], c["label"], _eur(c["value"])])
        pdf = build_table_pdf(f"LIASSE FISCALE {liasse['form_set']}", f"Millésime {fy.millesime}", hdr, ["Tableau", "Code", "Rubrique", "Montant"], rows_l)
    else:
        pdf, _name = build_tva_pdf(db, company_id, fiscal_year_id)

    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{doc_type}-{fy.millesime}.pdf"'})


# --- Factur-X Hybride PDF/A-3 Réel (Export & Import PDF) ---
@router.get("/companies/{company_id}/facturx/{invoice_id}/pdf")
def download_facturx_hybrid_pdf(company_id: int, invoice_id: int, db: Session = Depends(get_db)):
    inv = db.query(FacturXInvoice).filter(FacturXInvoice.id == invoice_id, FacturXInvoice.company_id == company_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Facture Factur-X introuvable.")
    pdf_bytes = build_facturx_hybrid_pdf(inv.xml_payload, get_logo(db, company_id) if inv.direction == "SORTANTE" else None)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{re.sub(r'[^A-Za-z0-9._-]+', '_', inv.invoice_number)}-facturx.pdf"'},
    )


@router.post("/companies/{company_id}/facturx/import-pdf")
async def import_facturx_pdf(
    company_id: int,
    fiscal_year_id: int = Query(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    pdf_bytes = await file.read()
    try:
        xml_name, xml_str = extract_facturx_from_pdf(pdf_bytes)
    except Exception as exc:  # la bibliothèque PDF lève des erreurs très diverses sur un fichier abîmé
        raise HTTPException(status_code=400, detail=f"Aucune facture Factur-X lisible dans ce PDF : {exc}")
    try:
        inv = import_facturx_xml(
            db,
            company_id,
            FacturXImportXMLRequest(fiscal_year_id=fiscal_year_id, xml_content=xml_str, direction="ENTRANTE", auto_book=True),
        )
    except InvalidInvoice as exc:
        raise HTTPException(status_code=400, detail=f"Factur-X refusée : {exc}")
    return {
        "extracted_xml_filename": xml_name,
        "id": inv.id,
        "invoice_number": inv.invoice_number,
        "amount_ttc": inv.amount_ttc,
        "linked_entry_id": inv.linked_entry_id,
        "warnings": import_warnings(parse_cii(inv.xml_payload)),
    }


# --- Clôture d'exercice réelle & À-Nouveaux N+1 ---
@router.get("/companies/{company_id}/fiscal-years/{fiscal_year_id}/pre-close")
def get_pre_close(company_id: int, fiscal_year_id: int, db: Session = Depends(get_db)):
    return check_pre_closing(db, company_id, fiscal_year_id)


@router.post("/companies/{company_id}/fiscal-years/{fiscal_year_id}/close")
def post_close_year(
    company_id: int,
    fiscal_year_id: int,
    x_zl_actor: Optional[str] = Header(default=None, alias="X-ZL-Actor"),
    x_zl_role: str = Header(default="EXPERT_COMPTABLE", alias="X-ZL-Role"),
    db: Session = Depends(get_db),
):
    return close_fiscal_year_and_open_next(
        db,
        company_id,
        fiscal_year_id,
        actor_name=x_zl_actor,
        actor_role=x_zl_role,
    )


@router.post("/companies/{company_id}/fiscal-years/{fiscal_year_id}/allocate-result")
def post_allocate_result(
    company_id: int,
    fiscal_year_id: int,
    payload: AllocateResultRequest,
    x_zl_role: str = Header(default="EXPERT_COMPTABLE", alias="X-ZL-Role"),
    db: Session = Depends(get_db),
):
    return allocate_result(
        db,
        company_id,
        fiscal_year_id,
        assembly_date=payload.assembly_date,
        dividendes_amount=payload.dividendes_amount,
        reserve_legale_pct=payload.reserve_legale_pct,
        actor_role=x_zl_role,
    )
