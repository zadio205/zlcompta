"""
Générateur PDF complet du Dossier de Travail de Révision Comptable (OEC / NP 2300 / NEP 230) :
- Page de garde & Fiche signalétique de mission + KPI + Sommaire intégral
- Section 1 : Synthèse Financière (Bilan Actif/Passif, Compte de Résultat & SIG)
- Section 2 : Synthèse des Cycles de Révision (A → G) & Seuil de Signification
- Section 3 : Feuilles Maîtresses Détaillées N / N-1 & Programmes de Travail NEP (Cycle par Cycle)
- Section 4 : Feuille de Travail TVA (Multi-taux, Comptes 445* & Périodes verrouillées)
- Section 5 : Inventaire, Cut-Off (CCA / PCA / FNP / FAE), Stocks & Créances Douteuses
- Section 6 : Contrôles Annexes (Trésorerie, Immobilisations, Emprunts & Crédit-Bail)
- Section 7 : Centre d'Anomalies, Notes de Révision & Questions Client par Compte
- Section 8 : Piste d'Audit Fiable (PAF), GED & Visa de Supervision
"""
from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any, Dict, List
from xml.sax.saxutils import escape as xml_escape

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from ..models import (
    AccountRevisionState,
    AuditChainBlock,
    BankTransaction,
    Company,
    FiscalYear,
    FixedAsset,
    GedDocument,
    JournalEntry,
    LeasingContract,
    Loan,
    TvaPeriodLock,
)
from .accounting import compute_financial_statements, compute_trial_balance
from .continuous import compute_asset_schedule
from .plaquette_legal_docs import _resolve_cabinet_and_ec
from .revision import get_revision_dossier
from .tva import vat_regime

FOREST = colors.HexColor("#14291a")
FOREST_MED = colors.HexColor("#24472d")
PISTACHE_BG = colors.HexColor("#e8f2dc")
PISTACHE_LIGHT = colors.HexColor("#f5f9f0")
ROW_ALT = colors.HexColor("#f9fbf6")
BORDER = colors.HexColor("#d3dec7")
TEXT_DARK = colors.HexColor("#111827")
MUTED = colors.HexColor("#5c7361")
WARN_BG = colors.HexColor("#fef3c7")
WARN_TXT = colors.HexColor("#92400e")
ERR_BG = colors.HexColor("#fee2e2")
ERR_TXT = colors.HexColor("#991b1b")


def _esc(val: object) -> str:
    return xml_escape(str(val if val is not None else ""))


def _eur(val: float) -> str:
    return f"{float(val or 0.0):,.2f} €".replace(",", " ").replace(".", ",")


def _eur0(val: float) -> str:
    return f"{float(val or 0.0):,.0f} €".replace(",", " ")


def _fmt_date(d: object) -> str:
    if isinstance(d, (date, datetime)):
        return d.strftime("%d/%m/%Y")
    s = str(d or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return f"{s[8:10]}/{s[5:7]}/{s[0:4]}"
    return s or "—"


def _make_numbered_canvas(header_left: str, footer_left: str):
    class _RevisionNumberedCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states: List[dict] = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_chrome(num_pages)
                super().showPage()
            super().save()

        def _draw_chrome(self, page_count: int):
            pnum = self.getPageNumber()
            w, h = A4
            self.saveState()
            if pnum >= 2:
                self.setStrokeColor(BORDER)
                self.setLineWidth(0.5)
                self.line(15 * mm, h - 13 * mm, w - 15 * mm, h - 13 * mm)
                self.setFont("Helvetica-Bold", 7.5)
                self.setFillColor(FOREST)
                self.drawString(15 * mm, h - 10.5 * mm, header_left)
                self.setFont("Helvetica", 7.5)
                self.setFillColor(MUTED)
                self.drawRightString(w - 15 * mm, h - 10.5 * mm, "Dossier de Travail de Révision Comptable — Conforme OEC / PCG 2025")

            self.setStrokeColor(BORDER)
            self.setLineWidth(0.5)
            self.line(15 * mm, 13 * mm, w - 15 * mm, 13 * mm)
            self.setFont("Helvetica", 7.5)
            self.setFillColor(MUTED)
            self.drawString(15 * mm, 9 * mm, footer_left)
            self.setFont("Helvetica-Bold", 7.5)
            self.setFillColor(FOREST)
            self.drawRightString(w - 15 * mm, 9 * mm, f"Page {pnum} / {page_count}")
            self.restoreState()

    return _RevisionNumberedCanvas


def _std_table_style(*, right_cols: List[int] | None = None, header_bg=FOREST) -> TableStyle:
    cmds: List[tuple] = [
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for col in (right_cols or []):
        cmds.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    return TableStyle(cmds)


def build_complete_revision_dossier_pdf(db: Session, company_id: int, fiscal_year_id: int) -> bytes:
    from .revision_pro import (
        compute_company_anomalies,
        compute_cutoff_proposals,
        compute_doubtful_receivable_proposals,
        get_or_create_revision_settings,
        list_inventory_cutoff_entries,
    )

    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    dossier = get_revision_dossier(db, company_id, fiscal_year_id)
    settings = get_or_create_revision_settings(db, company_id)
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    bal_n = compute_trial_balance(db, company_id, fiscal_year_id)
    inv_data = list_inventory_cutoff_entries(db, company_id, fiscal_year_id)
    doubtful_data = compute_doubtful_receivable_proposals(db, company_id, fiscal_year_id, min_age_days=365)
    cutoff_proposals_data = compute_cutoff_proposals(db, company_id, fiscal_year_id)
    anomalies_data = compute_company_anomalies(db, company_id, fiscal_year_id)
    cab = _resolve_cabinet_and_ec(db, company)

    cycles: List[dict] = dossier.get("cycles", [])
    cadrage_tva: Dict[str, Any] = dossier.get("cadrage_tva") or {}
    val_count = sum(1 for c in cycles if c.get("status") in ("REVISE", "VALIDE_EC", "VALIDE"))
    codes = [str(c.get("cycle_code", "")) for c in cycles if c.get("cycle_code")]
    cycle_range = f"{codes[0]} → {codes[-1]}" if len(codes) > 1 else (codes[0] if codes else "A → G")

    ca_ht = float(cadrage_tva.get("ca_ht_70", 0.0) or 0.0)
    mat_fixed = float(settings.materiality_amount or 0.0)
    mat_pct = float(settings.materiality_pct_ca or 0.0)
    effective_mat = max(mat_fixed, round(ca_ht * mat_pct / 100.0, 2) if ca_ht > 0 and mat_pct > 0 else 0.0)

    total_dil_done = sum(int(c.get("guide_completed_count", 0)) for c in cycles)
    total_dil_all = sum(int(c.get("guide_total_count", 0)) for c in cycles)
    sig_accounts_count = sum(
        1 for c in cycles for r in c.get("lead_sheet", []) if abs(float(r.get("solde_n", 0.0))) >= effective_mat
    )

    # Données complémentaires base
    tva_locks = (
        db.query(TvaPeriodLock)
        .filter(TvaPeriodLock.company_id == company_id, TvaPeriodLock.fiscal_year_id == fiscal_year_id)
        .order_by(TvaPeriodLock.start_date.asc())
        .all()
    )
    assets = db.query(FixedAsset).filter(FixedAsset.company_id == company_id, FixedAsset.is_active == True).all()  # noqa: E712
    loans = db.query(Loan).filter(Loan.company_id == company_id).all()
    leasings = db.query(LeasingContract).filter(LeasingContract.company_id == company_id).all()
    bank_total = db.query(BankTransaction).filter(BankTransaction.company_id == company_id).count()
    bank_unrec_rows = (
        db.query(BankTransaction)
        .filter(BankTransaction.company_id == company_id, BankTransaction.reconciled == False)  # noqa: E712
        .all()
    )
    bank_unrec_amt = round(sum(abs(float(t.amount_cents or 0)) / 100.0 for t in bank_unrec_rows), 2)

    rev_states = (
        db.query(AccountRevisionState)
        .filter(AccountRevisionState.company_id == company_id, AccountRevisionState.fiscal_year_id == fiscal_year_id)
        .order_by(AccountRevisionState.account_num.asc())
        .all()
    )
    notes_states = [s for s in rev_states if (s.note or "").strip() or (s.client_question or "").strip() or (s.client_answer or "").strip()]

    entries_total = db.query(JournalEntry).filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id).count()
    entries_valid = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, JournalEntry.status == "VALIDE")
        .count()
    )
    ged_count = db.query(GedDocument).filter(GedDocument.company_id == company_id).count()
    paf_blocks = (
        db.query(AuditChainBlock)
        .filter(AuditChainBlock.company_id == company_id)
        .order_by(AuditChainBlock.block_index.asc())
        .all()
    )

    # Styles typographiques
    styles = getSampleStyleSheet()
    cover_tag_st = ParagraphStyle("CoverTag", parent=styles["Normal"], fontSize=8.5, fontName="Helvetica-Bold", textColor=FOREST_MED, spaceAfter=4)
    cover_title_st = ParagraphStyle("CoverTitle", parent=styles["Heading1"], fontSize=20, leading=24, textColor=FOREST, spaceAfter=6)
    cover_sub_st = ParagraphStyle("CoverSub", parent=styles["Normal"], fontSize=10, leading=14, textColor=MUTED, spaceAfter=10)
    h1_st = ParagraphStyle("RevH1", parent=styles["Heading1"], fontSize=13, leading=16, fontName="Helvetica-Bold", textColor=FOREST, spaceBefore=6, spaceAfter=4)
    h2_st = ParagraphStyle("RevH2", parent=styles["Heading2"], fontSize=10.5, leading=13, fontName="Helvetica-Bold", textColor=FOREST_MED, spaceBefore=8, spaceAfter=3)
    sub_st = ParagraphStyle("RevSub", parent=styles["Normal"], fontSize=8.2, leading=11, textColor=MUTED, spaceAfter=6)
    body_st = ParagraphStyle("RevBody", parent=styles["Normal"], fontSize=8.2, leading=11, textColor=TEXT_DARK)
    cell_st = ParagraphStyle("RevCell", parent=styles["Normal"], fontSize=7.6, leading=10, textColor=TEXT_DARK)
    cell_bold_st = ParagraphStyle("RevCellB", parent=styles["Normal"], fontSize=7.6, leading=10, fontName="Helvetica-Bold", textColor=FOREST)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
    )
    story: List[Any] = []

    bilan_a = stmts["bilan"]["actif"]
    bilan_p = stmts["bilan"]["passif"]
    cr = stmts["compte_de_resultat"]
    sig = stmts["sig"]
    eq_diff = float(stmts["bilan"].get("ecart_equilibre", 0.0))

    # =========================================================================
    # PAGE DE GARDE & FICHE SIGNALÉTIQUE DE MISSION
    # =========================================================================
    story.append(Paragraph(_esc(cab["cabinet_name"].upper()), cover_tag_st))
    story.append(Paragraph(f"DOSSIER DE RÉVISION COMPTABLE — {_esc(company.name)}", cover_title_st))
    story.append(
        Paragraph(
            f"Dossier de travail annuel conforme aux normes professionnelles OEC / NP 2300 / NEP 230 • "
            f"Exercice {fy.millesime} du {_fmt_date(fy.start_date)} au {_fmt_date(fy.end_date)} ({_esc(fy.pcg_version)}).",
            cover_sub_st,
        )
    )

    # Cartouche identité dossier
    id_rows = [
        [Paragraph("<b>FICHE SIGNALÉTIQUE DE LA MISSION</b>", cell_bold_st), "", "", ""],
        [Paragraph("<b>Raison sociale</b>", cell_st), Paragraph(_esc(company.name), cell_bold_st), Paragraph("<b>SIREN / SIRET</b>", cell_st), Paragraph(f"{_esc(company.siren)} / {_esc(company.siret or '—')}", cell_st)],
        [Paragraph("<b>Forme juridique</b>", cell_st), Paragraph(_esc(company.legal_form), cell_st), Paragraph("<b>Code APE / TVA UE</b>", cell_st), Paragraph(f"{_esc(company.ape_code or '—')} / {_esc(company.tva_intracom or '—')}", cell_st)],
        [Paragraph("<b>Adresse siège</b>", cell_st), Paragraph(_esc(f"{company.address or ''}, {company.postal_code or ''} {company.city or ''}".strip(" ,")), cell_st), Paragraph("<b>Dirigeant</b>", cell_st), Paragraph(_esc(company.director_name or "—"), cell_st)],
        [Paragraph("<b>Régime fiscal / TVA</b>", cell_st), Paragraph(f"{_esc(company.tax_regime)} / {_esc(vat_regime(company, fy))}", cell_st), Paragraph("<b>Type de mission</b>", cell_st), Paragraph(f"{_esc(company.mission_type or 'PRESENTATION')} (Hon. {_eur0(company.mission_fee_annual or 0)}/an)", cell_st)],
        [Paragraph("<b>Expert-Comptable</b>", cell_st), Paragraph(f"{_esc(cab['ec_name'])} — {_esc(cab['ec_title'])}", cell_st), Paragraph("<b>Édité le</b>", cell_st), Paragraph(datetime.now().strftime("%d/%m/%Y à %H:%M"), cell_st)],
    ]
    id_tbl = Table(id_rows, colWidths=[30 * mm, 60 * mm, 30 * mm, 60 * mm])
    id_tbl.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)),
        ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_BG),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(id_tbl)
    story.append(Spacer(1, 6 * mm))

    # Bandeau KPI Exécutifs
    kpi_rows = [
        [
            Paragraph("<b>CHIFFRE D'AFFAIRES HT</b>", cell_st),
            Paragraph("<b>RÉSULTAT NET</b>", cell_st),
            Paragraph("<b>TOTAL BILAN ACTIF / PASSIF</b>", cell_st),
            Paragraph("<b>SEUIL DE SIGNIFICATION</b>", cell_st),
            Paragraph("<b>AVANCEMENT RÉVISION</b>", cell_st),
        ],
        [
            Paragraph(f"<b>{_eur(cr['chiffre_affaires'])}</b>", cell_bold_st),
            Paragraph(f"<b>{_eur(cr['resultat_net'])}</b>", cell_bold_st),
            Paragraph(f"<b>{_eur(bilan_a['total_actif'])}</b><br/>Écart : {_eur(eq_diff)}", cell_st),
            Paragraph(f"<b>{_eur0(effective_mat)}</b><br/>({mat_fixed:,.0f} € / {mat_pct:.1f} % CA)".replace(",", " "), cell_st),
            Paragraph(
                f"<b>{dossier.get('reviewed_accounts_total', 0)}/{dossier.get('accounts_total', 0)} comptes</b> ({dossier.get('progress_pct', 0)} %)<br/>"
                f"Cycles : {val_count}/{len(cycles)} • NEP : {total_dil_done}/{total_dil_all}",
                cell_st,
            ),
        ],
    ]
    kpi_tbl = Table(kpi_rows, colWidths=[34 * mm, 32 * mm, 42 * mm, 34 * mm, 38 * mm])
    kpi_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), FOREST),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("BACKGROUND", (0, 1), (-1, 1), PISTACHE_LIGHT),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 6 * mm))

    # Sommaire exhaustif du Dossier de Travail
    story.append(Paragraph("SOMMAIRE DU DOSSIER DE TRAVAIL", h2_st))
    toc_rows = [
        ["Section", "Contenu détaillé du dossier", "Éléments inclus"],
        ["1", "Synthèse Financière — Bilan, Compte de Résultat & SIG", f"Actif {_eur0(bilan_a['total_actif'])} / Résultat {_eur0(cr['resultat_net'])}"],
        ["2", f"Synthèse des Cycles de Révision ({cycle_range}) & Seuil de Signification", f"{len(cycles)} cycles • {sig_accounts_count} compte(s) ≥ {_eur0(effective_mat)}"],
        ["3", "Feuilles Maîtresses N / N-1 & Programmes de Travail NEP par Cycle", f"{sum(len(c.get('lead_sheet', [])) for c in cycles)} comptes • {total_dil_all} diligences"],
        ["4", "Feuille de Travail TVA Multi-Taux, Comptes 445* & Périodes Verrouillées", f"{len(cadrage_tva.get('by_rate', []))} taux • {len(tva_locks)} période(s) verrouillée(s)"],
        ["5", "Inventaire, Cut-Off (CCA / PCA / FNP / FAE), Stocks & Créances Douteuses", f"{inv_data.get('count', 0)} OD comptabilisée(s)"],
        ["6", "Contrôles Annexes : Trésorerie, Immobilisations, Emprunts & Crédit-Bail", f"{len(assets)} immo(s) • {len(loans)} emprunt(s) • {len(leasings)} CB"],
        ["7", "Centre d'Anomalies, Notes de Révision & Questions Client par Compte", f"{anomalies_data.get('blocking_count', 0)} bl. / {anomalies_data.get('warning_count', 0)} alertes • {len(notes_states)} note(s)"],
        ["8", "Piste d'Audit Fiable (PAF), GED & Visa de Supervision NP 2300", f"{entries_valid}/{entries_total} écritures validées • {len(paf_blocks)} blocs PAF"],
    ]
    toc_tbl = Table(toc_rows, colWidths=[16 * mm, 108 * mm, 56 * mm])
    toc_tbl.setStyle(_std_table_style())
    story.append(toc_tbl)
    story.append(PageBreak())

    # =========================================================================
    # SECTION 1 : SYNTHÈSE FINANCIÈRE (BILAN, CR & SIG)
    # =========================================================================
    story.append(Paragraph("1. SYNTHÈSE FINANCIÈRE — BILAN, COMPTE DE RÉSULTAT & SIG", h1_st))
    story.append(
        Paragraph(
            f"États comptables arrêtés au {_fmt_date(fy.end_date)} ({_esc(fy.pcg_version)}) • "
            f"Écart d'équilibre Bilan : <b>{_eur(eq_diff)}</b>.",
            sub_st,
        )
    )

    bilan_rows = [
        ["ACTIF (NET)", "Montant (€)", "PASSIF", "Montant (€)"],
        ["Immobilisations incorporelles nettes", _eur(bilan_a["immobilisations_incorporelles"]["net"]), "Capital social", _eur(bilan_p["capital_social"])],
        ["Immobilisations corporelles nettes", _eur(bilan_a["immobilisations_corporelles"]["net"]), "Réserves & Report à nouveau", _eur(bilan_p["reserves"] + bilan_p["report_a_nouveau"])],
        ["Immobilisations financières nettes", _eur(bilan_a["immobilisations_financieres"]["net"]), "Résultat de l'exercice", _eur(bilan_p["resultat_exercice"])],
        ["Total Actif Immobilisé", _eur(bilan_a["total_actif_immobilise"]), "Total Capitaux Propres", _eur(bilan_p["total_capitaux_propres"])],
        ["Stocks & en-cours", _eur(bilan_a["stocks"]), "Provisions pour risques & charges", _eur(bilan_p["provisions_risques_charges"])],
        ["Créances clients nettes (41 - 491)", _eur(bilan_a["creances_clients"]), "Dettes financières (16 / 17 / 455)", _eur(bilan_p["dettes_financieres"])],
        ["Autres créances (fiscales / sociales)", _eur(bilan_a["creances_fiscales_sociales"]), "Dettes fournisseurs", _eur(bilan_p["dettes_fournisseurs"])],
        ["Charges constatées d'avance (486)", _eur(bilan_a["charges_constatees_avance"]), "Dettes fiscales & sociales + PCA", _eur(bilan_p["dettes_sociales"] + bilan_p["dettes_fiscales"] + bilan_p["produits_constates_avance"])],
        ["Disponibilités (50 / 51 / 53 - 59)", _eur(bilan_a["disponibilites"]), "Concours bancaires courants", _eur(bilan_p["concours_bancaires"])],
        ["TOTAL ACTIF", _eur(bilan_a["total_actif"]), "TOTAL PASSIF", _eur(bilan_p["total_passif"])],
    ]
    bilan_tbl = Table(bilan_rows, colWidths=[60 * mm, 30 * mm, 60 * mm, 30 * mm], repeatRows=1)
    bilan_st = _std_table_style(right_cols=[1, 3])
    bilan_st.add("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold")
    bilan_st.add("BACKGROUND", (0, -1), (-1, -1), PISTACHE_BG)
    bilan_st.add("FONTNAME", (0, 4), (-1, 4), "Helvetica-Bold")
    bilan_tbl.setStyle(bilan_st)
    story.append(bilan_tbl)
    story.append(Spacer(1, 5 * mm))

    sig_rows = [
        ["Soldes Intermédiaires de Gestion & Compte de Résultat", "Montant (€)", "Indicateur / Ratio"],
        ["Chiffre d'affaires net (Classe 70)", _eur(sig["chiffre_affaires"]), "Base 100 % CA"],
        ["Achats consommés & Charges externes (60 / 61 / 62)", _eur(cr["achats_consommes"] + cr["autres_achats_charges_externes"]), "—"],
        ["Valeur Ajoutée", _eur(sig["valeur_ajoutee"]), f"{round(sig['valeur_ajoutee'] / sig['chiffre_affaires'] * 100, 1) if sig['chiffre_affaires'] else 0.0} % CA"],
        ["Excédent Brut d'Exploitation (EBE)", _eur(sig["ebe"]), f"Marge EBE : {sig['taux_marge_ebe']} %"],
        ["Dotations aux amortissements & provisions (681)", _eur(cr["dotations_amortissements"]), "—"],
        ["Résultat d'Exploitation", _eur(cr["resultat_exploitation"]), "—"],
        ["Résultat Financier (76 - 66)", _eur(cr["resultat_financier"]), f"Prod. {_eur0(cr['produits_financiers'])} / Ch. {_eur0(cr['charges_financieres'])}"],
        ["Résultat Courant Avant Impôts", _eur(cr["resultat_courant_avant_impots"]), "—"],
        ["Résultat Exceptionnel (77 - 67)", _eur(cr["resultat_exceptionnel"]), "—"],
        ["Impôt sur les bénéfices (69)", _eur(cr["impot_sur_benefices"]), "—"],
        ["RÉSULTAT NET COMPTABLE", _eur(cr["resultat_net"]), f"CAF estimée : {_eur(sig['caf'])}"],
    ]
    sig_tbl = Table(sig_rows, colWidths=[96 * mm, 38 * mm, 46 * mm], repeatRows=1)
    sig_st = _std_table_style(right_cols=[1])
    sig_st.add("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold")
    sig_st.add("BACKGROUND", (0, -1), (-1, -1), PISTACHE_BG)
    sig_tbl.setStyle(sig_st)
    story.append(sig_tbl)
    story.append(Spacer(1, 6 * mm))

    # =========================================================================
    # SECTION 2 : SYNTHÈSE DES CYCLES & SEUIL DE SIGNIFICATION
    # =========================================================================
    story.append(Paragraph(f"2. SYNTHÈSE DES CYCLES DE RÉVISION ({cycle_range}) & SEUIL DE SIGNIFICATION", h1_st))
    story.append(
        Paragraph(
            f"Seuil de signification retenu : <b>{_eur0(effective_mat)}</b> "
            f"(plancher fixe {_eur0(mat_fixed)} / {mat_pct:.1f} % du CA HT). "
            f"{sig_accounts_count} compte(s) atteignent ou dépassent ce seuil.",
            sub_st,
        )
    )
    summary_rows = [["Cycle", "Intitulé", "Statut", "Comptes", "Diligences", "Solde N", "Solde N-1", "Var. €"]]
    for c in cycles:
        total_n = round(sum(float(ls.get("solde_n", ls.get("solde_net", 0.0))) for ls in c.get("lead_sheet", [])), 2)
        total_n1 = round(sum(float(ls.get("solde_n1", 0.0)) for ls in c.get("lead_sheet", [])), 2)
        var_e = round(total_n - total_n1, 2)
        summary_rows.append([
            c.get("cycle_code", ""),
            Paragraph(_esc(c.get("label") or c.get("cycle_label") or ""), cell_st),
            c.get("status", "A_REVISER"),
            f"{c.get('reviewed_accounts_count', 0)}/{len(c.get('lead_sheet', []))}",
            f"{c.get('guide_completed_count', 0)}/{c.get('guide_total_count', 0)}",
            _eur(total_n),
            _eur(total_n1),
            _eur(var_e),
        ])
    sum_tbl = Table(summary_rows, colWidths=[12 * mm, 52 * mm, 22 * mm, 16 * mm, 18 * mm, 21 * mm, 20 * mm, 19 * mm], repeatRows=1)
    sum_tbl.setStyle(_std_table_style(right_cols=[3, 4, 5, 6, 7]))
    story.append(sum_tbl)
    story.append(PageBreak())

    # =========================================================================
    # SECTION 3 : FEUILLES MAÎTRESSES & PROGRAMMES DE TRAVAIL NEP PAR CYCLE
    # =========================================================================
    story.append(Paragraph(f"3. FEUILLES MAÎTRESSES N / N-1 & PROGRAMMES DE TRAVAIL NEP ({cycle_range})", h1_st))
    for c in cycles:
        c_lbl = str(c.get("label") or c.get("cycle_label") or "")
        c_status = str(c.get("status", "A_REVISER"))
        lead = c.get("lead_sheet", [])
        guide = c.get("guide_items", [])

        header_block = [
            Paragraph(
                f"<b>{_esc(c_lbl)}</b> — Statut : <b>{_esc(c_status)}</b> • "
                f"Comptes révisés : {c.get('reviewed_accounts_count', 0)}/{len(lead)} • "
                f"Programme NEP : {c.get('guide_completed_count', 0)}/{len(guide)}",
                h2_st,
            )
        ]
        if (c.get("reviewer_comment") or "").strip():
            header_block.append(Paragraph(f"<b>Conclusion réviseur :</b> {_esc(c.get('reviewer_comment'))}", body_st))
        if (c.get("client_question") or "").strip():
            ans = (c.get("client_answer") or "").strip() or "En attente de réponse"
            header_block.append(Paragraph(f"<b>Question client :</b> {_esc(c.get('client_question'))} — <i>Réponse : {_esc(ans)}</i>", body_st))
        header_block.append(Spacer(1, 2 * mm))
        story.append(KeepTogether(header_block))

        if lead:
            ls_rows = [["Compte", "Libellé", "Solde N", "Solde N-1", "Var. €", "Var. %", "Point.", "Statut"]]
            for r in lead:
                sn = float(r.get("solde_n", 0.0))
                sn1 = float(r.get("solde_n1", 0.0))
                ve = float(r.get("variation_eur", round(sn - sn1, 2)))
                vp = r.get("variation_pct", 0.0)
                is_sig = abs(sn) >= effective_mat
                acc_txt = f"{r.get('account_num', '')}{' *' if is_sig else ''}"
                ls_rows.append([
                    Paragraph(_esc(acc_txt), cell_bold_st if is_sig else cell_st),
                    Paragraph(_esc(str(r.get("account_label", ""))[:46]), cell_st),
                    _eur(sn),
                    _eur(sn1),
                    _eur(ve),
                    f"{vp} %" if vp is not None else "—",
                    f"{r.get('lines_pointed', 0)}/{r.get('lines_total', 0)}",
                    str(r.get("revision_status", "A_REVISER")),
                ])
            ls_tbl = Table(ls_rows, colWidths=[18 * mm, 52 * mm, 23 * mm, 22 * mm, 21 * mm, 13 * mm, 13 * mm, 18 * mm], repeatRows=1)
            ls_tbl.setStyle(_std_table_style(right_cols=[2, 3, 4, 5, 6]))
            story.append(ls_tbl)
            story.append(Paragraph("<i>* Compte significatif (|solde N| ≥ seuil de signification).</i>", sub_st))
        else:
            story.append(Paragraph("Aucun compte mouvementé sur ce cycle.", sub_st))

        if guide:
            g_rows = [["Point", "Diligence / Contrôle NEP", "Réf. OEC", "Réponse", "Commentaire réviseur"]]
            for g in guide:
                g_rows.append([
                    _esc(g.get("code", "")),
                    Paragraph(_esc(g.get("question", "")), cell_st),
                    Paragraph(_esc(g.get("reference", "")), cell_st),
                    _esc(g.get("answer", "NON_TRAITE")),
                    Paragraph(_esc(g.get("comment", "") or "—"), cell_st),
                ])
            g_tbl = Table(g_rows, colWidths=[13 * mm, 76 * mm, 30 * mm, 18 * mm, 43 * mm], repeatRows=1)
            g_tbl.setStyle(_std_table_style(header_bg=FOREST_MED))
            story.append(g_tbl)
        story.append(Spacer(1, 4 * mm))

    story.append(PageBreak())

    # =========================================================================
    # SECTION 4 : FEUILLE DE TRAVAIL TVA & PÉRIODES VERROUILLÉES
    # =========================================================================
    story.append(Paragraph("4. FEUILLE DE TRAVAIL TVA (MULTI-TAUX, COMPTES 445* & VERROUILLAGE)", h1_st))
    tva_status = str(cadrage_tva.get("status_collectee", "OK"))
    story.append(
        Paragraph(
            f"CA HT base classe 7 : <b>{_eur(cadrage_tva.get('ca_ht_70', 0.0))}</b> • "
            f"TVA théorique : <b>{_eur(cadrage_tva.get('tva_theorique_total', 0.0))}</b> • "
            f"TVA collectée (hors OD CA3) : <b>{_eur(cadrage_tva.get('tva_collectee_total', 0.0))}</b> • "
            f"Écart cadrage : <b>{_eur(cadrage_tva.get('ecart_collectee', 0.0))}</b> ({_esc(tva_status)}).",
            sub_st,
        )
    )
    by_rate = cadrage_tva.get("by_rate", [])
    if by_rate:
        rate_rows = [["Taux TVA", "Intitulé", "Base HT (€)", "TVA Théorique (€)", "Nb comptes"]]
        for br in by_rate:
            rate_rows.append([
                f"{float(br.get('rate', 0.0)):g} %",
                Paragraph(_esc(br.get("label", "")), cell_st),
                _eur(br.get("base_ht", 0.0)),
                _eur(br.get("tva_theorique", 0.0)),
                str(br.get("accounts_count", 0)),
            ])
        r_tbl = Table(rate_rows, colWidths=[22 * mm, 76 * mm, 32 * mm, 32 * mm, 18 * mm], repeatRows=1)
        r_tbl.setStyle(_std_table_style(right_cols=[2, 3, 4]))
        story.append(r_tbl)
        story.append(Spacer(1, 3 * mm))

    all_tva_accs = (cadrage_tva.get("collected_accounts", []) or []) + (cadrage_tva.get("deductible_accounts", []) or [])
    if all_tva_accs:
        acc_tva_rows = [["Compte", "Libellé", "Catégorie", "Cumul hors CA3 (€)", "Reste à liquider (€)"]]
        for ta in all_tva_accs:
            acc_tva_rows.append([
                _esc(ta.get("account_num", "")),
                Paragraph(_esc(ta.get("account_label", "")), cell_st),
                _esc(ta.get("category", "")),
                _eur(ta.get("cumul_exercice", 0.0)),
                _eur(ta.get("solde_restant", 0.0)),
            ])
        at_tbl = Table(acc_tva_rows, colWidths=[22 * mm, 66 * mm, 30 * mm, 31 * mm, 31 * mm], repeatRows=1)
        at_tbl.setStyle(_std_table_style(right_cols=[3, 4], header_bg=FOREST_MED))
        story.append(at_tbl)
        story.append(Spacer(1, 3 * mm))

    story.append(
        Paragraph(
            f"Liquidation CA3 : À décaisser <b>{_eur(cadrage_tva.get('tva_a_decaisser_ca3', 0.0))}</b> "
            f"(arrondi DGFiP : {cadrage_tva.get('tva_a_decaisser_arrondie_euro', 0)} €) • "
            f"Crédit TVA <b>{_eur(cadrage_tva.get('credit_tva_ca3', 0.0))}</b> • "
            f"Déjà déclaré 44551 : <b>{_eur(cadrage_tva.get('tva_declaree_44551', 0.0))}</b> • "
            f"Périodes TVA verrouillées : <b>{len(tva_locks)}</b>.",
            body_st,
        )
    )
    if tva_locks:
        lk_rows = [["Période", "Bornes", "Exigibilité", "TVA Collectée", "TVA Déductible", "TVA Nette", "Verrouillée par"]]
        for lk in tva_locks:
            lk_rows.append([
                _esc(lk.period_code),
                f"{_fmt_date(lk.start_date)} → {_fmt_date(lk.end_date)}",
                _esc(lk.exigibilite),
                _eur(lk.tva_collectee),
                _eur(lk.tva_deductible),
                _eur(lk.tva_nette),
                Paragraph(_esc(lk.locked_by), cell_st),
            ])
        lk_tbl = Table(lk_rows, colWidths=[16 * mm, 38 * mm, 24 * mm, 24 * mm, 24 * mm, 24 * mm, 30 * mm], repeatRows=1)
        lk_tbl.setStyle(_std_table_style(right_cols=[3, 4, 5]))
        story.append(Spacer(1, 2 * mm))
        story.append(lk_tbl)

    story.append(Spacer(1, 5 * mm))

    # =========================================================================
    # SECTION 5 : INVENTAIRE, CUT-OFF, STOCKS & CRÉANCES DOUTEUSES
    # =========================================================================
    story.append(Paragraph("5. INVENTAIRE, CUT-OFF (CCA / PCA / FNP / FAE), STOCKS & CRÉANCES DOUTEUSES", h1_st))
    inv_items = inv_data.get("items", [])
    if inv_items:
        inv_rows = [["Pièce", "Date", "Libellé", "Comptes", "Montant (€)", "Extourne N+1"]]
        for it in inv_items:
            ext_txt = f"{it['extourne_ecriture_num']} ({_fmt_date(it['extourne_date'])})" if it.get("extourne_ecriture_num") else "—"
            inv_rows.append([
                _esc(it.get("ecriture_num", "")),
                _fmt_date(it.get("ecriture_date")),
                Paragraph(_esc(it.get("label", "")), cell_st),
                Paragraph(_esc(", ".join(it.get("accounts") or [])), cell_st),
                _eur(it.get("amount", 0.0)),
                Paragraph(_esc(ext_txt), cell_st),
            ])
        inv_tbl = Table(inv_rows, colWidths=[25 * mm, 19 * mm, 58 * mm, 30 * mm, 22 * mm, 26 * mm], repeatRows=1)
        inv_tbl.setStyle(_std_table_style(right_cols=[4]))
        story.append(inv_tbl)
    else:
        story.append(Paragraph("Aucune OD d'inventaire, de cut-off ou de créance douteuse enregistrée sur l'exercice.", sub_st))

    reg_accs = [
        r for r in bal_n
        if str(r.get("account_num", "")).startswith(("486", "487", "408", "418", "416", "491", "31", "32", "33", "34", "35", "37", "39"))
        and abs(float(r.get("solde", 0.0))) >= 0.01
    ]
    if reg_accs:
        reg_rows = [["Compte", "Libellé", "Débit (€)", "Crédit (€)", "Solde Net (€)"]]
        for ra in reg_accs:
            reg_rows.append([
                _esc(ra["account_num"]),
                Paragraph(_esc(ra["account_label"]), cell_st),
                _eur(ra["debit"]),
                _eur(ra["credit"]),
                _eur(ra["solde"]),
            ])
        reg_tbl = Table(reg_rows, colWidths=[22 * mm, 80 * mm, 26 * mm, 26 * mm, 26 * mm], repeatRows=1)
        reg_tbl.setStyle(_std_table_style(right_cols=[2, 3, 4], header_bg=FOREST_MED))
        story.append(Spacer(1, 2.5 * mm))
        story.append(reg_tbl)

    aged_props = doubtful_data.get("proposals", [])
    if aged_props:
        story.append(Spacer(1, 3 * mm))
        story.append(
            Paragraph(
                f"Factures clients non soldées > 1 an ({len(aged_props)} créance(s) — Base HT CGI art. 39-1-5°) :",
                h2_st,
            )
        )
        dp_rows = [["Pièce", "Date", "Âge", "Client / Auxiliaire", "Reste TTC", "Base HT", "Taux", "Dotation HT"]]
        for dp in aged_props[:40]:
            dp_rows.append([
                Paragraph(_esc(dp.get("piece_ref", "")), cell_st),
                _fmt_date(dp.get("invoice_date")),
                f"{dp.get('age_days', 0)} j",
                Paragraph(_esc(dp.get("client_name", "")), cell_st),
                _eur(dp.get("remaining_ttc", 0.0)),
                _eur(dp.get("remaining_ht", 0.0)),
                f"{float(dp.get('recommended_pct', 0.0)):.0f} %",
                _eur(dp.get("additional_provision_ht", 0.0)),
            ])
        dp_tbl = Table(
            dp_rows,
            colWidths=[24 * mm, 19 * mm, 13 * mm, 44 * mm, 22 * mm, 22 * mm, 13 * mm, 23 * mm],
            repeatRows=1,
        )
        dp_tbl.setStyle(_std_table_style(right_cols=[2, 4, 5, 6, 7], header_bg=FOREST_MED))
        story.append(dp_tbl)

    cutoff_actionable = [p for p in cutoff_proposals_data.get("proposals", []) if p.get("actionable")]
    if cutoff_actionable:
        story.append(Spacer(1, 3 * mm))
        story.append(
            Paragraph(
                f"Propositions de Cut-Off détectées à régulariser ({len(cutoff_actionable)} écriture(s) — PCG art. 512-4) :",
                h2_st,
            )
        )
        cp_rows = [["Type", "Compte", "Pièce", "Libellé / Motif", "Base HT", "Montant HT"]]
        for cp in cutoff_actionable[:40]:
            lbl_motif = f"{cp.get('label', '')} ({cp.get('reason', '')})"
            cp_rows.append([
                _esc(cp.get("cutoff_type", "")),
                _esc(cp.get("base_account", "")),
                Paragraph(_esc(cp.get("piece_ref", "")), cell_st),
                Paragraph(_esc(lbl_motif), cell_st),
                _eur(cp.get("total_amount_ht", 0.0)),
                _eur(cp.get("cutoff_ht", 0.0)),
            ])
        cp_tbl = Table(
            cp_rows,
            colWidths=[14 * mm, 20 * mm, 26 * mm, 76 * mm, 22 * mm, 22 * mm],
            repeatRows=1,
        )
        cp_tbl.setStyle(_std_table_style(right_cols=[4, 5], header_bg=FOREST_MED))
        story.append(cp_tbl)

    story.append(Spacer(1, 5 * mm))

    # =========================================================================
    # SECTION 6 : CONTRÔLES ANNEXES (TRÉSORERIE, IMMOBILISATIONS, EMPRUNTS & CB)
    # =========================================================================
    story.append(Paragraph("6. CONTRÔLES ANNEXES — TRÉSORERIE, IMMOBILISATIONS, EMPRUNTS & CRÉDIT-BAIL", h1_st))
    story.append(
        Paragraph(
            f"Rapprochement bancaire : <b>{bank_total - len(bank_unrec_rows)}/{bank_total}</b> mouvement(s) rapproché(s) • "
            f"<b>{len(bank_unrec_rows)}</b> mouvement(s) en attente ({_eur(bank_unrec_amt)}).",
            body_st,
        )
    )
    if assets:
        ast_rows = [["Immobilisation", "Compte", "Acq.", "Brut (€)", "Durée", "Dotation N (€)", "Cumul (€)", "VNC (€)"]]
        for a in assets:
            sc = compute_asset_schedule(a, fy)
            ast_rows.append([
                Paragraph(_esc(sc["name"]), cell_st),
                _esc(sc["asset_account"]),
                _fmt_date(a.acquisition_date),
                _eur(sc["acquisition_value"]),
                f"{sc['useful_life_years']} a",
                _eur(sc["fy_depreciation"]),
                _eur(sc["cumulative_depreciation"]),
                _eur(sc["net_book_value_vnc"]),
            ])
        ast_tbl = Table(ast_rows, colWidths=[46 * mm, 18 * mm, 19 * mm, 22 * mm, 13 * mm, 21 * mm, 21 * mm, 20 * mm], repeatRows=1)
        ast_tbl.setStyle(_std_table_style(right_cols=[3, 4, 5, 6, 7]))
        story.append(Spacer(1, 2.5 * mm))
        story.append(ast_tbl)
    else:
        story.append(Paragraph("Aucune immobilisation active enregistrée dans le module Immobilisations.", sub_st))

    if loans or leasings:
        fin_rows = [["Type / Contrat", "Organisme", "Compte", "Début / Durée", "Montant / Loyer", "Taux"]]
        for ln in loans:
            fin_rows.append([
                Paragraph(f"Emprunt — {_esc(ln.name)}", cell_st),
                Paragraph(_esc(ln.lender), cell_st),
                _esc(ln.account_loan),
                f"{_fmt_date(ln.start_date)} ({ln.duration_months}m)",
                _eur(ln.principal),
                f"{float(ln.annual_rate or 0.0):.2f} %",
            ])
        for cb in leasings:
            fin_rows.append([
                Paragraph(f"Crédit-bail — {_esc(cb.name)}", cell_st),
                Paragraph(_esc(cb.lessor), cell_st),
                _esc(cb.account_num),
                f"{_fmt_date(cb.start_date)} ({cb.duration_months}m)",
                f"{_eur(cb.monthly_rent_ht)}/m",
                _esc(cb.contract_type),
            ])
        fin_tbl = Table(fin_rows, colWidths=[48 * mm, 36 * mm, 18 * mm, 32 * mm, 28 * mm, 18 * mm], repeatRows=1)
        fin_tbl.setStyle(_std_table_style(right_cols=[4, 5], header_bg=FOREST_MED))
        story.append(Spacer(1, 2.5 * mm))
        story.append(fin_tbl)

    story.append(PageBreak())

    # =========================================================================
    # SECTION 7 : CENTRE D'ANOMALIES, NOTES DE RÉVISION & QUESTIONS CLIENT
    # =========================================================================
    story.append(Paragraph("7. CENTRE D'ANOMALIES, NOTES DE RÉVISION & QUESTIONS CLIENT", h1_st))
    anom_items = anomalies_data.get("items", [])
    story.append(
        Paragraph(
            f"Synthèse des contrôles automatiques : <b>{anomalies_data.get('blocking_count', 0)}</b> point(s) bloquant(s) • "
            f"<b>{anomalies_data.get('warning_count', 0)}</b> alerte(s).",
            sub_st,
        )
    )
    if anom_items:
        an_rows = [["Gravité", "Catégorie", "Titre & Détail du contrôle", "Impact (€)"]]
        for it in anom_items:
            sev = "BLOQUANT" if it.get("severity") == "BLOCKING" else "ALERTE"
            an_rows.append([
                Paragraph(f"<b>{sev}</b>", cell_bold_st if sev == "BLOQUANT" else cell_st),
                _esc(it.get("category", "")),
                Paragraph(f"<b>{_esc(it.get('title', ''))}</b><br/>{_esc(it.get('detail', ''))}", cell_st),
                _eur(it.get("amount", 0.0)),
            ])
        an_tbl = Table(an_rows, colWidths=[22 * mm, 24 * mm, 110 * mm, 24 * mm], repeatRows=1)
        an_st = _std_table_style(right_cols=[3])
        for idx, it in enumerate(anom_items, start=1):
            if it.get("severity") == "BLOCKING":
                an_st.add("BACKGROUND", (0, idx), (0, idx), ERR_BG)
                an_st.add("TEXTCOLOR", (0, idx), (0, idx), ERR_TXT)
            else:
                an_st.add("BACKGROUND", (0, idx), (0, idx), WARN_BG)
                an_st.add("TEXTCOLOR", (0, idx), (0, idx), WARN_TXT)
        an_tbl.setStyle(an_st)
        story.append(an_tbl)
    else:
        story.append(Paragraph("Aucune anomalie bloquante ou alerte active détectée.", body_st))

    story.append(Spacer(1, 5 * mm))
    story.append(Paragraph("Notes de révision & Questions en suspens (par compte)", h2_st))
    if notes_states:
        ns_rows = [["Compte", "Statut", "Note réviseur", "Question client & Réponse"]]
        for ns in notes_states:
            q_txt = (ns.client_question or "").strip() or "—"
            a_txt = (ns.client_answer or "").strip()
            qa_block = f"Q : {_esc(q_txt)}" + (f"<br/>R : {_esc(a_txt)}" if a_txt else "")
            ns_rows.append([
                _esc(ns.account_num),
                _esc(ns.status),
                Paragraph(_esc((ns.note or "").strip() or "—"), cell_st),
                Paragraph(qa_block, cell_st),
            ])
        ns_tbl = Table(ns_rows, colWidths=[28 * mm, 22 * mm, 64 * mm, 66 * mm], repeatRows=1)
        ns_tbl.setStyle(_std_table_style(header_bg=FOREST_MED))
        story.append(ns_tbl)
    else:
        story.append(Paragraph("Aucune note ou question client par compte consignée sur cet exercice.", sub_st))

    story.append(Spacer(1, 6 * mm))

    # =========================================================================
    # SECTION 8 : PISTE D'AUDIT FIABLE (PAF), GED & VISA DE SUPERVISION
    # =========================================================================
    story.append(Paragraph("8. PISTE D'AUDIT FIABLE (PAF), GED & VISA DE SUPERVISION (NP 2300)", h1_st))
    last_block = paf_blocks[-1] if paf_blocks else None
    paf_rows = [
        ["Contrôle d'intégrité & conformité", "Constat chiffré", "Observation"],
        ["Validation des écritures comptables", f"{entries_valid} / {entries_total} validée(s)", f"{max(0, entries_total - entries_valid)} écriture(s) en brouillard"],
        ["Pièces justificatives archivées (GED)", f"{ged_count} document(s)", "Conservation numérique intégrée"],
        ["Chaîne de scellement cryptographique PAF", f"{len(paf_blocks)} bloc(s) SHA-256", f"Dernier bloc : {_fmt_date(last_block.timestamp) if last_block else '—'} • {_esc((last_block.block_hash or '')[:24] + '...') if last_block else '—'}"],
    ]
    paf_tbl = Table(paf_rows, colWidths=[66 * mm, 44 * mm, 70 * mm], repeatRows=1)
    paf_tbl.setStyle(_std_table_style())
    story.append(paf_tbl)
    story.append(Spacer(1, 5 * mm))

    visa_rows = [
        [Paragraph("<b>VISA DE RÉVISION & SUPERVISION DU DOSSIER</b>", cell_bold_st), "", ""],
        [
            Paragraph("<b>Préparateur / Collaborateur</b><br/><br/>Nom : ________________________<br/>Date : ____ / ____ / ________<br/>Signature :", cell_st),
            Paragraph("<b>Chef de Mission / Révision</b><br/><br/>Nom : ________________________<br/>Date : ____ / ____ / ________<br/>Signature :", cell_st),
            Paragraph(
                f"<b>Expert-Comptable Signataire</b><br/><br/>Nom : {_esc(cab['ec_name'])}<br/>"
                "Avis : [ ] Favorable  [ ] Avec réserves<br/>Signature :",
                cell_st,
            ),
        ],
    ]
    visa_tbl = Table(visa_rows, colWidths=[60 * mm, 60 * mm, 60 * mm])
    visa_tbl.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)),
        ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_BG),
        ("GRID", (0, 0), (-1, -1), 0.45, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(KeepTogether([visa_tbl]))

    header_left = f"{company.name} (SIREN {company.siren}) — Exercice {fy.millesime}"
    footer_left = f"{cab['cabinet_name']} • SIRET {cab['cabinet_siret']} • Édité le {datetime.now().strftime('%d/%m/%Y à %H:%M')}"
    doc.build(story, canvasmaker=_make_numbered_canvas(header_left, footer_left))
    return buf.getvalue()
