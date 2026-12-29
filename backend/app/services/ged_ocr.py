"""
OCR Factures & GED (Dossier Permanent / Dossier Annuel) — inspiré de Pennylane, DATEV & ACD :
- Extraction automatique depuis PDF (via pypdf) ou texte : Fournisseur, SIREN, Date, N° Facture, HT, TVA, TTC, compte PCG suggéré
- Stockage GED local classé par dossier (`DATA_DIR/dossiers/dossier_<id>/ged/`) avec consultation inline côte-à-côte en saisie
"""
import hashlib
import json
import re
import shutil
import subprocess
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..database import DATA_DIR, take_write_lock
from ..models import Account, Company, FiscalYear, GedDocument, JournalEntry, SupplierOcrRule, ThirdParty
from ..schemas import JournalEntryCreate
from .accounting import create_journal_entry, extourne_entry, release_lettrage
from .ocr_engine import (
    _FALSE_INVOICE_WORDS,
    _find_vision_ocr_binary,
    extract_invoice_number_from_text,
    extract_invoice_with_free_ocr,
    matches_active_company,
)
from .paf import append_audit_block
from .storage import get_dossier_ged_dir, get_dossier_previews_dir, resolve_ged_path

GED_DIR = DATA_DIR / "ged"
GED_DIR.mkdir(parents=True, exist_ok=True)


DATE_NOT_READ = "Date de la facture non lue : ouvrez la pièce et saisissez-la."


def _list_cached_preview_pages(cache_dir: Path) -> List[Path]:
    pages = list(cache_dir.glob("page_*.png"))
    def _page_idx(p: Path) -> int:
        try:
            return int(p.stem.split("_", 1)[1])
        except Exception:
            return 999999
    return sorted(pages, key=_page_idx)


def render_ged_pdf_preview_pages(
    doc_id: int,
    pdf_path: Path,
    max_pages: int = 10,
    company_id: Optional[int] = None,
) -> List[Path]:
    """Rend les pages d'un PDF GED en images PNG mises en cache (macOS PDFKit puis fallback pdftoppm)."""
    if not pdf_path.exists():
        return []
    if company_id is not None:
        cache_dir = get_dossier_previews_dir(company_id, doc_id)
    else:
        cache_dir = GED_DIR / "_previews" / f"doc_{doc_id}"
    pdf_mtime = pdf_path.stat().st_mtime
    if cache_dir.exists():
        existing = _list_cached_preview_pages(cache_dir)
        if existing and min(p.stat().st_mtime for p in existing) >= pdf_mtime:
            return existing[:max_pages]
        for old in cache_dir.glob("*.png"):
            try:
                old.unlink()
            except OSError:
                pass
    cache_dir.mkdir(parents=True, exist_ok=True)

    vision_bin = _find_vision_ocr_binary()
    if vision_bin:
        try:
            subprocess.run(
                [str(vision_bin), "--render-pages", str(pdf_path), str(cache_dir), str(max_pages)],
                capture_output=True,
                text=True,
                timeout=25,
                check=False,
            )
        except Exception:
            pass

    pages = _list_cached_preview_pages(cache_dir)
    if pages:
        return pages[:max_pages]

    pdftoppm_bin = shutil.which("pdftoppm") or (
        "/opt/homebrew/bin/pdftoppm" if Path("/opt/homebrew/bin/pdftoppm").is_file() else None
    )
    if pdftoppm_bin:
        try:
            prefix = cache_dir / "pdftoppm"
            subprocess.run(
                [pdftoppm_bin, "-png", "-r", "150", "-f", "1", "-l", str(max_pages), str(pdf_path), str(prefix)],
                capture_output=True,
                text=True,
                timeout=25,
                check=False,
            )
            generated = sorted(cache_dir.glob("pdftoppm-*.png"))
            for idx, src in enumerate(generated, start=1):
                target = cache_dir / f"page_{idx}.png"
                src.replace(target)
        except Exception:
            pass

    return _list_cached_preview_pages(cache_dir)[:max_pages]


def normalize_siren(raw: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) >= 9:
        return digits[:9]
    return digits


def extract_invoice_ocr_from_bytes(
    file_bytes: bytes,
    filename: str,
    db: Optional[Session] = None,
    company_name: str = "",
    company_siren: str = "",
    upload_category: str = "",
) -> dict:
    return extract_invoice_with_free_ocr(
        file_bytes,
        filename,
        db=db,
        company_name=company_name,
        company_siren=company_siren,
        upload_category=upload_category,
    )


def lookup_supplier_ocr_rule(db: Session, company_id: int, siren: Optional[str]) -> Optional[SupplierOcrRule]:
    norm = normalize_siren(siren)
    if len(norm) != 9:
        return None
    return (
        db.query(SupplierOcrRule)
        .filter(SupplierOcrRule.company_id == company_id, SupplierOcrRule.siren == norm)
        .first()
    )


def upsert_supplier_ocr_rule(
    db: Session,
    company_id: int,
    siren: str,
    supplier_name: str,
    default_account_num: str,
    default_journal_code: str = "AC",
    default_tva_rate: float = 20.0,
    increment_usage: bool = True,
) -> SupplierOcrRule:
    norm = normalize_siren(siren)
    if len(norm) != 9:
        raise HTTPException(status_code=400, detail="Un SIREN valide sur 9 chiffres est requis pour mémoriser une règle fournisseur.")
    company = db.query(Company).filter(Company.id == company_id).first()
    if company and matches_active_company(supplier_name, norm, company.name, company.siren):
        raise HTTPException(
            status_code=400,
            detail="Impossible d'enregistrer une règle fournisseur sur la société du dossier elle-même.",
        )
    acc_clean = (default_account_num or "607000").strip()
    jrn_clean = (default_journal_code or "AC").strip().upper()[:10]
    rate_val = round(float(default_tva_rate if default_tva_rate is not None else 20.0), 2)
    name_clean = (supplier_name or "").strip()[:200]

    existing = lookup_supplier_ocr_rule(db, company_id, norm)
    if existing:
        if name_clean:
            existing.supplier_name = name_clean
        existing.default_account_num = acc_clean
        existing.default_journal_code = jrn_clean
        existing.default_tva_rate = rate_val
        if increment_usage:
            existing.usage_count = int(existing.usage_count or 0) + 1
        existing.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(existing)
        return existing

    rule = SupplierOcrRule(
        company_id=company_id,
        siren=norm,
        supplier_name=name_clean or f"Fournisseur {norm}",
        default_account_num=acc_clean,
        default_journal_code=jrn_clean,
        default_tva_rate=rate_val,
        usage_count=1,
        updated_at=datetime.utcnow(),
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def save_ged_document(
    db: Session,
    company_id: int,
    fiscal_year_id: int | None,
    folder: str,
    category: str,
    filename: str,
    mime_type: str,
    file_bytes: bytes,
    run_ocr: bool = True,
) -> GedDocument:
    ts_suffix = int(datetime.utcnow().timestamp() * 1000) % 1000000
    safe_name = f"{int(date.today().strftime('%Y%m%d'))}_{ts_suffix}_{re.sub(r'[^a-zA-Z0-9._-]', '_', filename)}"
    dest = get_dossier_ged_dir(company_id) / safe_name
    dest.write_bytes(file_bytes)
    file_sha256 = hashlib.sha256(file_bytes).hexdigest()
    company = db.query(Company).filter(Company.id == company_id).first()
    ocr_data = (
        extract_invoice_ocr_from_bytes(
            file_bytes,
            filename,
            db=db,
            company_name=company.name if company else "",
            company_siren=company.siren if company else "",
            upload_category=category,
        )
        if run_ocr
        else {}
    )
    if not isinstance(ocr_data, dict):
        ocr_data = {}
    ocr_data["file_sha256"] = file_sha256

    detected_direction = str(ocr_data.get("detected_direction") or "ACHAT").upper()
    if run_ocr and ocr_data.get("direction_confidence") == "COMPANY_MATCH":
        cat_upper = (category or "").strip().upper()
        if detected_direction == "VENTE" and cat_upper in ("ACHATS", "FACTURE"):
            ocr_data["auto_reclassified_from"] = cat_upper
            ocr_data["auto_reclassified_to"] = "VENTES"
            category = "VENTES"
        elif detected_direction == "ACHAT" and cat_upper == "VENTES":
            ocr_data["auto_reclassified_from"] = "VENTES"
            ocr_data["auto_reclassified_to"] = "ACHATS"
            category = "ACHATS"

    if run_ocr and ocr_data.get("siren"):
        norm_siren = normalize_siren(ocr_data["siren"])
        is_self = bool(company and matches_active_company(ocr_data.get("supplier_name"), norm_siren, company.name, company.siren))
        rule = None if is_self else lookup_supplier_ocr_rule(db, company_id, norm_siren)
        rule_ok = bool(
            rule
            and (
                (detected_direction == "VENTE" and (rule.default_journal_code or "").upper() == "VE")
                or (detected_direction != "VENTE" and (rule.default_journal_code or "AC").upper() != "VE")
            )
        )
        if rule and rule_ok:
            ocr_data["suggested_account"] = rule.default_account_num
            ocr_data["suggested_journal"] = rule.default_journal_code
            ocr_data["tva_rate"] = float(rule.default_tva_rate)
            if rule.supplier_name:
                ocr_data["supplier_name"] = rule.supplier_name
            if ocr_data.get("amount_ttc") and float(rule.default_tva_rate) != 20.0:
                ttc = float(ocr_data["amount_ttc"])
                ht = round(ttc / (1.0 + float(rule.default_tva_rate) / 100.0), 2)
                ocr_data["amount_ht"] = ht
                ocr_data["amount_tva"] = round(ttc - ht, 2)
            ocr_data["rule_matched"] = True
            ocr_data["rule_id"] = rule.id
            ocr_data["rule_usage_count"] = rule.usage_count
        elif not is_self:
            expected_party_type = "CLIENT" if detected_direction == "VENTE" else "FOURNISSEUR"
            tp = (
                db.query(ThirdParty)
                .filter(
                    ThirdParty.company_id == company_id,
                    ThirdParty.party_type == expected_party_type,
                    ThirdParty.siren == norm_siren,
                )
                .first()
            )
            if tp and tp.name:
                ocr_data["supplier_name"] = tp.name

    initial_status = "A_VALIDER" if is_ged_doc_prefilled(ocr_data) else "A_TRAITER"
    doc = GedDocument(
        company_id=company_id,
        fiscal_year_id=fiscal_year_id,
        folder=folder,
        category=category,
        filename=filename,
        mime_type=mime_type or "application/pdf",
        file_path=str(dest.resolve()),
        ocr_summary=json.dumps(ocr_data, ensure_ascii=False),
        status=initial_status,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def delete_ged_document(db: Session, doc: GedDocument) -> None:
    """Efface la pièce, son fichier et ses aperçus."""
    doc_id = doc.id
    company_id = doc.company_id
    p = resolve_ged_path(doc.file_path, company_id)
    db.delete(doc)
    db.commit()
    if p and p.exists():
        try:
            p.unlink()
        except OSError:
            pass
    shutil.rmtree(get_dossier_previews_dir(company_id, doc_id), ignore_errors=True)
    shutil.rmtree(GED_DIR / "_previews" / f"doc_{doc_id}", ignore_errors=True)


def relink_moved_documents(db: Session) -> int:
    """
    Retrouve les pièces après un changement de poste ou de dossier de données.

    La base garde le chemin complet des fichiers, faux dès que la sauvegarde est restaurée ailleurs. Seuls les
    chemins qui ne mènent plus à rien sont corrigés, et seulement si la pièce existe bien dans le dossier GED actuel.
    """
    ged_root = DATA_DIR / "ged"
    fixed = 0
    for doc in db.query(GedDocument).filter(GedDocument.file_path != "").all():
        if Path(doc.file_path).is_file():
            continue
        dossier_ged_root = DATA_DIR / "dossiers" / f"dossier_{doc.company_id}" / "ged"
        parts = re.split(r"[\\/]ged[\\/]", doc.file_path)
        found = False
        # Le dossier de données peut lui-même contenir « ged » : on essaie du plus long au plus court
        for i in range(1, len(parts)):
            relative = "/ged/".join(parts[i:]).replace("\\", "/")
            # 1. Ancien layout `ged/<company_id>/<file>`
            candidate = (ged_root / relative).resolve()
            if candidate.is_relative_to(ged_root.resolve()) and candidate.is_file():
                doc.file_path = str(candidate)
                fixed += 1
                found = True
                break
            # 2. Nouveau layout par dossier `dossiers/dossier_<company_id>/ged/<file>`
            base_name = Path(relative).name
            cand_dossier = (dossier_ged_root / base_name).resolve()
            if cand_dossier.is_relative_to(dossier_ged_root.resolve()) and cand_dossier.is_file():
                doc.file_path = str(cand_dossier)
                fixed += 1
                found = True
                break
        if not found:
            cand_by_name = (dossier_ged_root / Path(doc.file_path.replace("\\", "/")).name).resolve()
            if cand_by_name.is_relative_to(dossier_ged_root.resolve()) and cand_by_name.is_file():
                doc.file_path = str(cand_by_name)
                fixed += 1
    if fixed:
        db.commit()
    return fixed


def _norm_text_key(val: Optional[str]) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip().lower())


def _get_doc_sha256_and_size(doc: GedDocument, ocr: dict) -> Tuple[str, int]:
    p = resolve_ged_path(doc.file_path, doc.company_id)
    file_size = 0
    if p and p.exists():
        try:
            file_size = p.stat().st_size
        except OSError:
            file_size = 0
    sha = str(ocr.get("file_sha256") or "").strip().lower()
    if not sha and p and p.exists():
        try:
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            sha = ""
    return sha, file_size


def is_ged_doc_prefilled(ocr_data: Optional[dict]) -> bool:
    """Retourne True si l'OCR a pré-rempli des montants et au moins un repère comptable exploitable."""
    if not isinstance(ocr_data, dict):
        return False
    try:
        ttc = float(ocr_data.get("amount_ttc") or 0.0)
        ht = float(ocr_data.get("amount_ht") or 0.0)
    except Exception:
        return False
    if ttc <= 0 and ht <= 0:
        return False
    has_ref = any(
        bool(str(ocr_data.get(k) or "").strip())
        for k in ("supplier_name", "siren", "invoice_number", "suggested_account")
    )
    return has_ref


def _doc_public_status(doc: GedDocument, ocr: Optional[dict] = None) -> str:
    raw = str(doc.status or "").strip().upper()
    if raw == "ARCHIVEE":
        return "ARCHIVEE"
    if doc.linked_entry_id or raw in ("RATTACHEE", "COMPTABILISE"):
        return "RATTACHEE"
    if raw == "A_VALIDER" or is_ged_doc_prefilled(ocr):
        return "A_VALIDER"
    return "A_TRAITER"


def compute_company_ged_duplicates_map(docs: List[GedDocument]) -> Dict[int, dict]:
    """Détecte les doublons GED sur un dossier (SHA-256, fournisseur+n° facture, fournisseur+date+TTC, nom+taille)."""
    meta_by_id: Dict[int, dict] = {}
    sha_buckets: Dict[str, List[int]] = defaultdict(list)
    inv_buckets: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    amt_buckets: Dict[Tuple[str, str, float], List[int]] = defaultdict(list)
    name_size_buckets: Dict[Tuple[str, int], List[int]] = defaultdict(list)

    false_words_lower = {w.lower() for w in _FALSE_INVOICE_WORDS}

    for d in docs:
        try:
            ocr = json.loads(d.ocr_summary or "{}")
            if not isinstance(ocr, dict):
                ocr = {}
        except Exception:
            ocr = {}

        inv = str(ocr.get("invoice_number") or "").strip()
        if not inv or inv.upper() in _FALSE_INVOICE_WORDS:
            healed = extract_invoice_number_from_text(str(ocr.get("raw_excerpt") or ""), d.filename or "")
            if healed:
                inv = healed

        sha, file_size = _get_doc_sha256_and_size(d, ocr)
        siren = normalize_siren(ocr.get("siren"))
        supplier_name = str(ocr.get("supplier_name") or "").strip()
        party_key = siren if (len(siren) == 9 and siren != "552100554") else _norm_text_key(supplier_name)
        inv_key = _norm_text_key(inv)
        if inv_key in false_words_lower or inv_key.startswith("ocr-"):
            inv_key = ""
        issue_date = str(ocr.get("issue_date") or "").strip()
        try:
            amount_ttc = round(float(ocr.get("amount_ttc") or 0.0), 2)
        except Exception:
            amount_ttc = 0.0

        kept_ids_raw = ocr.get("duplicate_kept_ids") or []
        kept_ids = {int(x) for x in kept_ids_raw if str(x).isdigit()} if isinstance(kept_ids_raw, list) else set()

        meta = {
            "id": d.id,
            "doc": d,
            "ocr": ocr,
            "sha256": sha,
            "file_size": file_size,
            "supplier_name": supplier_name,
            "invoice_number": inv,
            "issue_date": issue_date,
            "amount_ttc": amount_ttc,
            "status": _doc_public_status(d, ocr),
            "linked_entry_id": d.linked_entry_id,
            "uploaded_at": d.uploaded_at.isoformat() if d.uploaded_at else None,
            "duplicate_decision": ocr.get("duplicate_decision"),
            "kept_ids": kept_ids,
        }
        meta_by_id[d.id] = meta

        if sha:
            sha_buckets[sha].append(d.id)
        if party_key and inv_key:
            inv_buckets[(party_key, inv_key)].append(d.id)
        if party_key and issue_date and amount_ttc > 0:
            amt_buckets[(party_key, issue_date, amount_ttc)].append(d.id)
        fname_key = _norm_text_key(d.filename)
        if fname_key and file_size > 0:
            name_size_buckets[(fname_key, file_size)].append(d.id)

    # Collect pairwise match reasons and Union-Find components
    parent: Dict[int, int] = {did: did for did in meta_by_id}
    pair_reasons: Dict[Tuple[int, int], List[Tuple[str, str]]] = defaultdict(list)

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    def _register_bucket(buckets: dict, match_type: str, reason_fn) -> None:
        for ids in buckets.values():
            if len(ids) < 2:
                continue
            unique_ids = sorted(set(ids))
            for i in range(len(unique_ids)):
                for j in range(i + 1, len(unique_ids)):
                    a, b = unique_ids[i], unique_ids[j]
                    _union(a, b)
                    pair_reasons[(a, b)].append((match_type, reason_fn(meta_by_id[a], meta_by_id[b])))

    _register_bucket(
        sha_buckets,
        "EXACT_FILE",
        lambda _a, _b: "Fichier strictement identique (empreinte SHA-256)",
    )
    _register_bucket(
        inv_buckets,
        "INVOICE_KEY",
        lambda a, _b: f"Même fournisseur et même n° de facture ({a['invoice_number']})",
    )
    _register_bucket(
        amt_buckets,
        "AMOUNT_DATE",
        lambda a, _b: f"Même fournisseur, même date ({a['issue_date']}) et même montant TTC ({a['amount_ttc']:.2f} €)",
    )
    _register_bucket(
        name_size_buckets,
        "FILENAME_SIZE",
        lambda _a, _b: "Même nom de fichier et même taille",
    )

    components: Dict[int, List[int]] = defaultdict(list)
    for did in meta_by_id:
        components[_find(did)].append(did)

    result: Dict[int, dict] = {}
    for did, meta in meta_by_id.items():
        comp_ids = [x for x in components[_find(did)] if x != did]
        if not comp_ids:
            result[did] = {
                "is_duplicate": False,
                "reasons": [],
                "matches": [],
                "duplicate_decision": meta["duplicate_decision"],
            }
            continue

        # Sort component members by canonical priority: linked entry first, then earliest ID
        ordered = sorted(
            components[_find(did)],
            key=lambda x: (0 if meta_by_id[x]["linked_entry_id"] else 1, x),
        )
        anchor_id = ordered[0]

        matches = []
        all_reasons: List[str] = []
        for other_id in sorted(
            comp_ids,
            key=lambda x: (0 if x == anchor_id else 1, 0 if meta_by_id[x]["linked_entry_id"] else 1, x),
        ):
            pair_key = (min(did, other_id), max(did, other_id))
            raw_pairs = pair_reasons.get(pair_key, [])
            if not raw_pairs:
                # Connected transitively via a third document: still report direct or related context
                raw_pairs = [("RELATED_GROUP", "Appartient au même groupe de doublons")]
            reasons_dedup: List[str] = []
            match_type = raw_pairs[0][0]
            for _, r_txt in raw_pairs:
                if r_txt not in reasons_dedup:
                    reasons_dedup.append(r_txt)
                if r_txt not in all_reasons:
                    all_reasons.append(r_txt)

            om = meta_by_id[other_id]
            matches.append({
                "matched_doc_id": other_id,
                "filename": om["doc"].filename,
                "status": om["status"],
                "linked_entry_id": om["linked_entry_id"],
                "uploaded_at": om["uploaded_at"],
                "supplier_name": om["supplier_name"],
                "invoice_number": om["invoice_number"],
                "issue_date": om["issue_date"],
                "amount_ttc": om["amount_ttc"],
                "reasons": reasons_dedup,
                "match_type": match_type,
            })

        matched_id_set = {m["matched_doc_id"] for m in matches}
        kept_acknowledged = (
            meta["duplicate_decision"] == "KEEP"
            and bool(matched_id_set)
            and matched_id_set.issubset(meta["kept_ids"])
        )
        is_dup = (did != anchor_id) and (not kept_acknowledged)

        result[did] = {
            "is_duplicate": is_dup,
            "reasons": all_reasons if is_dup else [],
            "matches": matches if is_dup else [],
            "duplicate_decision": meta["duplicate_decision"],
        }

    return result


def _ensure_ged_account(db: Session, company_id: int, number: str, label: str, acc_class: int, category: str = "TIERS") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        db.add(Account(company_id=company_id, number=number, label=label, account_class=acc_class, category=category))
        db.flush()


def book_ged_documents_batch(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    items: List[dict],
    actor_name: Optional[str] = None,
    actor_role: str = "EXPERT_COMPTABLE",
) -> dict:
    """
    Comptabilise en lot plusieurs factures OCR sélectionnées :
    - Crée les écritures comptables équilibrées (factures & avoirs) dans le journal choisi
    - Résilient par pièce (si une pièce échoue, les autres continuent)
    - Met à jour `GedDocument.linked_entry_id` et `GedDocument.status = "COMPTABILISE"`
    - Trace PAF SHA-256 avec actor_name & actor_role.
    """
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : comptabilisation GED interdite.")
    if not items:
        raise HTTPException(status_code=400, detail="Aucune facture sélectionnée pour la comptabilisation par lot.")

    results: List[dict] = []
    booked_count = 0
    skipped_count = 0
    rules_updated = 0

    for item in items:
        doc_id = int(item["doc_id"])
        take_write_lock(db, company_id)  # deux demandes simultanées ne doivent pas comptabiliser deux fois la pièce
        doc = (
            db.query(GedDocument)
            .filter(GedDocument.id == doc_id, GedDocument.company_id == company_id)
            .populate_existing()
            .first()
        )
        if not doc:
            skipped_count += 1
            results.append({"doc_id": doc_id, "status": "ERROR", "detail": "Document introuvable."})
            continue
        if doc.linked_entry_id or doc.status == "COMPTABILISE":
            skipped_count += 1
            results.append({
                "doc_id": doc_id,
                "filename": doc.filename,
                "status": "ALREADY_BOOKED",
                "entry_id": doc.linked_entry_id,
            })
            continue

        ocr = json.loads(doc.ocr_summary or "{}")
        account_num = str(item.get("account_num") or ocr.get("suggested_account") or "607000").strip()
        journal_code = str(item.get("journal_code") or ocr.get("suggested_journal") or "AC").strip().upper()
        siren = normalize_siren(item.get("siren") or ocr.get("siren") or "")
        supplier_name = str(item.get("supplier_name") or ocr.get("supplier_name") or doc.filename).strip()[:120]
        invoice_number = str(item.get("invoice_number") or ocr.get("invoice_number") or f"OCR-{doc.id}").strip()[:40]
        tva_rate = round(float(item.get("tva_rate") if item.get("tva_rate") is not None else ocr.get("tva_rate", 20.0)), 2)

        amount_ht = round(float(item.get("amount_ht") if item.get("amount_ht") is not None else ocr.get("amount_ht", 0.0)), 2)
        amount_tva = round(float(item.get("amount_tva") if item.get("amount_tva") is not None else ocr.get("amount_tva", 0.0)), 2)
        amount_ttc = round(float(item.get("amount_ttc") if item.get("amount_ttc") is not None else ocr.get("amount_ttc", 0.0)), 2)
        if amount_ttc <= 0 and amount_ht > 0:
            amount_tva = round(amount_ht * (tva_rate / 100.0), 2)
            amount_ttc = round(amount_ht + amount_tva, 2)
        elif amount_ht <= 0 and amount_ttc > 0:
            amount_ht = round(amount_ttc / (1.0 + tva_rate / 100.0), 2)
            amount_tva = round(amount_ttc - amount_ht, 2)
        else:
            amount_ttc = round(amount_ht + amount_tva, 2)

        if amount_ttc <= 0:
            skipped_count += 1
            results.append({"doc_id": doc_id, "filename": doc.filename, "status": "ERROR", "detail": "Montant TTC nul ou invalide."})
            continue

        try:
            ecriture_date = date.fromisoformat(str(item.get("issue_date") or ocr.get("issue_date") or "")[:10])
        except ValueError:
            skipped_count += 1
            results.append({"doc_id": doc_id, "filename": doc.filename, "status": "ERROR", "detail": DATE_NOT_READ})
            continue
        # Clamper dans l'exercice si la date OCR sort des bornes
        if ecriture_date < fy.start_date or ecriture_date > fy.end_date:
            ecriture_date = fy.end_date

        is_sale = journal_code == "VE" or account_num.startswith("7")
        is_immo = account_num.startswith(("20", "21", "23"))
        is_credit_note = bool(item.get("is_credit_note") if item.get("is_credit_note") is not None else ocr.get("is_credit_note", False))
        aux_code = str(item.get("comp_aux_num") or "").strip() or f"{'CLI' if is_sale else 'FRN'}-{siren or doc.id}"
        doc_kind_lbl = "Avoir" if is_credit_note else "Facture"
        entry_label = f"{doc_kind_lbl} {invoice_number} — {supplier_name}"

        if is_sale:
            _ensure_ged_account(db, company_id, "411000", "Clients", 4)
            _ensure_ged_account(db, company_id, "445710", "TVA collectée", 4)
            _ensure_ged_account(db, company_id, account_num, "Produits", 7, category="PRODUITS")
            lines = [
                {
                    "account_num": "411000",
                    "comp_aux_num": aux_code,
                    "comp_aux_lib": supplier_name,
                    "line_label": entry_label,
                    "debit": 0.0 if is_credit_note else amount_ttc,
                    "credit": amount_ttc if is_credit_note else 0.0,
                },
                {
                    "account_num": account_num,
                    "line_label": entry_label,
                    "debit": amount_ht if is_credit_note else 0.0,
                    "credit": 0.0 if is_credit_note else amount_ht,
                    "tva_rate": tva_rate,
                },
            ]
            if amount_tva > 0:
                lines.append({
                    "account_num": "445710",
                    "line_label": f"TVA collectée {tva_rate:g}% — {invoice_number}",
                    "debit": amount_tva if is_credit_note else 0.0,
                    "credit": 0.0 if is_credit_note else amount_tva,
                    "tva_rate": tva_rate,
                })
        else:
            tva_acc = "445620" if is_immo else "445660"
            tiers_acc = "404000" if is_immo else "401000"
            _ensure_ged_account(db, company_id, tva_acc, "TVA déductible sur immobilisations" if is_immo else "TVA déductible sur autres biens et services", 4)
            _ensure_ged_account(db, company_id, tiers_acc, "Fournisseurs d'immobilisations" if is_immo else "Fournisseurs", 4)
            _ensure_ged_account(db, company_id, account_num, "Immobilisation" if is_immo else "Achats", 2 if is_immo else 6, category="IMMO" if is_immo else "CHARGES")
            lines = [
                {
                    "account_num": account_num,
                    "line_label": entry_label,
                    "debit": 0.0 if is_credit_note else amount_ht,
                    "credit": amount_ht if is_credit_note else 0.0,
                    "tva_rate": tva_rate,
                },
            ]
            if amount_tva > 0:
                lines.append({
                    "account_num": tva_acc,
                    "line_label": f"TVA déductible {tva_rate:g}% — {invoice_number}",
                    "debit": 0.0 if is_credit_note else amount_tva,
                    "credit": amount_tva if is_credit_note else 0.0,
                    "tva_rate": tva_rate,
                })
            lines.append({
                "account_num": tiers_acc,
                "comp_aux_num": aux_code,
                "comp_aux_lib": supplier_name,
                "line_label": entry_label,
                "debit": amount_ttc if is_credit_note else 0.0,
                "credit": 0.0 if is_credit_note else amount_ttc,
            })

        try:
            entry = create_journal_entry(
                db,
                company_id,
                JournalEntryCreate(
                    fiscal_year_id=fiscal_year_id,
                    journal_code=journal_code,
                    ecriture_date=ecriture_date,
                    piece_ref=invoice_number,
                    piece_date=ecriture_date,
                    label=entry_label,
                    validate_immediately=False,
                    source="OCR_BATCH",
                    lines=lines,
                ),
                commit=False,
            )
        except HTTPException as exc:
            db.rollback()
            skipped_count += 1
            results.append({"doc_id": doc_id, "filename": doc.filename, "status": "ERROR", "detail": exc.detail})
            continue

        doc.linked_entry_id = entry.id
        doc.status = "COMPTABILISE"
        ocr.update({
            "siren": siren or ocr.get("siren", ""),
            "supplier_name": supplier_name,
            "invoice_number": invoice_number,
            "issue_date": ecriture_date.isoformat(),
            "amount_ht": amount_ht,
            "amount_tva": amount_tva,
            "amount_ttc": amount_ttc,
            "tva_rate": tva_rate,
            "suggested_account": account_num,
            "suggested_journal": journal_code,
            "ecriture_num": entry.ecriture_num,
        })
        doc.ocr_summary = json.dumps(ocr, ensure_ascii=False)
        db.commit()

        company_obj = db.query(Company).filter(Company.id == company_id).first()
        rule_saved = False
        is_self_party = bool(
            company_obj and matches_active_company(supplier_name, siren, company_obj.name, company_obj.siren)
        )
        if bool(item.get("memorize_rule", True)) and len(siren) == 9 and not is_self_party:
            upsert_supplier_ocr_rule(
                db=db,
                company_id=company_id,
                siren=siren,
                supplier_name=supplier_name,
                default_account_num=account_num,
                default_journal_code=journal_code,
                default_tva_rate=tva_rate,
                increment_usage=True,
            )
            rules_updated += 1
            rule_saved = True

        booked_count += 1
        results.append({
            "doc_id": doc.id,
            "filename": doc.filename,
            "status": "BOOKED",
            "entry_id": entry.id,
            "ecriture_num": entry.ecriture_num,
            "account_num": account_num,
            "journal_code": journal_code,
            "amount_ttc": amount_ttc,
            "rule_saved": rule_saved,
        })

    if booked_count > 0:
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="OCR_BATCH_BOOKING",
            reference=f"LOT-OCR-{booked_count}",
            payload={
                "booked_count": booked_count,
                "skipped_count": skipped_count,
                "rules_updated": rules_updated,
                "ecritures": [r["ecriture_num"] for r in results if r.get("ecriture_num")],
            },
            actor_name=actor_name,
            actor_role=actor_role,
        )
        db.commit()

    return {
        "booked_count": booked_count,
        "skipped_count": skipped_count,
        "rules_updated": rules_updated,
        "results": results,
    }


def _create_accounting_entry_for_ged_doc(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    doc: GedDocument,
    counterparty_name: str,
    counterparty_siren: str,
    counterparty_tva: str,
    invoice_number: str,
    ecriture_date: date,
    journal_code: str,
    account_num: str,
    tva_rate: float,
    amount_ht: float,
    amount_tva: float,
    amount_ttc: float,
    validate_immediately: bool = True,
    source: str = "OCR_CORRECTION",
) -> JournalEntry:
    is_sale = journal_code == "VE" or account_num.startswith("7")
    is_immo = account_num.startswith(("20", "21", "23"))
    party_type = "CLIENT" if is_sale else "FOURNISSEUR"
    prefix = "CLI" if is_sale else "FRN"
    aux_code = f"{prefix}-{counterparty_siren or doc.id}"[:30]
    entry_label = f"Facture {invoice_number} — {counterparty_name}"[:200]

    # S'assurer que le tiers existe dans le CRM avec le bon rôle (CLIENT / FOURNISSEUR)
    tp = None
    if len(counterparty_siren) == 9:
        tp = (
            db.query(ThirdParty)
            .filter(
                ThirdParty.company_id == company_id,
                ThirdParty.party_type == party_type,
                ThirdParty.siren == counterparty_siren,
            )
            .first()
        )
    if not tp:
        tp = (
            db.query(ThirdParty)
            .filter(
                ThirdParty.company_id == company_id,
                ThirdParty.party_type == party_type,
                ThirdParty.name == counterparty_name,
            )
            .first()
        )
    if tp:
        aux_code = tp.code_aux
    else:
        base_code = aux_code
        idx = 2
        while (
            db.query(ThirdParty)
            .filter(ThirdParty.company_id == company_id, ThirdParty.code_aux == aux_code)
            .first()
        ):
            aux_code = f"{base_code[:24]}{idx}"
            idx += 1
        tp = ThirdParty(
            company_id=company_id,
            party_type=party_type,
            code_aux=aux_code,
            name=counterparty_name[:200],
            siren=counterparty_siren,
            tva_intracom=counterparty_tva[:20],
        )
        db.add(tp)
        db.flush()

    if is_sale:
        _ensure_ged_account(db, company_id, "411000", "Clients", 4)
        _ensure_ged_account(db, company_id, "445710", "TVA collectée", 4)
        _ensure_ged_account(db, company_id, account_num, "Prestations de services" if account_num == "706000" else "Ventes de marchandises", 7, category="PRODUITS")
        is_cn = False
        try:
            is_cn = bool(json.loads(doc.ocr_summary or "{}").get("is_credit_note", False))
        except Exception:
            pass
        lines = [
            {
                "account_num": "411000",
                "comp_aux_num": aux_code,
                "comp_aux_lib": counterparty_name,
                "line_label": entry_label,
                "debit": 0.0 if is_cn else amount_ttc,
                "credit": amount_ttc if is_cn else 0.0,
            },
            {
                "account_num": account_num,
                "line_label": entry_label,
                "debit": amount_ht if is_cn else 0.0,
                "credit": 0.0 if is_cn else amount_ht,
                "tva_rate": tva_rate,
            },
        ]
        if amount_tva > 0:
            lines.append({
                "account_num": "445710",
                "line_label": f"TVA collectée {tva_rate:g}% — {invoice_number}",
                "debit": amount_tva if is_cn else 0.0,
                "credit": 0.0 if is_cn else amount_tva,
                "tva_rate": tva_rate,
            })
    else:
        tva_acc = "445620" if is_immo else "445660"
        tiers_acc = "404000" if is_immo else "401000"
        _ensure_ged_account(db, company_id, tva_acc, "TVA déductible", 4)
        _ensure_ged_account(db, company_id, tiers_acc, "Fournisseurs", 4)
        _ensure_ged_account(db, company_id, account_num, "Achats", 6, category="CHARGES")
        is_cn = False
        try:
            is_cn = bool(json.loads(doc.ocr_summary or "{}").get("is_credit_note", False))
        except Exception:
            pass
        lines = [
            {
                "account_num": account_num,
                "line_label": entry_label,
                "debit": 0.0 if is_cn else amount_ht,
                "credit": amount_ht if is_cn else 0.0,
                "tva_rate": tva_rate,
            },
        ]
        if amount_tva > 0:
            lines.append({
                "account_num": tva_acc,
                "line_label": f"TVA déductible {tva_rate:g}% — {invoice_number}",
                "debit": 0.0 if is_cn else amount_tva,
                "credit": amount_tva if is_cn else 0.0,
                "tva_rate": tva_rate,
            })
        lines.append({
            "account_num": tiers_acc,
            "comp_aux_num": aux_code,
            "comp_aux_lib": counterparty_name,
            "line_label": entry_label,
            "debit": amount_ttc if is_cn else 0.0,
            "credit": 0.0 if is_cn else amount_ttc,
        })

    return create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code=journal_code,
            ecriture_date=ecriture_date,
            piece_ref=invoice_number[:40],
            piece_date=ecriture_date,
            label=entry_label,
            validate_immediately=validate_immediately,
            source=source,
            lines=lines,
        ),
    )


def audit_and_fix_ged_directions(
    db: Session,
    company_id: int,
    apply_fix: bool = False,
    doc_ids: Optional[List[int]] = None,
    actor_name: Optional[str] = None,
    actor_role: str = "EXPERT_COMPTABLE",
) -> dict:
    """
    Audite et corrige les pièces GED dont le sens (Achat vs Vente), la catégorie, le tiers ou le montant
    contredit la société active du dossier et l'écriture comptable éventuellement rattachée.
    """
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")

    q = db.query(GedDocument).filter(GedDocument.company_id == company_id)
    if doc_ids:
        q = q.filter(GedDocument.id.in_(doc_ids))
    docs = q.order_by(GedDocument.id.asc()).all()

    # Relevé avant toute correction : supprimer une écriture libère toutes les pièces qui y sont rattachées
    entry_id_by_doc = {d.id: d.linked_entry_id for d in docs}
    linked_ids = [entry_id for entry_id in entry_id_by_doc.values() if entry_id]
    entries_by_id: Dict[int, JournalEntry] = {}
    if linked_ids:
        for e in db.query(JournalEntry).filter(JournalEntry.id.in_(linked_ids)).all():
            entries_by_id[e.id] = e

    fiscal_years = db.query(FiscalYear).filter(FiscalYear.company_id == company_id).order_by(FiscalYear.start_date.desc()).all()
    mismatches = []
    fixed_items = []
    handled_old_entry_ids = set()
    extourned_entries = []
    deleted_open_entries = []
    seen_booked_keys = set()
    rules_removed = 0

    if apply_fix:
        for r in db.query(SupplierOcrRule).filter(SupplierOcrRule.company_id == company_id).all():
            if matches_active_company(r.supplier_name, r.siren, company.name, company.siren):
                db.delete(r)
                rules_removed += 1
        if rules_removed:
            db.flush()

    for doc in docs:
        cat_upper = (doc.category or "").strip().upper()
        if cat_upper not in ("ACHATS", "VENTES", "FACTURE"):
            continue
        p = resolve_ged_path(doc.file_path, doc.company_id)
        if not p or not p.exists():
            continue

        try:
            existing_ocr = json.loads(doc.ocr_summary or "{}")
            if not isinstance(existing_ocr, dict):
                existing_ocr = {}
        except Exception:
            existing_ocr = {}

        try:
            raw_bytes = p.read_bytes()
        except OSError:
            continue

        fresh_ocr = extract_invoice_with_free_ocr(
            raw_bytes,
            doc.filename or p.name,
            db=None,
            company_name=company.name,
            company_siren=company.siren,
            upload_category=cat_upper,
        )
        # Préserver empreinte et décisions doublon existantes
        if existing_ocr.get("file_sha256"):
            fresh_ocr["file_sha256"] = existing_ocr["file_sha256"]
        for keep_key in ("duplicate_decision", "duplicate_kept_ids"):
            if keep_key in existing_ocr:
                fresh_ocr[keep_key] = existing_ocr[keep_key]

        if fresh_ocr.get("direction_confidence") != "COMPANY_MATCH":
            continue

        expected_direction = str(fresh_ocr.get("detected_direction") or "ACHAT").upper()
        expected_cat = "VENTES" if expected_direction == "VENTE" else "ACHATS"
        expected_jrn = "VE" if expected_direction == "VENTE" else "AC"
        ocr_ttc = round(float(fresh_ocr.get("amount_ttc") or 0.0), 2)

        reasons: List[str] = []
        if cat_upper != expected_cat:
            reasons.append(f"Catégorie GED « {doc.category} » au lieu de « {expected_cat} »")

        old_entry = entries_by_id.get(entry_id_by_doc[doc.id]) if entry_id_by_doc[doc.id] else None
        old_entry_ttc = 0.0
        old_party_is_self = False
        if old_entry:
            old_entry_ttc = round(sum(float(l.debit or 0.0) for l in old_entry.lines), 2)
            for l in old_entry.lines:
                if l.account_num.startswith(("401", "404", "411")) and matches_active_company(
                    l.comp_aux_lib or "", l.comp_aux_num or "", company.name, company.siren
                ):
                    old_party_is_self = True
            if (old_entry.journal_code or "").upper() != expected_jrn:
                reasons.append(
                    f"Écriture {old_entry.ecriture_num} ({old_entry.journal_code}) au lieu du journal {expected_jrn}"
                )
            if old_party_is_self:
                reasons.append("La société du dossier a été enregistrée comme tiers à la place du client/fournisseur")
            if ocr_ttc > 0 and old_entry_ttc > 0 and abs(old_entry_ttc - ocr_ttc) > 0.05:
                reasons.append(
                    f"Écart de montant sur l'écriture rattachée ({old_entry_ttc:.2f} € vs {ocr_ttc:.2f} €)"
                )

        if not reasons:
            continue

        mismatch_record = {
            "doc_id": doc.id,
            "filename": doc.filename,
            "current_category": doc.category,
            "expected_category": expected_cat,
            "expected_direction": expected_direction,
            "expected_journal": expected_jrn,
            "counterparty_name": fresh_ocr.get("supplier_name"),
            "counterparty_siren": fresh_ocr.get("siren"),
            "invoice_number": fresh_ocr.get("invoice_number"),
            "amount_ttc": ocr_ttc,
            "linked_entry_id": entry_id_by_doc[doc.id],
            "linked_entry_num": old_entry.ecriture_num if old_entry else None,
            "reasons": reasons,
        }
        mismatches.append(mismatch_record)

        if not apply_fix:
            continue

        doc.category = expected_cat
        fresh_ocr["auto_reclassified_from"] = cat_upper
        fresh_ocr["auto_reclassified_to"] = expected_cat
        doc.ocr_summary = json.dumps(fresh_ocr, ensure_ascii=False)

        if old_entry:
            old_eid = old_entry.id
            old_fy = next((fy for fy in fiscal_years if fy.id == old_entry.fiscal_year_id), None)
            if old_fy and old_fy.is_closed:
                continue
            if old_eid not in handled_old_entry_ids:
                # Détacher toute autre pièce pointant éventuellement sur old_eid pour éviter une référence orpheline
                for other_d in docs:
                    if other_d.id != doc.id and other_d.linked_entry_id == old_eid:
                        other_d.linked_entry_id = None
                        if other_d.status in ("RATTACHEE", "COMPTABILISE"):
                            other_d.status = "A_VALIDER"
                if (old_entry.status or "").upper() == "VALIDE":
                    ext = extourne_entry(
                        db,
                        company_id,
                        old_eid,
                        extourne_date=old_entry.ecriture_date,
                        validate_immediately=True,
                    )
                    extourned_entries.append({"entry_id": old_eid, "ecriture_num": old_entry.ecriture_num, "extourne_num": ext.ecriture_num})
                else:
                    from .accounting import delete_open_entry

                    deleted_open_entries.append({"entry_id": old_eid, "ecriture_num": old_entry.ecriture_num})
                    release_lettrage(db, company_id, old_entry.lines)
                    db.delete(old_entry)
                    db.flush()
                    db.refresh(doc)  # la suppression vient de libérer la pièce en base
                handled_old_entry_ids.add(old_eid)

            # Vérifier si cette pièce est le doublon d'une pièce déjà ré-imputée dans cette passe
            dedup_key = (
                fresh_ocr.get("file_sha256") or "",
                normalize_siren(fresh_ocr.get("siren")),
                str(fresh_ocr.get("invoice_number") or "").strip().lower(),
            )
            inv_dup_key = (dedup_key[1], dedup_key[2]) if dedup_key[2] else (dedup_key[0], "")
            if (dedup_key[0] and ("sha", dedup_key[0]) in seen_booked_keys) or (
                inv_dup_key[1] and ("inv", inv_dup_key) in seen_booked_keys
            ):
                doc.linked_entry_id = None
                doc.status = "A_VALIDER"
                fixed_items.append({**mismatch_record, "action": "DETACHED_DUPLICATE", "new_entry_id": None})
                continue

            # Choisir l'exercice comptable adapté
            target_fy_id = old_entry.fiscal_year_id or doc.fiscal_year_id
            try:
                ecr_dt = date.fromisoformat(str(fresh_ocr.get("issue_date") or "")[:10])
            except ValueError:
                ecr_dt = old_entry.ecriture_date
            target_fy = next((fy for fy in fiscal_years if fy.id == target_fy_id), None) or (
                fiscal_years[0] if fiscal_years else None
            )
            if target_fy and (ecr_dt < target_fy.start_date or ecr_dt > target_fy.end_date):
                ecr_dt = target_fy.end_date

            new_entry = _create_accounting_entry_for_ged_doc(
                db=db,
                company_id=company_id,
                fiscal_year_id=target_fy.id if target_fy else old_entry.fiscal_year_id,
                doc=doc,
                counterparty_name=str(fresh_ocr.get("supplier_name") or "Client OCR"),
                counterparty_siren=normalize_siren(fresh_ocr.get("siren")),
                counterparty_tva=str(fresh_ocr.get("tva_intracom") or ""),
                invoice_number=str(fresh_ocr.get("invoice_number") or f"OCR-{doc.id}"),
                ecriture_date=ecr_dt,
                journal_code=expected_jrn,
                account_num=str(fresh_ocr.get("suggested_account") or ("706000" if expected_direction == "VENTE" else "607000")),
                tva_rate=round(float(fresh_ocr.get("tva_rate") if fresh_ocr.get("tva_rate") is not None else 20.0), 2),
                amount_ht=round(float(fresh_ocr.get("amount_ht") or 0.0), 2),
                amount_tva=round(float(fresh_ocr.get("amount_tva") or 0.0), 2),
                amount_ttc=ocr_ttc,
                validate_immediately=((old_entry.status or "").upper() == "VALIDE"),
                source="OCR_CORRECTION",
            )
            doc.linked_entry_id = new_entry.id
            doc.status = "RATTACHEE"
            fresh_ocr["ecriture_num"] = new_entry.ecriture_num
            doc.ocr_summary = json.dumps(fresh_ocr, ensure_ascii=False)
            if dedup_key[0]:
                seen_booked_keys.add(("sha", dedup_key[0]))
            if inv_dup_key[1]:
                seen_booked_keys.add(("inv", inv_dup_key))
            fixed_items.append({
                **mismatch_record,
                "action": "REBOOKED",
                "new_entry_id": new_entry.id,
                "new_ecriture_num": new_entry.ecriture_num,
            })
        else:
            doc.status = "A_VALIDER" if is_ged_doc_prefilled(fresh_ocr) else "A_TRAITER"
            fixed_items.append({**mismatch_record, "action": "RECLASSIFIED", "new_entry_id": None})

    if apply_fix and (fixed_items or rules_removed):
        append_audit_block(
            db,
            company_id=company_id,
            event_type="GED_DIRECTION_CORRECTION",
            reference=f"CORR-GED-{len(fixed_items)}",
            payload={
                "fixed_count": len(fixed_items),
                "rules_removed": rules_removed,
                "extournes": extourned_entries,
                "deleted_open_entries": deleted_open_entries,
            },
            actor_name=actor_name,
            actor_role=actor_role,
        )
        db.commit()

    return {
        "company_id": company_id,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "fixed_count": len(fixed_items),
        "fixed": fixed_items,
        "rules_removed": rules_removed,
        "extourned_entries": extourned_entries,
        "deleted_open_entries": deleted_open_entries,
    }
