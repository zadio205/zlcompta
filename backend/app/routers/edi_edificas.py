"""
Routes API du module complet de télétransmission EDIFICAS (EDI-TDFC & EDI-TVA)
compatible jedeclare.com et Net-Déclaration (`/api/edi-edificas/*`) :
- GET  /api/edi-edificas/config                      : Configuration EDI (dossier ou cabinet par défaut)
- PUT  /api/edi-edificas/config                      : Enregistre la configuration avec chiffrement du mot de passe
- POST /api/edi-edificas/validate                    : Contrôle pré-envoi DGFiP (EdiValidatorService)
- POST /api/edi-edificas/build                       : Génère et archive le fichier `.edi` brut (statut BROUILLON)
- POST /api/edi-edificas/send                        : Contrôle, génère et envoie via JeDeclareAdapter / NetDeclarationAdapter (ENVOYE_ADS)
- GET  /api/edi-edificas/transmissions               : Historique des transmissions & comptes rendus ADS / ACS / ARS
- GET  /api/edi-edificas/transmissions/{id}/download : Téléchargement du fichier `.edi` brut
- POST /api/edi-edificas/transmissions/{id}/sync-ack : Interroge le portail partenaire et met à jour le CR (ACS / ARS)
"""
import json
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy.orm import Session
from ..actor import current_actor_name
from ..auth.context import current_user
from ..database import get_db
from ..models import Company, EdiConfiguration, EdiSoftwareProfile, EdiTransmission
from ..schemas import ApiModel
from ..services.dossier_lifecycle import refuse_if_archived
from ..services.edi.adapters import EdiAdapterTransportError, EdiDepositUnconfirmed, resolve_edi_adapter
from ..services.edi.autack import parse_edi_return_interchange
from ..services.edi.crypto import encrypt_secret
from ..services.edi.edificas_builder import (
    EdificasBuilderService,
    load_edificas_tva_2027_spec,
)
from ..services.edi.transmission_status import (
    STATUS_UNCONFIRMED,
    has_provisional_attestation,
    is_test_file,
    transmission_flags,
    transmission_kind,
)
from ..services.edi.validator import EdiValidatorService
from ..services.paf import append_audit_block

router = APIRouter(prefix="/api/edi-edificas", tags=["Télétransmission EDI EDIFICAS (jedeclare.com / Net-Déclaration)"])

_validator = EdiValidatorService()
_builder = EdificasBuilderService()


class EdiConfigUpsertRequest(ApiModel):
    company_id: Optional[int] = Field(default=None, description="Null = configuration globale Cabinet")
    partner: str = Field(default="JEDECLARE", description="JEDECLARE | NET_DECLARATION")
    environment: str = Field(default="SANDBOX", description="SANDBOX | PRODUCTION")
    endpoint_url: str = ""
    login: str = ""
    password: Optional[str] = None
    sender_siret: str = ""
    partner_number: str = ""
    default_rof_tdfc: str = "IS1"
    default_rof_tva: str = "TVA1"
    editor_name: Optional[str] = None
    software_name: Optional[str] = None
    software_version: Optional[str] = None
    software_revision: Optional[str] = None
    attestation_tdfc: Optional[str] = None
    attestation_tva: Optional[str] = None
    test_indicator: Optional[bool] = None


class EdiValidateBuildRequest(ApiModel):
    company_id: int
    fiscal_year_id: int
    flow_type: str = Field(default="TDFC", description="TDFC | TVA")
    millesime: Optional[int] = None
    selected_forms: Optional[List[str]] = None
    period_label: Optional[str] = None
    period_code: Optional[str] = None
    exigibilite: str = "DEBITS"
    partner_override: Optional[str] = None


class EdiSendRequest(EdiValidateBuildRequest):
    transmission_id: Optional[int] = None


class EdiSyncAckRequest(ApiModel):
    simulate_outcome: Optional[str] = Field(
        default=None,
        description="En mode SANDBOX : ACS (Accepté DGFiP) ou ARS (Rejeté DGFiP)",
    )


def _resolve_active_config(db: Session, company_id: Optional[int]) -> tuple[Optional[EdiConfiguration], str]:
    if company_id is not None:
        specific = (
            db.query(EdiConfiguration)
            .filter(EdiConfiguration.company_id == company_id, EdiConfiguration.is_active == True)  # noqa: E712
            .order_by(EdiConfiguration.updated_at.desc())
            .first()
        )
        if specific:
            return specific, "DOSSIER"
    cabinet = (
        db.query(EdiConfiguration)
        .filter(EdiConfiguration.company_id.is_(None), EdiConfiguration.is_active == True)  # noqa: E712
        .order_by(EdiConfiguration.updated_at.desc())
        .first()
    )
    if cabinet:
        return cabinet, "CABINET"
    return None, "DEFAULT"


def _resolve_software_profile_obj(db: Session, company_id: Optional[int]) -> Optional[EdiSoftwareProfile]:
    if company_id is not None:
        prof = db.query(EdiSoftwareProfile).filter(EdiSoftwareProfile.company_id == company_id).first()
        if prof:
            return prof
    return db.query(EdiSoftwareProfile).filter(EdiSoftwareProfile.company_id.is_(None)).first()


def _serialize_config(
    cfg: Optional[EdiConfiguration],
    scope: str,
    company_id: Optional[int],
    prof: Optional[EdiSoftwareProfile] = None,
) -> dict:
    sw_dict = {
        "editor_name": (prof.editor_name if prof and prof.editor_name else "ZLCOMPTA SAS"),
        "software_name": (prof.software_name if prof and prof.software_name else "ZLCompta"),
        "software_version": (prof.software_version if prof and prof.software_version else "300"),
        "software_revision": (prof.software_revision if prof and prof.software_revision else "01"),
        "attestation_tdfc": (prof.attestation_tdfc if prof and prof.attestation_tdfc else "EN-COURS-TDFC-2027"),
        "attestation_tva": (prof.attestation_tva if prof and prof.attestation_tva else "EN-COURS-TVA-2027"),
        "test_indicator": (bool(prof.test_indicator) if prof is not None else True),
    }
    if not cfg:
        return {
            "id": None,
            "scope": scope,
            "company_id": company_id,
            "partner": "JEDECLARE",
            "environment": "SANDBOX",
            "endpoint_url": "https://ws.jedeclare.com/v2",
            "login": "",
            "has_password": False,
            "sender_siret": "",
            "partner_number": "",
            "default_rof_tdfc": "IS1",
            "default_rof_tva": "TVA1",
            "updated_at": None,
            **sw_dict,
        }
    me = current_user()  # l'identifiant partenaire n'est montré qu'à l'expert-comptable
    return {
        "id": cfg.id,
        "scope": scope,
        "company_id": cfg.company_id,
        "partner": cfg.partner,
        "environment": cfg.environment,
        "endpoint_url": cfg.endpoint_url or (
            "https://ws.jedeclare.com/v2" if cfg.partner == "JEDECLARE" else "https://api.net-declaration.fr/v1"
        ),
        "login": (cfg.login or "") if me is None or me.is_admin else "",
        "has_password": bool(cfg.encrypted_password),
        "sender_siret": cfg.sender_siret or "",
        "partner_number": cfg.partner_number or "",
        "default_rof_tdfc": cfg.default_rof_tdfc or "IS1",
        "default_rof_tva": cfg.default_rof_tva or "TVA1",
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
        **sw_dict,
    }


def _serialize_edificas_tx(tx: EdiTransmission, include_content: bool = False) -> dict:
    try:
        acks = json.loads(tx.ack_history_json or "[]")
    except Exception:
        acks = []
    try:
        rejs = json.loads(tx.rejection_reasons or "[]")
    except Exception:
        rejs = []
    try:
        val_report = json.loads(tx.validation_report_json) if tx.validation_report_json else None
    except Exception:
        val_report = None

    edi_text = tx.edi_content or tx.edifact_payload or ""
    out = {
        "id": tx.id,
        "company_id": tx.company_id,
        "fiscal_year_id": tx.fiscal_year_id,
        "millesime": tx.millesime,
        "procedure": tx.procedure,
        "flow_type": tx.flow_type or ("TVA" if tx.procedure == "EDI-TVA" else "TDFC"),
        "partner": tx.partner or (tx.provider_name or "JEDECLARE").upper(),
        "form_type": tx.form_type,
        "form_code": tx.form_code,
        "period_label": tx.period_label,
        "status": tx.status,
        **transmission_flags(tx),
        "external_tracking_id": tx.external_tracking_id,
        "interchange_ref": tx.interchange_ref,
        "edi_filename": tx.edi_filename or f"{tx.procedure}_{tx.id}.edi",
        "edi_sha256": tx.edi_sha256,
        "edi_size_bytes": len(edi_text.encode("utf-8")),
        "dgfip_message": tx.dgfip_message or "",
        "dgfip_ack_ref": tx.contrl_ack,
        "ack_history": acks,
        "rejection_reasons": rejs,
        "validation_report": val_report,
        "amount_due": float(tx.amount_due or 0.0),
        "submitted_at": tx.submitted_at.isoformat() if tx.submitted_at else None,
        "created_at": tx.created_at.isoformat() if tx.created_at else None,
        "updated_at": tx.updated_at.isoformat() if tx.updated_at else None,
    }
    if include_content:
        out["edi_content"] = edi_text
    return out


@router.get("/config")
def api_get_edi_config(company_id: Optional[int] = Query(None), db: Session = Depends(get_db)):
    cfg, scope = _resolve_active_config(db, company_id)
    prof = _resolve_software_profile_obj(db, company_id)
    return _serialize_config(cfg, scope, company_id, prof)


@router.put("/config")
def api_upsert_edi_config(
    req: EdiConfigUpsertRequest,
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    partner_u = (req.partner or "JEDECLARE").strip().upper()
    if partner_u not in ("JEDECLARE", "NET_DECLARATION"):
        raise HTTPException(status_code=400, detail="Partenaire invalide : utilisez JEDECLARE ou NET_DECLARATION.")
    env_u = (req.environment or "SANDBOX").strip().upper()
    if env_u not in ("SANDBOX", "PRODUCTION"):
        raise HTTPException(status_code=400, detail="Environnement invalide : utilisez SANDBOX ou PRODUCTION.")

    if req.company_id is not None:
        comp = db.query(Company).filter(Company.id == req.company_id).first()
        if not comp:
            raise HTTPException(status_code=404, detail="Dossier introuvable.")
        existing = db.query(EdiConfiguration).filter(EdiConfiguration.company_id == req.company_id).first()
    else:
        existing = db.query(EdiConfiguration).filter(EdiConfiguration.company_id.is_(None)).first()

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    default_url = "https://ws.jedeclare.com/v2" if partner_u == "JEDECLARE" else "https://api.net-declaration.fr/v1"
    endpoint = (req.endpoint_url or "").strip() or default_url

    if existing:
        existing.partner = partner_u
        existing.environment = env_u
        existing.endpoint_url = endpoint
        existing.login = (req.login or "").strip()
        if req.password is not None and req.password != "":
            existing.encrypted_password = encrypt_secret(req.password)
        existing.sender_siret = (req.sender_siret or "").strip()
        existing.partner_number = (req.partner_number or "").strip()
        existing.default_rof_tdfc = (req.default_rof_tdfc or "IS1").strip()
        existing.default_rof_tva = (req.default_rof_tva or "TVA1").strip()
        existing.updated_at = now_naive
        cfg = existing
    else:
        cfg = EdiConfiguration(
            company_id=req.company_id,
            partner=partner_u,
            environment=env_u,
            endpoint_url=endpoint,
            login=(req.login or "").strip(),
            encrypted_password=encrypt_secret(req.password) if req.password else "",
            sender_siret=(req.sender_siret or "").strip(),
            partner_number=(req.partner_number or "").strip(),
            default_rof_tdfc=(req.default_rof_tdfc or "IS1").strip(),
            default_rof_tva=(req.default_rof_tva or "TVA1").strip(),
            is_active=True,
            created_at=now_naive,
            updated_at=now_naive,
        )
        db.add(cfg)
    db.commit()
    db.refresh(cfg)

    # Upsert profil logiciel / attestation EDIFICAS (RFF+AUM / AUN / AUO)
    has_sw_fields = any(
        getattr(req, f) is not None
        for f in (
            "editor_name",
            "software_name",
            "software_version",
            "software_revision",
            "attestation_tdfc",
            "attestation_tva",
            "test_indicator",
        )
    )
    prof_q = db.query(EdiSoftwareProfile).filter(
        EdiSoftwareProfile.company_id == req.company_id
        if req.company_id is not None
        else EdiSoftwareProfile.company_id.is_(None)
    )
    prof = prof_q.first()
    if has_sw_fields:
        if not prof:
            prof = EdiSoftwareProfile(company_id=req.company_id)
            db.add(prof)
        if req.editor_name is not None:
            prof.editor_name = req.editor_name.strip() or "ZLCOMPTA SAS"
        if req.software_name is not None:
            prof.software_name = req.software_name.strip() or "ZLCompta"
        if req.software_version is not None:
            prof.software_version = req.software_version.strip() or "300"
        if req.software_revision is not None:
            prof.software_revision = req.software_revision.strip() or "01"
        if req.attestation_tdfc is not None:
            prof.attestation_tdfc = req.attestation_tdfc.strip() or "EN-COURS-TDFC-2027"
        if req.attestation_tva is not None:
            prof.attestation_tva = req.attestation_tva.strip() or "EN-COURS-TVA-2027"
        if req.test_indicator is not None:
            prof.test_indicator = bool(req.test_indicator)
        prof.updated_at = now_naive
        db.commit()
        db.refresh(prof)
    elif not prof:
        prof = _resolve_software_profile_obj(db, req.company_id)

    if req.company_id is not None:
        append_audit_block(
            db=db,
            company_id=req.company_id,
            event_type="EDI_CONFIG_UPDATED",
            reference=f"{partner_u}:{env_u}",
            payload={
                "partner": partner_u,
                "environment": env_u,
                "sender_siret": cfg.sender_siret,
                "has_password": bool(cfg.encrypted_password),
                "attestation_tva": prof.attestation_tva if prof else None,
                "attestation_tdfc": prof.attestation_tdfc if prof else None,
            },
            actor_name=current_actor_name(x_zl_actor),
        )
        db.commit()

    scope = "DOSSIER" if cfg.company_id is not None else "CABINET"
    return _serialize_config(cfg, scope, cfg.company_id, prof)


@router.post("/validate")
def api_validate_edificas(req: EdiValidateBuildRequest, db: Session = Depends(get_db)):
    cfg, scope = _resolve_active_config(db, req.company_id)
    flow_u = (req.flow_type or "TDFC").strip().upper()
    if flow_u == "TVA":
        report = _validator.validate_tva(
            db=db,
            company_id=req.company_id,
            fiscal_year_id=req.fiscal_year_id,
            config=cfg,
            period_label=req.period_label,
            period_code=req.period_code,
            exigibilite=req.exigibilite,
        )
    elif flow_u == "TDFC":
        report = _validator.validate_tdfc(
            db=db,
            company_id=req.company_id,
            fiscal_year_id=req.fiscal_year_id,
            config=cfg,
            selected_forms=req.selected_forms,
            millesime=req.millesime,
        )
    else:
        raise HTTPException(status_code=400, detail=f"Type de flux inconnu : '{req.flow_type}' (attendu TDFC ou TVA).")

    return {
        **report,
        "config": _serialize_config(cfg, scope, req.company_id),
    }


@router.post("/build")
def api_build_edificas_draft(req: EdiValidateBuildRequest, db: Session = Depends(get_db)):
    """Valide et génère le fichier `.edi` EDIFICAS en base au statut `BROUILLON`."""
    cfg, _scope = _resolve_active_config(db, req.company_id)
    flow_u = (req.flow_type or "TDFC").strip().upper()
    if flow_u == "TVA":
        built = _builder.build_tva_edi(
            db=db,
            company_id=req.company_id,
            fiscal_year_id=req.fiscal_year_id,
            config=cfg,
            period_label=req.period_label,
            period_code=req.period_code,
            exigibilite=req.exigibilite,
            validate=True,
        )
    elif flow_u == "TDFC":
        built = _builder.build_tdfc_edi(
            db=db,
            company_id=req.company_id,
            fiscal_year_id=req.fiscal_year_id,
            config=cfg,
            selected_forms=req.selected_forms,
            millesime=req.millesime,
            validate=True,
        )
    else:
        raise HTTPException(status_code=400, detail=f"Type de flux inconnu : '{req.flow_type}'.")

    partner_code = (req.partner_override or (cfg.partner if cfg else "JEDECLARE") or "JEDECLARE").strip().upper()
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)

    tx = EdiTransmission(
        company_id=req.company_id,
        fiscal_year_id=req.fiscal_year_id,
        millesime=built["millesime"],
        procedure=f"EDI-{flow_u}",
        flow_type=flow_u,
        partner=partner_code,
        provider_name=partner_code.lower(),
        form_type=built["form_type"],
        form_code=built["form_code_summary"],
        period_label=built["period_label"],
        status="BROUILLON",
        interchange_ref=built["interchange_ref"],
        edifact_payload=built["content"],
        edi_filename=built["filename"],
        edi_content=built["content"],
        edi_sha256=built["sha256"],
        dgfip_message=f"Fichier {built['filename']} généré ({built['segment_count']} segments EDIFICAS) — prêt à télétransmettre.",
        ack_history_json="[]",
        validation_report_json=json.dumps(built["validation_report"], ensure_ascii=False),
        amount_due=float(built.get("amount_due", 0.0)),
        created_at=now_naive,
        updated_at=now_naive,
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)

    return {
        "transmission": _serialize_edificas_tx(tx, include_content=True),
        "segment_count": built["segment_count"],
        "forms_included": built["forms_included"],
    }


@router.post("/send")
def api_send_edificas(
    req: EdiSendRequest,
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Contrôle, génère le fichier `.edi` EDIFICAS et transmet au partenaire configuré (jedeclare.com / Net-Déclaration)."""
    refuse_if_archived(db, req.company_id)
    cfg, _scope = _resolve_active_config(db, req.company_id)
    flow_u = (req.flow_type or "TDFC").strip().upper()

    if req.transmission_id:
        tx = (
            db.query(EdiTransmission)
            .filter(EdiTransmission.id == req.transmission_id, EdiTransmission.company_id == req.company_id)
            .first()
        )
        if not tx:
            raise HTTPException(status_code=404, detail="Brouillon EDI introuvable.")
        # Re-valider avant envoi effectif
        val_rep = (
            _validator.validate_tva(
                db, req.company_id, req.fiscal_year_id, config=cfg, period_label=req.period_label,
                period_code=req.period_code, exigibilite=req.exigibilite,
            )
            if (tx.flow_type or flow_u) == "TVA"
            else _validator.validate_tdfc(
                db, req.company_id, req.fiscal_year_id, config=cfg, selected_forms=req.selected_forms, millesime=req.millesime
            )
        )
        if not val_rep["is_valid"]:
            msgs = "; ".join(f"[{e['code']}] {e['label']}" for e in val_rep["blocking_errors"])
            raise HTTPException(status_code=422, detail=f"Envoi EDI bloqué : {msgs}")
        filename = tx.edi_filename or f"{tx.procedure}_{tx.id}.edi"
        edi_content = tx.edi_content or tx.edifact_payload
        flow_u = tx.flow_type or flow_u
        tx.validation_report_json = json.dumps(val_rep, ensure_ascii=False)
    else:
        if flow_u == "TVA":
            built = _builder.build_tva_edi(
                db=db,
                company_id=req.company_id,
                fiscal_year_id=req.fiscal_year_id,
                config=cfg,
                period_label=req.period_label,
                period_code=req.period_code,
                exigibilite=req.exigibilite,
                validate=True,
            )
        elif flow_u == "TDFC":
            built = _builder.build_tdfc_edi(
                db=db,
                company_id=req.company_id,
                fiscal_year_id=req.fiscal_year_id,
                config=cfg,
                selected_forms=req.selected_forms,
                millesime=req.millesime,
                validate=True,
            )
        else:
            raise HTTPException(status_code=400, detail=f"Type de flux inconnu : '{req.flow_type}'.")

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        tx = EdiTransmission(
            company_id=req.company_id,
            fiscal_year_id=req.fiscal_year_id,
            millesime=built["millesime"],
            procedure=f"EDI-{flow_u}",
            flow_type=flow_u,
            form_type=built["form_type"],
            form_code=built["form_code_summary"],
            period_label=built["period_label"],
            status="BROUILLON",
            interchange_ref=built["interchange_ref"],
            edifact_payload=built["content"],
            edi_filename=built["filename"],
            edi_content=built["content"],
            edi_sha256=built["sha256"],
            ack_history_json="[]",
            validation_report_json=json.dumps(built["validation_report"], ensure_ascii=False),
            amount_due=float(built.get("amount_due", 0.0)),
            created_at=now_naive,
            updated_at=now_naive,
        )
        db.add(tx)
        db.flush()
        filename = built["filename"]
        edi_content = built["content"]

    if cfg is not None and cfg.environment == "PRODUCTION" and has_provisional_attestation(edi_content) and not is_test_file(edi_content):
        raise HTTPException(
            status_code=422,
            detail="Envoi réel impossible : le numéro d'attestation EDIFICAS est provisoire (EN-COURS). Renseignez le numéro officiel "
            "dans la configuration EDI, ou activez l'indicateur de test. Rien n'a été envoyé.",
        )

    try:
        adapter = resolve_edi_adapter(cfg, partner_override=req.partner_override)
        send_res = adapter.send_edi_file(
            flow_type=flow_u,
            filename=filename,
            edi_content=edi_content,
            metadata={"company_id": req.company_id, "fiscal_year_id": req.fiscal_year_id},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except EdiDepositUnconfirmed as exc:
        # Garder la trace de l'essai : le fichier est peut-être arrivé, le renvoyer sans vérifier déclarerait deux fois
        tx.status = STATUS_UNCONFIRMED
        tx.dgfip_message = str(exc)
        tx.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        append_audit_block(
            db=db,
            company_id=req.company_id,
            event_type="EDI_EDIFICAS_UNCONFIRMED",
            reference=filename,
            payload={"transmission_id": tx.id, "flow_type": flow_u, "edi_sha256": tx.edi_sha256, "status": tx.status, "motif": str(exc)},
            actor_name=current_actor_name(x_zl_actor),
        )
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc))
    except EdiAdapterTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    acks = json.loads(tx.ack_history_json or "[]")
    acks.append(send_res.ack.to_dict())

    tx.partner = send_res.partner
    tx.provider_name = send_res.partner.lower()
    tx.external_tracking_id = send_res.external_tracking_id
    tx.status = send_res.status  # ENVOYE_ADS
    tx.dgfip_message = send_res.ack.message
    tx.contrl_ack = send_res.ack.dgfip_ref
    tx.ack_history_json = json.dumps(acks, ensure_ascii=False)
    tx.submitted_at = now_naive
    tx.updated_at = now_naive
    db.commit()
    db.refresh(tx)

    append_audit_block(
        db=db,
        company_id=req.company_id,
        event_type="EDI_EDIFICAS_SEND",
        reference=send_res.external_tracking_id,
        payload={
            "transmission_id": tx.id,
            "flow_type": flow_u,
            "partner": send_res.partner,
            "filename": filename,
            "edi_sha256": tx.edi_sha256,
            "status": tx.status,
            "nature": transmission_kind(tx),
        },
        actor_name=current_actor_name(x_zl_actor),
    )
    db.commit()

    return {
        "transmission": _serialize_edificas_tx(tx, include_content=True),
    }


@router.get("/transmissions")
def api_list_edificas_transmissions(
    company_id: int = Query(...),
    flow_type: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(EdiTransmission).filter(
        EdiTransmission.company_id == company_id,
        EdiTransmission.edi_filename.isnot(None),
    )
    if flow_type:
        q = q.filter(EdiTransmission.flow_type == flow_type.strip().upper())
    rows = q.order_by(EdiTransmission.created_at.desc(), EdiTransmission.id.desc()).all()
    return [_serialize_edificas_tx(r, include_content=False) for r in rows]


@router.get("/transmissions/{tx_id}/download")
def api_download_edificas_file(tx_id: int, db: Session = Depends(get_db)):
    tx = db.query(EdiTransmission).filter(EdiTransmission.id == tx_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Télétransmission introuvable.")
    content = tx.edi_content or tx.edifact_payload
    if not content:
        raise HTTPException(status_code=404, detail="Aucun fichier .edi généré pour cette transmission.")
    filename = tx.edi_filename or f"{tx.procedure}_{tx.id}.edi"
    return Response(
        content=content.encode("iso-8859-15", errors="replace"),
        media_type="text/plain; charset=iso-8859-15",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/spec-2027")
def api_edificas_spec_2027():
    """Retourne les métadonnées du référentiel officiel EDIFICAS 2027 chargé (ET27V05 & 3310-CA3 2027)."""
    spec = load_edificas_tva_2027_spec()
    return {
        "millesime": spec.get("millesime", 2027),
        "source_spec": spec.get("source_spec", ""),
        "protocol": spec.get("protocol", {}),
        "ca3_dictionary_count": spec.get("ca3_full_dictionary_count", 0),
        "t_identif_fields": list((spec.get("t_identif_codes") or {}).keys()),
    }


@router.post("/verify-return")
async def api_verify_edificas_return(
    file: UploadFile = File(...),
    transmission_id: Optional[int] = Query(None),
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Importe un fichier retour `.edi` (CONTRL / INFENT CR TR2701), vérifie la signature AUTACK RSA-SHA256 et met à jour la transmission."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Fichier retour .edi vide.")

    parsed = parse_edi_return_interchange(raw_bytes)
    updated_tx = None

    if transmission_id is not None:
        tx = db.query(EdiTransmission).filter(EdiTransmission.id == transmission_id).first()
        if not tx:
            raise HTTPException(status_code=404, detail="Transmission EDI introuvable.")
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        acks = json.loads(tx.ack_history_json or "[]")
        acks.append({
            "ack_type": "ACS" if parsed["status"] == "ACCEPTE_ACS" else ("ARS" if parsed["status"] == "REJETE_ARS" else "ADS"),
            "status": parsed["status"],
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "dgfip_ref": parsed.get("original_interchange_ref") or file.filename,
            "message": f"{parsed['summary']} | AUTACK: {parsed['autack'].get('detail', '')}",
            "rejection_reasons": parsed.get("errors", []),
        })
        tx.status = parsed["status"]
        tx.dgfip_message = parsed["summary"]
        if parsed.get("original_interchange_ref"):
            tx.contrl_ack = parsed["original_interchange_ref"]
        if parsed.get("errors"):
            tx.rejection_reasons = json.dumps(parsed["errors"], ensure_ascii=False)
        tx.ack_history_json = json.dumps(acks, ensure_ascii=False)
        tx.updated_at = now_naive
        db.commit()
        db.refresh(tx)

        append_audit_block(
            db=db,
            company_id=tx.company_id,
            event_type="EDI_RETURN_VERIFIED",
            reference=parsed.get("original_interchange_ref") or f"TX-{tx.id}",
            payload={
                "transmission_id": tx.id,
                "return_type": parsed["return_type"],
                "status": parsed["status"],
                "autack_valid": parsed["autack"].get("valid"),
            },
            actor_name=current_actor_name(x_zl_actor),
        )
        db.commit()
        updated_tx = _serialize_edificas_tx(tx, include_content=False)

    return {
        "parsed": parsed,
        "transmission": updated_tx,
    }


@router.post("/transmissions/{tx_id}/sync-ack")
def api_sync_edificas_ack(
    tx_id: int,
    req: EdiSyncAckRequest = EdiSyncAckRequest(),
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Interroge le WebService partenaire (jedeclare.com / Net-Déclaration) et met à jour le compte rendu (ADS / ACS / ARS)."""
    tx = db.query(EdiTransmission).filter(EdiTransmission.id == tx_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Télétransmission introuvable.")
    if not tx.external_tracking_id:
        raise HTTPException(status_code=400, detail="Ce brouillon n'a pas encore été envoyé au partenaire EDI.")

    cfg, _scope = _resolve_active_config(db, tx.company_id)
    try:
        adapter = resolve_edi_adapter(cfg, partner_override=tx.partner)
        ack = adapter.fetch_acknowledgements(
            external_tracking_id=tx.external_tracking_id,
            flow_type=tx.flow_type or "TDFC",
            simulate_outcome=req.simulate_outcome,
        )
    except EdiAdapterTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    acks = json.loads(tx.ack_history_json or "[]")
    acks.append(ack.to_dict())

    tx.status = ack.status
    tx.dgfip_message = ack.message
    if ack.dgfip_ref:
        tx.contrl_ack = ack.dgfip_ref
    if ack.rejection_reasons:
        tx.rejection_reasons = json.dumps(ack.rejection_reasons, ensure_ascii=False)
    tx.ack_history_json = json.dumps(acks, ensure_ascii=False)
    tx.updated_at = now_naive
    db.commit()
    db.refresh(tx)

    append_audit_block(
        db=db,
        company_id=tx.company_id,
        event_type="EDI_EDIFICAS_ACK",
        reference=tx.external_tracking_id,
        payload={
            "transmission_id": tx.id,
            "ack_type": ack.ack_type,
            "status": tx.status,
            "dgfip_ref": ack.dgfip_ref,
        },
        actor_name=current_actor_name(x_zl_actor),
    )
    db.commit()

    return {
        "ack": ack.to_dict(),
        "transmission": _serialize_edificas_tx(tx, include_content=False),
    }
