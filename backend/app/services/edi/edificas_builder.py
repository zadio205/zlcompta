"""
Moteur de génération EDIFACT / EDIFICAS 2027 (`EdificasBuilderService`)
conforme aux cahiers des charges officiels DGFiP / EDIFICAS :
- EDI-TVA 2027 Volume V v26.00 (ET27V05, 01/12/2026) & Formulaire 3310-CA3 2027 V4 (02/12/2026) / 3517-S-CA12 V4 / T-IDENTIF
- EDI-TDFC 2027 (3e épreuve 12/2026) : 2065, 2050-2059, 2033-A/G, 2035, 2072
- Syntaxe stricte ISO 9735 version 3 :
  * Jeu de caractères UNOL:3 (ISO-8859-15 / Latin-9)
  * Chaîne de service obligatoire : UNA:+,? ' (marque décimale = virgule ',')
  * Enveloppes : UNB ... UNG+INFENT ... UNH+...+INFENT:D:00B:UN:TD2701 ... UNT ... UNE ... UNZ
  * Cartouche logiciel & attestation EDIFICAS obligatoire : RFF+AUM, RFF+AUN, RFF+AUO
  * Groupe 4 officiel : SEQ++<n>' + IND++<FORM_10><OCC_10><PEDI_2><SEG_3>' + segment valeur (MOA+ZZZ / CCI+CAV / NAD+ZZZ / DTM+ZZZ / FII+OR / RFF+ZZZ / FTX+ZZZ)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...millesimes import get_millesime
from ...models import Company, EdiConfiguration, EdiSoftwareProfile, FiscalYear
from ..liasse import LiasseBuilderService
from ..revision import _round_euro_half_up, compute_detailed_tva_cadrage
from .validator import EdiValidatorService


def _resolve_tva_2027_spec_path() -> Path:
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "data" / "edi" / "edificas_tva_2027.json",
        Path(os.getenv("ZLCOMPTA_BUNDLED_DATA_DIR", "")) / "edi" / "edificas_tva_2027.json",
        Path(__file__).resolve().parents[3] / "data" / "edi" / "edificas_tva_2027.json",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return candidates[-1]


_TVA_2027_SPEC_PATH = _resolve_tva_2027_spec_path()


def load_edificas_tva_2027_spec() -> dict:
    if _TVA_2027_SPEC_PATH.exists():
        return json.loads(_TVA_2027_SPEC_PATH.read_text(encoding="utf-8"))
    return {}


def _edifact_escape(val: Any, max_len: int = 70) -> str:
    """Échappe les caractères de service EDIFACT (`?`, `+`, `:`, `'`) selon ISO 9735 / UNOL."""
    s = str(val or "").replace("\r", " ").replace("\n", " ").strip()
    # Assurer la compatibilité ISO-8859-15 (remplacer caractères hors Latin-9 tels que ’ ou —)
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u2014", "-").replace("\u2013", "-").replace("\u2022", "-")
    s = s.encode("iso-8859-15", errors="replace").decode("iso-8859-15")
    s = s.replace("?", "??").replace("+", "?+").replace(":", "?:").replace("'", "?'")
    return s[:max_len]


def _digits_only(raw: Optional[str]) -> str:
    return re.sub(r"\D", "", str(raw or ""))


def _format_form_10(form_code: str) -> str:
    """Normalise un nom d'imprimé EDIFICAS sur exactement 10 caractères (cadré à gauche, complété d'espaces)."""
    clean = re.sub(r"-SD$", "", str(form_code or "").strip().upper())
    clean = clean.replace(" ", "").replace("-", "")
    if form_code.upper().startswith("T-IDENTIF"):
        clean = "T-IDENTIF"
    elif form_code.upper().startswith("F-IDENTIF"):
        clean = "F-IDENTIF"
    elif form_code.upper().startswith("P-IDENTIF"):
        clean = "P-IDENTIF"
    return clean[:10].ljust(10)


def _format_ind_key(form_code: str, pedi_code: str, seg_type: str, occurrence: int = 0) -> str:
    """Construit la clé IND officielle : <FORM_10><OCC_10><PEDI_2><SEG_3> (25 caractères)."""
    f10 = _format_form_10(form_code)
    occ10 = f"{max(0, int(occurrence)):010d}"
    p2 = re.sub(r"[^A-Z0-9]", "", str(pedi_code or "ZZ").upper())[:2].ljust(2, "0")
    s3 = re.sub(r"[^A-Z]", "", str(seg_type or "MOA").upper())[:3].ljust(3, "A")
    return f"{f10}{occ10}{p2}{s3}"


def _fmt_edifact_amount(val: float, integer_only: bool = True) -> str:
    """Formate un montant avec la marque décimale officielle EDIFICAS (virgule `,`), ou entier arrondi à l'euro."""
    if integer_only:
        return str(int(round(float(val or 0.0))))
    return f"{float(val or 0.0):.2f}".replace(".", ",")


def _resolve_software_profile(db: Session, company_id: int) -> dict:
    prof = (
        db.query(EdiSoftwareProfile)
        .filter(EdiSoftwareProfile.company_id == company_id)
        .first()
    )
    if not prof:
        prof = (
            db.query(EdiSoftwareProfile)
            .filter(EdiSoftwareProfile.company_id.is_(None))
            .first()
        )
    if not prof:
        return {
            "editor_name": "ZLCOMPTA SAS",
            "software_name": "ZLCompta",
            "software_version": "300",
            "software_revision": "01",
            "attestation_tdfc": "EN-COURS-TDFC-2027",
            "attestation_tva": "EN-COURS-TVA-2027",
            "test_indicator": True,
        }
    return {
        "editor_name": prof.editor_name or "ZLCOMPTA SAS",
        "software_name": prof.software_name or "ZLCompta",
        "software_version": prof.software_version or "300",
        "software_revision": prof.software_revision or "01",
        "attestation_tdfc": prof.attestation_tdfc or "EN-COURS-TDFC-2027",
        "attestation_tva": prof.attestation_tva or "EN-COURS-TVA-2027",
        "test_indicator": bool(prof.test_indicator),
    }


def _split_edifact_segments(content: str) -> List[str]:
    """Découpe un interchange EDIFACT en segments en respectant le caractère d'échappement `?`."""
    raw = content.replace("\r", "").replace("\n", "")
    if raw.startswith("UNA"):
        raw = raw[9:]
    segments: List[str] = []
    buf: List[str] = []
    escaped = False
    for ch in raw:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "?":
            buf.append(ch)
            escaped = True
        elif ch == "'":
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
        else:
            buf.append(ch)
    return segments


def validate_edifact_syntax(content: str) -> dict:
    """Contrôleur syntaxique ISO-9735 / EDIFICAS 2027 (UNA, UNOL:3, UNB/UNZ, UNG/UNE, UNH/UNT, RFF+AUM/AUN/AUO)."""
    errors: List[str] = []
    warnings: List[str] = []

    if not content.startswith("UNA:+,? '"):
        errors.append("Chaîne de service UNA:+,? ' absente ou non conforme (virgule décimale obligatoire).")

    try:
        content.encode("iso-8859-15")
    except UnicodeEncodeError as exc:
        errors.append(f"Caractère non compatible ISO-8859-15 (UNOL:3) : {exc}")

    segs = _split_edifact_segments(content)
    if not segs:
        return {"valid": False, "errors": ["Interchange vide."], "warnings": [], "segment_count": 0}

    unb = segs[0]
    unz = segs[-1]
    if not unb.startswith("UNB+UNOL:3+"):
        errors.append("Segment UNB doit utiliser le jeu de caractères UNOL:3 (ISO-8859-15).")
    if not unz.startswith("UNZ+"):
        errors.append("Segment de fin d'interchange UNZ manquant.")

    unb_parts = unb.split("+")
    unz_parts = unz.split("+")
    unb_ref = unb_parts[5] if len(unb_parts) > 5 else ""
    unz_ref = unz_parts[2] if len(unz_parts) > 2 else ""
    if unb_ref and unz_ref and unb_ref != unz_ref:
        errors.append(f"Référence d'interchange incohérente : UNB={unb_ref} vs UNZ={unz_ref}.")

    ung_indices = [i for i, s in enumerate(segs) if s.startswith("UNG+")]
    une_indices = [i for i, s in enumerate(segs) if s.startswith("UNE+")]
    if len(ung_indices) != len(une_indices) or len(ung_indices) == 0:
        errors.append(f"Enveloppes UNG/UNE incohérentes ({len(ung_indices)} UNG vs {len(une_indices)} UNE).")
    else:
        if len(unz_parts) > 1 and unz_parts[1].isdigit() and int(unz_parts[1]) != len(ung_indices):
            errors.append(f"Compteur UNZ ({unz_parts[1]}) != nombre de groupes UNG ({len(ung_indices)}).")

    unh_indices = [i for i, s in enumerate(segs) if s.startswith("UNH+")]
    unt_indices = [i for i, s in enumerate(segs) if s.startswith("UNT+")]
    if len(unh_indices) != len(unt_indices) or len(unh_indices) == 0:
        errors.append("Couples UNH/UNT manquants ou déséquilibrés.")
    else:
        for start_i, end_i in zip(unh_indices, unt_indices):
            expected_cnt = end_i - start_i + 1
            unt_parts = segs[end_i].split("+")
            unh_parts = segs[start_i].split("+")
            actual_cnt = int(unt_parts[1]) if len(unt_parts) > 1 and unt_parts[1].isdigit() else -1
            if actual_cnt != expected_cnt:
                errors.append(f"Compteur UNT incorrect : annoncé {actual_cnt}, réel {expected_cnt}.")
            if len(unh_parts) > 1 and len(unt_parts) > 2 and unh_parts[1] != unt_parts[2]:
                errors.append(f"Référence message UNH ({unh_parts[1]}) != UNT ({unt_parts[2]}).")

    has_aum = any(s.startswith("RFF+AUM:") for s in segs)
    has_aun = any(s.startswith("RFF+AUN:") for s in segs)
    has_auo = any(s.startswith("RFF+AUO:") for s in segs)
    if not (has_aum and has_aun and has_auo):
        errors.append("Cartouche logiciel EDIFICAS incomplet (RFF+AUM, RFF+AUN et RFF+AUO obligatoires).")

    if any("EN-COURS-" in s for s in segs if s.startswith("RFF+AUO:")):
        warnings.append("Numéro d'attestation EDIFICAS provisoire (EN-COURS) : renseignez le n° officiel dans la configuration EDI après homologation.")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "segment_count": len(segs) + 1,  # + UNA
        "groups_count": len(ung_indices),
        "messages_count": len(unh_indices),
        "encoding": "ISO-8859-15 (UNOL:3)",
    }


class EdificasBuilderService:
    """Construit des fichiers `.edi` normés EDIFACT/EDIFICAS 2027 (UNOL:3 / INFENT TD2701) pour EDI-TDFC et EDI-TVA."""

    def __init__(self) -> None:
        self._liasse_builder = LiasseBuilderService()
        self._validator = EdiValidatorService()

    def _build_group_4_entry(
        self,
        seq_num: int,
        form_code: str,
        pedi_code: str,
        seg_type: str,
        value_segments: List[str],
        occurrence: int = 0,
    ) -> Tuple[int, List[str]]:
        ind_key = _format_ind_key(form_code, pedi_code, seg_type, occurrence)
        block = [
            f"SEQ++{seq_num}'",
            f"IND++{ind_key}'",
            *value_segments,
        ]
        return seq_num + 1, block

    def _build_identif_block(
        self,
        seq: int,
        identif_form: str,
        company: Company,
        period_start_ymd: str,
        period_end_ymd: str,
        rof: str,
        decl_ym: str,
        amount_due: float = 0.0,
    ) -> Tuple[int, List[str]]:
        """Construit le bloc officiel T-IDENTIF (TVA) ou F-IDENTIF (TDFC)."""
        out: List[str] = []
        siren = _digits_only(company.siren)
        denom = _edifact_escape(company.name, 35)
        lform = _edifact_escape(company.legal_form or "", 35)
        addr = _edifact_escape(company.address or "", 35)
        city = _edifact_escape(company.city or "", 35)
        cp = _edifact_escape(company.postal_code or "", 9)
        nad_val = f"NAD+ZZZ+{siren}:100:107++{denom}:{lform}+{addr}+{city}++{cp}+FR'"
        seq, blk = self._build_group_4_entry(seq, identif_form, "AA", "NAD", [nad_val])
        out.extend(blk)

        seq, blk = self._build_group_4_entry(seq, identif_form, "CA", "DTM", [f"DTM+ZZZ:{period_start_ymd}:102'"])
        out.extend(blk)
        seq, blk = self._build_group_4_entry(seq, identif_form, "CB", "DTM", [f"DTM+ZZZ:{period_end_ymd}:102'"])
        out.extend(blk)

        iban_clean = re.sub(r"\s+", "", str(company.iban or "")).upper()
        if iban_clean and len(iban_clean) >= 15:
            seq, blk = self._build_group_4_entry(seq, identif_form, "GA", "FII", [f"FII+OR+{_edifact_escape(iban_clean, 34)}'"])
            out.extend(blk)
            if amount_due > 0:
                seq, blk = self._build_group_4_entry(
                    seq, identif_form, "HA", "MOA", [f"MOA+ZZZ:{_fmt_edifact_amount(amount_due)}'"]
                )
                out.extend(blk)

        seq, blk = self._build_group_4_entry(seq, identif_form, "KD", "RFF", [f"RFF+ZZZ:{_edifact_escape(rof, 35)}'"])
        out.extend(blk)
        seq, blk = self._build_group_4_entry(seq, identif_form, "KF", "DTM", [f"DTM+ZZZ:{decl_ym}:610'"])
        out.extend(blk)
        return seq, out

    def _assemble_interchange(
        self,
        *,
        sender_siret: str,
        partner_id: str,
        agreement_id: str,
        group_code: str,
        interchange_ref: str,
        msg_segments: List[str],
        now: datetime,
        test_indicator: bool,
    ) -> Tuple[str, str]:
        """Assemble l'interchange complet (UNA + UNB + UNG...UNE + UNZ) et retourne (interchange, ung_block)."""
        # UNT inclut UNH et UNT lui-même
        unt_count = len(msg_segments) + 1
        full_msg = [*msg_segments, f"UNT+{unt_count}+00001'"]

        ung_block_list = [
            f"UNG+INFENT+{sender_siret}:5+{partner_id}:146+{now.strftime('%y%m%d')}:{now.strftime('%H%M')}+1+UN+D:00B:{group_code}'",
            *full_msg,
            "UNE+1+1'",
        ]
        ung_block = "\n".join(ung_block_list)

        test_suffix = "+1" if test_indicator else ""
        unb = (
            f"UNB+UNOL:3+{sender_siret}:5+{partner_id}:146+"
            f"{now.strftime('%y%m%d')}:{now.strftime('%H%M')}+{interchange_ref}+++++{agreement_id}{test_suffix}'"
        )
        envelope = [
            "UNA:+,? '",
            unb,
            *ung_block_list,
            f"UNZ+1+{interchange_ref}'",
        ]
        return "\n".join(envelope) + "\n", ung_block

    def build_tdfc_edi(
        self,
        db: Session,
        company_id: int,
        fiscal_year_id: int,
        config: Optional[EdiConfiguration] = None,
        selected_forms: Optional[List[str]] = None,
        millesime: Optional[int] = None,
        validate: bool = True,
    ) -> dict:
        validation_report = self._validator.validate_tdfc(
            db=db,
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            config=config,
            selected_forms=selected_forms,
            millesime=millesime,
        )
        if validate and not validation_report["is_valid"]:
            msgs = "; ".join(f"[{e['code']}] {e['label']}" for e in validation_report["blocking_errors"])
            raise HTTPException(
                status_code=422,
                detail={
                    "message": f"Génération EDIFICAS TDFC bloquée — {len(validation_report['blocking_errors'])} erreur(s) bloquante(s) : {msgs}",
                    "validation_report": validation_report,
                },
            )

        pivot, _report, company, fy = self._liasse_builder.build_from_company_db(
            db=db,
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            millesime_override=millesime,
            selected_forms=selected_forms,
            strict=False,
        )

        # Enrichir le Réel Normal avec les annexes 2054-SD..2059-G-SD si elles font partie de la sélection
        extra_annexes: Dict[str, Dict[str, object]] = {}
        if pivot.regime == "REEL_NORMAL":
            rn_annex_codes = [
                "2054-SD", "2055-SD", "2056-SD", "2057-SD",
                "2058-B-SD", "2058-C-SD", "2059-A-SD", "2059-E-SD", "2059-F-SD", "2059-G-SD",
            ]
            wanted = set(selected_forms) if selected_forms else set(rn_annex_codes)
            needed = [c for c in rn_annex_codes if c in wanted and c not in pivot.forms]
            if needed:
                from ..plaquette_cerfa import _compute_form_data_map

                forms_data_map, _ = _compute_form_data_map(db, company, fy)
                for fc in needed:
                    fdata = forms_data_map.get(fc)
                    if not fdata:
                        continue
                    zmap: Dict[str, object] = {}
                    for r in fdata.get("rows", []):
                        rc = str(r.get("code", "")).strip()
                        if not rc:
                            continue
                        if isinstance(r.get("value"), (int, float)):
                            zmap[rc] = round(float(r["value"]), 2)
                        elif r.get("cols"):
                            zmap[rc] = str(r["cols"][0])
                    if zmap:
                        extra_annexes[fc] = zmap

        all_forms: Dict[str, Dict[str, object]] = {**pivot.forms, **extra_annexes}
        m_cfg = get_millesime(pivot.millesime)
        reg_by_code = {f["code"]: f for f in m_cfg.get("forms_registry", [])}
        sw = _resolve_software_profile(db, company_id)

        now = datetime.now(timezone.utc)
        interchange_ref = f"TDFC{pivot.millesime}{now.strftime('%m%d%H%M%S')}"
        sender_siret = _digits_only(config.sender_siret if config else "") or _digits_only(company.siret) or "00000000000000"
        partner_code = (config.partner if config else "JEDECLARE").upper()
        partner_id = "JEDECLARE" if partner_code == "JEDECLARE" else "NETDEC"
        partner_num = _edifact_escape((config.partner_number if config and config.partner_number else "9999998"), 35)
        rof = (
            (getattr(company, "rof_is", None) or (config.default_rof_tdfc if config else None) or pivot.declarant.rof or "IS1")
        ).strip()

        yy = str(pivot.millesime)[-2:]
        group_code = f"TD{yy}01"
        agreement_id = f"TDT-PED-IN-TD{yy}01"
        is_test = bool(sw["test_indicator"]) or (config is None or config.environment != "PRODUCTION")

        msg_segments: List[str] = [
            f"UNH+00001+INFENT:D:00B:UN:{group_code}'",
            f"BGM+DF:71:211+{interchange_ref}'",
            f"DTM+242:{now.strftime('%Y%m%d')}:102'",
            f"RFF+AUM:{_edifact_escape(sw['editor_name'], 35)}'",
            f"RFF+AUN:{_edifact_escape(sw['software_name'], 35)}::{_edifact_escape(sw['software_version'], 10)}:{_edifact_escape(sw['software_revision'], 10)}'",
            f"RFF+AUO:{_edifact_escape(sw['attestation_tdfc'], 35)}'",
            f"NAD+FR+{sender_siret}:100:107++{_edifact_escape('CABINET ZLCOMPTA', 35)}+{_edifact_escape(company.address or '', 35)}+{_edifact_escape(company.city or '', 35)}++{_edifact_escape(company.postal_code or '', 9)}+FR'",
            f"NAD+MS+{partner_num}:100:268++{_edifact_escape(partner_code, 35)}'",
            "NAD+MR+++DGI_EDI_TDFC'",
        ]

        seq = 1
        seq, id_segs = self._build_identif_block(
            seq=seq,
            identif_form="F-IDENTIF",
            company=company,
            period_start_ymd=pivot.period_start.strftime("%Y%m%d"),
            period_end_ymd=pivot.period_end.strftime("%Y%m%d"),
            rof=rof,
            decl_ym=pivot.period_end.strftime("%Y%m"),
        )
        msg_segments.extend(id_segs)

        for form_code, zones in all_forms.items():
            fmeta = reg_by_code.get(form_code, {})
            edifact_form = (fmeta.get("edifact_code") or form_code).strip()
            for zcode, zval in zones.items():
                if isinstance(zval, (int, float)):
                    amt = _fmt_edifact_amount(float(zval), integer_only=True)
                    seq, blk = self._build_group_4_entry(seq, edifact_form, str(zcode), "MOA", [f"MOA+ZZZ:{amt}'"])
                    msg_segments.extend(blk)
                else:
                    txt = _edifact_escape(str(zval), 70)
                    if txt:
                        seq, blk = self._build_group_4_entry(seq, edifact_form, str(zcode), "FTX", [f"FTX+ZZZ+++{txt}'"])
                        msg_segments.extend(blk)

        edi_content, ung_block = self._assemble_interchange(
            sender_siret=sender_siret,
            partner_id=partner_id,
            agreement_id=agreement_id,
            group_code=group_code,
            interchange_ref=interchange_ref,
            msg_segments=msg_segments,
            now=now,
            test_indicator=is_test,
        )
        syntax_check = validate_edifact_syntax(edi_content)
        edi_bytes = edi_content.encode("iso-8859-15", errors="replace")
        edi_sha256 = hashlib.sha256(edi_bytes).hexdigest()
        filename = f"TDFC_{_digits_only(company.siren)}_{pivot.millesime}_{now.strftime('%Y%m%d_%H%M%S')}.edi"

        forms_included = list(all_forms.keys())
        summary_str = ", ".join(forms_included[:4])
        if len(forms_included) > 4:
            summary_str += f" (+{len(forms_included) - 4})"

        return {
            "flow_type": "TDFC",
            "filename": filename,
            "content": edi_content,
            "ung_block": ung_block,
            "encoding": "iso-8859-15",
            "protocol": f"EDIFICAS UNOL:3 / {agreement_id} / INFENT:{group_code}",
            "syntax_check": syntax_check,
            "sha256": edi_sha256,
            "interchange_ref": interchange_ref,
            "segment_count": syntax_check["segment_count"],
            "millesime": pivot.millesime,
            "form_type": pivot.form_type,
            "forms_included": forms_included,
            "form_code_summary": summary_str[:60],
            "period_label": f"{pivot.period_start.isoformat()} -> {pivot.period_end.isoformat()}",
            "validation_report": validation_report,
            "pivot": pivot.model_dump(mode="json"),
        }

    def build_tva_edi(
        self,
        db: Session,
        company_id: int,
        fiscal_year_id: int,
        config: Optional[EdiConfiguration] = None,
        period_label: Optional[str] = None,
        validate: bool = True,
    ) -> dict:
        validation_report = self._validator.validate_tva(
            db=db,
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            config=config,
            period_label=period_label,
        )
        if validate and not validation_report["is_valid"]:
            msgs = "; ".join(f"[{e['code']}] {e['label']}" for e in validation_report["blocking_errors"])
            raise HTTPException(
                status_code=422,
                detail={
                    "message": f"Génération EDIFICAS TVA bloquée — {len(validation_report['blocking_errors'])} erreur(s) bloquante(s) : {msgs}",
                    "validation_report": validation_report,
                },
            )

        company = db.query(Company).filter(Company.id == company_id).first()
        fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
            .first()
        )
        cadrage = compute_detailed_tva_cadrage(db, company_id, fiscal_year_id)
        by_rate = {float(r["rate"]): r for r in cadrage.get("by_rate", [])}
        postal = str(getattr(company, "postal_code", "") or "").strip()
        is_corse = postal.startswith("20")

        # Ventilation officielle PEDI 2027 (Métropole + DOM + Corse) avec arrondi DGFiP à l'euro entier
        rate_pedi_map: Dict[float, Tuple[str, str]] = {
            20.0: ("FP", "GP"),                                 # 08 : Taux normal 20 %
            13.0: ("NN", "NP"),                                 # TC : Corse 13 %
            10.0: ("BS", "CS") if is_corse else ("FR", "GR"),   # T3 / 9B : 10 %
            8.5: ("FM", "GM"),                                  # 10 : DOM normal 8,5 %
            5.5: ("FB", "GB"),                                  # 09 : Taux réduit 5,5 %
            2.1: ("BF", "MC") if is_corse else ("MF", "ME"),    # T4 / T6 : 2,1 %
            1.75: ("BQ", "CQ"),                                 # T1 : DOM 1,75 %
            1.05: ("BP", "CP"),                                 # T2 : DOM 1,05 %
            0.9: ("BE", "MA"),                                  # T5 : Corse 0,90 %
        }

        rate_moa_pairs: List[Tuple[str, float]] = []
        ca_imposable_int = 0
        sum_rate_taxes_int = 0
        for r_val in sorted(by_rate.keys(), reverse=True):
            if r_val <= 0:
                continue
            b_ht = float(by_rate[r_val].get("base_ht", 0.0))
            if abs(b_ht) < 0.01:
                continue
            base_int = _round_euro_half_up(b_ht)
            tax_int = _round_euro_half_up(b_ht * (r_val / 100.0))
            ca_imposable_int += base_int
            sum_rate_taxes_int += tax_int
            pedi_pair = rate_pedi_map.get(r_val)
            if pedi_pair:
                rate_moa_pairs.append((pedi_pair[0], float(base_int)))
                rate_moa_pairs.append((pedi_pair[1], float(tax_int)))

        # Opérations exonérées / non imposables à 0 % (DA Export E1, DC UE F2, DB Autres E2)
        zr = cadrage.get("zero_rate_breakdown", {}) or {}
        export_int = _round_euro_half_up(float(zr.get("export_ht", 0.0)))
        intracom_ht_int = _round_euro_half_up(float(zr.get("intracom_ht", 0.0)))
        autre_exo_int = _round_euro_half_up(float(zr.get("autre_exonere_ht", 0.0)))
        if export_int == 0 and intracom_ht_int == 0 and autre_exo_int == 0:
            autre_exo_int = _round_euro_half_up(float(by_rate.get(0.0, {}).get("base_ht", 0.0)))

        # Acquisitions intracommunautaires (4452 -> ligne 17 / GJ + base B2 / CC)
        tva_intracom_int = _round_euro_half_up(max(0.0, float(cadrage.get("tva_intracom_due_4452", 0.0))))
        base_acq_ue_int = _round_euro_half_up(float(cadrage.get("tva_intracom_due_4452", 0.0)) / 0.20) if tva_intracom_int > 0 else 0

        # Égalité arithmétique stricte exigée par DGFiP TDT : GH == sum(taxes taux) + GJ
        if sum_rate_taxes_int > 0 or tva_intracom_int > 0:
            tva_brute_int = sum_rate_taxes_int + tva_intracom_int
        else:
            tva_brute_int = _round_euro_half_up(float(cadrage.get("tva_collectee_total", 0.0)))

        tva_immo_int = _round_euro_half_up(max(0.0, float(cadrage.get("tva_deductible_immo_44562", 0.0))))
        tva_abs_int = _round_euro_half_up(max(0.0, float(cadrage.get("tva_deductible_abs_44566", 0.0))))
        tva_credit_ant_int = _round_euro_half_up(max(0.0, float(cadrage.get("tva_credit_reporte_44567", 0.0))))
        # Égalité arithmétique stricte : HG == HA + HB + HD
        tva_ded_totale_int = tva_immo_int + tva_abs_int + tva_credit_ant_int
        acomptes_ca12_int = _round_euro_half_up(max(0.0, float(cadrage.get("tva_acomptes_ca12_44581", 0.0))))
        remb_3519_int = _round_euro_half_up(max(0.0, float(cadrage.get("tva_remboursement_demande_44583", 0.0))))

        net_int = tva_brute_int - tva_ded_totale_int - acomptes_ca12_int
        tva_nette_due_int = max(0, net_int)
        credit_tva_int = max(0, -net_int)
        credit_reporter_int = max(0, credit_tva_int - min(credit_tva_int, remb_3519_int))
        tva_nette_due = float(tva_nette_due_int)
        credit_tva = float(credit_tva_int)

        is_ca12 = str(company.tva_regime or "").upper().startswith("CA12")
        form_code = "3517-S-CA12" if is_ca12 else "3310-CA3"
        edifact_form = "3517SCA12" if is_ca12 else "3310CA3"

        # Mapping officiel PEDI 2027 issu de 3310 CA3 / 3517-S-CA12 (DICO 3310CA3)
        pedi_moa_pairs: List[Tuple[str, float]] = [
            ("CA", float(ca_imposable_int)),     # A1 : Ventes, prestations de services (HT)
            ("DA", float(export_int)),           # E1 : Exportations hors UE (HT)
            ("DC", float(intracom_ht_int)),      # F2 : Livraisons intracommunautaires (HT)
            ("DB", float(autre_exo_int)),        # E2 : Autres opérations non imposables (HT)
            ("CC", float(base_acq_ue_int)),      # B2 : Acquisitions intracommunautaires (HT)
            *rate_moa_pairs,
            ("GJ", float(tva_intracom_int)),     # 17 : TVA brute sur acquisitions UE
            ("GH", float(tva_brute_int)),        # 16 : Total général de la TVA brute due
            ("HA", float(tva_immo_int)),         # 19 : TVA déductible sur immobilisations
            ("HB", float(tva_abs_int)),          # 20 : TVA déductible sur autres biens et services
            ("HD", float(tva_credit_ant_int)),   # 22 : Report du crédit précédent
            ("HG", float(tva_ded_totale_int)),   # 23 : Total TVA déductible
            ("KU", float(acomptes_ca12_int)),    # 2C : Sommes à imputer / acomptes
            ("JA", float(credit_tva_int)),       # 25 : Crédit de TVA
            ("JB", float(remb_3519_int)),        # 26 : Remboursement de crédit demandé (3519)
            ("JC", float(credit_reporter_int)),  # 27 : Crédit à reporter
            ("KA", float(tva_nette_due_int)),    # TD : TVA due
            ("ND", float(tva_nette_due_int)),    # 28 : TVA nette due
            ("KE", float(tva_nette_due_int)),    # 32 : Total à payer
        ]

        sw = _resolve_software_profile(db, company_id)
        now = datetime.now(timezone.utc)
        # Campagne EDI-TVA 2027 Volume V v26.00 (TDT-PED-IN-TV2701 / TD2701)
        agreement_id = "TDT-PED-IN-TV2701"
        group_code = "TD2701"
        interchange_ref = f"TVA{fy.millesime}{now.strftime('%m%d%H%M%S')}"
        sender_siret = _digits_only(config.sender_siret if config else "") or _digits_only(company.siret) or "00000000000000"
        partner_code = (config.partner if config else "JEDECLARE").upper()
        partner_id = "JEDECLARE" if partner_code == "JEDECLARE" else "NETDEC"
        partner_num = _edifact_escape((config.partner_number if config and config.partner_number else "9999998"), 35)
        rof_tva = (getattr(company, "rof_tva", None) or (config.default_rof_tva if config else None) or "TVA1").strip()
        is_test = bool(sw["test_indicator"]) or (config is None or config.environment != "PRODUCTION")

        msg_segments: List[str] = [
            f"UNH+00001+INFENT:D:00B:UN:{group_code}'",
            f"BGM+IDT:71:211+{interchange_ref}'",
            f"DTM+242:{now.strftime('%Y%m%d')}:102'",
            f"RFF+AUM:{_edifact_escape(sw['editor_name'], 35)}'",
            f"RFF+AUN:{_edifact_escape(sw['software_name'], 35)}::{_edifact_escape(sw['software_version'], 10)}:{_edifact_escape(sw['software_revision'], 10)}'",
            f"RFF+AUO:{_edifact_escape(sw['attestation_tva'], 35)}'",
            f"NAD+FR+{sender_siret}:100:107++{_edifact_escape('CABINET ZLCOMPTA', 35)}+{_edifact_escape(company.address or '', 35)}+{_edifact_escape(company.city or '', 35)}++{_edifact_escape(company.postal_code or '', 9)}+FR'",
            f"NAD+MS+{partner_num}:100:268++{_edifact_escape(partner_code, 35)}'",
            "NAD+MR+++DGI_EDI_TVA'",
        ]

        seq = 1
        seq, id_segs = self._build_identif_block(
            seq=seq,
            identif_form="T-IDENTIF",
            company=company,
            period_start_ymd=fy.start_date.strftime("%Y%m%d"),
            period_end_ymd=fy.end_date.strftime("%Y%m%d"),
            rof=rof_tva,
            decl_ym=fy.end_date.strftime("%Y%m"),
            amount_due=tva_nette_due,
        )
        msg_segments.extend(id_segs)

        non_zero_pairs = [(p, v) for p, v in pedi_moa_pairs if abs(v) >= 0.5]
        if not non_zero_pairs:
            # Déclaration néante officielle (KF/CCI = TBX:X)
            seq, blk = self._build_group_4_entry(
                seq,
                edifact_form,
                "KF",
                "CCI",
                ["CCI+++TBX:LIS:211'", "CAV+X:TBX:211'"],
            )
            msg_segments.extend(blk)
        else:
            for pedi_code, val in non_zero_pairs:
                seq, blk = self._build_group_4_entry(
                    seq,
                    edifact_form,
                    pedi_code,
                    "MOA",
                    [f"MOA+ZZZ:{_fmt_edifact_amount(val, integer_only=True)}'"],
                )
                msg_segments.extend(blk)

        edi_content, ung_block = self._assemble_interchange(
            sender_siret=sender_siret,
            partner_id=partner_id,
            agreement_id=agreement_id,
            group_code=group_code,
            interchange_ref=interchange_ref,
            msg_segments=msg_segments,
            now=now,
            test_indicator=is_test,
        )
        syntax_check = validate_edifact_syntax(edi_content)
        edi_bytes = edi_content.encode("iso-8859-15", errors="replace")
        edi_sha256 = hashlib.sha256(edi_bytes).hexdigest()
        filename = f"TVA_{form_code}_{_digits_only(company.siren)}_{fy.millesime}_{now.strftime('%Y%m%d_%H%M%S')}.edi"

        return {
            "flow_type": "TVA",
            "filename": filename,
            "content": edi_content,
            "ung_block": ung_block,
            "encoding": "iso-8859-15",
            "protocol": f"EDIFICAS UNOL:3 / {agreement_id} / INFENT:{group_code}",
            "syntax_check": syntax_check,
            "sha256": edi_sha256,
            "interchange_ref": interchange_ref,
            "segment_count": syntax_check["segment_count"],
            "millesime": fy.millesime,
            "form_type": form_code,
            "forms_included": ["T-IDENTIF", form_code],
            "form_code_summary": form_code,
            "period_label": period_label or f"{form_code} {fy.millesime}",
            "amount_due": tva_nette_due,
            "credit_tva": credit_tva,
            "zones_ca3": {p: v for p, v in pedi_moa_pairs},
            "validation_report": validation_report,
        }
