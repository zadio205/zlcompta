"""
Routeur FastAPI du module CRM Cabinet (portage intégral du CRM MZC-Expert pour ZLCompta).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    CommercialDoc,
    Company,
    CrmActivity,
    CrmAutomationExecution,
    CrmAutomationRule,
    CrmOpportunity,
    CrmOpportunityHistory,
    CrmOpportunityQuote,
    CrmPipelineStage,
    CrmProposition,
    CrmProspect,
    CrmReclamation,
    CrmTask,
    ThirdParty,
)
from ..schemas import ApiModel
from ..services.crm_billing import next_doc_number
from ..services.crm_mzc import (
    _serialize_opportunity,
    _serialize_proposition,
    _serialize_prospect,
    _serialize_stage,
    _user_map,
    anonymize_prospect_rgpd,
    compute_client_risks,
    convert_prospect_to_client,
    decide_proposition,
    ensure_default_stages,
    find_conversion_candidates,
    generate_proposition_pdf,
    get_crm_dashboard,
    get_pipeline_overview,
    import_prospects_csv,
    list_prospects,
    move_opportunity_stage,
    seed_crm_demo_for_company,
    trigger_crm_event,
)
from ..services.tva import normal_vat_rate

router = APIRouter(prefix="/api/companies/{company_id}/crm", tags=["CRM Cabinet (MZC)"])


# ---------------------------------------------------------------------------
# Schémas Pydantic
# ---------------------------------------------------------------------------

class ProspectIn(ApiModel):
    raison_sociale: str
    siren: str = ""
    siret: str = ""
    forme_juridique: str = ""
    naf: str = ""
    adresse: str = ""
    code_postal: str = ""
    ville: str = ""
    territoire: str = "FRM"
    email: str = ""
    telephone: str = ""
    contact_nom: str = ""
    contact_fonction: str = ""
    contact_email: str = ""
    origine: str = "autre"
    qualification: str = "froid"
    statut: str = "actif"
    responsable_id: Optional[int] = None
    notes: str = ""


class ConvertProspectIn(ApiModel):
    existing_third_party_id: Optional[int] = None


class StageItemIn(ApiModel):
    id: Optional[int] = None
    nom: str
    ordre: int = 10
    probabilite: int = 25
    nature: str = "en_cours"
    active: bool = True


class StagesBulkIn(ApiModel):
    stages: List[StageItemIn]


class OpportunityIn(ApiModel):
    prospect_id: int
    stage_id: int
    titre: str
    montant_ht: float = 0.0
    probabilite: int = 25
    date_prevue: Optional[date] = None
    responsable_id: Optional[int] = None


class MoveOpportunityIn(ApiModel):
    stage_id: int


class PropositionLineIn(ApiModel):
    type: str = "tenue"
    libelle: str = ""
    honoraires: float = 0.0


class PropositionIn(ApiModel):
    prospect_id: Optional[int] = None
    third_party_id: Optional[int] = None
    opportunity_id: Optional[int] = None
    titre: str
    date_proposition: date
    validite: Optional[date] = None
    lignes: List[PropositionLineIn] = []
    periodicite: str = "mensuelle"
    taux_horaire: Optional[float] = None
    statut: str = "brouillon"
    responsable_id: Optional[int] = None
    notes: str = ""


class DecidePropositionIn(ApiModel):
    accepted: bool
    motif_refus: str = ""


class PropositionToDocIn(ApiModel):
    fiscal_year_id: int
    doc_type: str = "FACTURE"


class ActivityIn(ApiModel):
    prospect_id: Optional[int] = None
    third_party_id: Optional[int] = None
    type_activite: str = "appel"
    sens: str = "sortant"
    objet: str
    contenu: str = ""
    debut: Optional[datetime] = None
    fin: Optional[datetime] = None
    lieu: str = ""
    participants: List[int] = []
    visibilite: str = "interne"
    created_by_id: Optional[int] = None


class TaskIn(ApiModel):
    prospect_id: Optional[int] = None
    third_party_id: Optional[int] = None
    titre: str
    description: str = ""
    echeance: Optional[date] = None
    rappel_le: Optional[date] = None
    priorite: str = "normale"
    assigne_id: Optional[int] = None


class TaskPatchIn(ApiModel):
    titre: Optional[str] = None
    description: Optional[str] = None
    echeance: Optional[date] = None
    rappel_le: Optional[date] = None
    priorite: Optional[str] = None
    statut: Optional[str] = None
    fait: Optional[bool] = None
    assigne_id: Optional[int] = None


class ReclamationIn(ApiModel):
    third_party_id: int
    objet: str
    description: str = ""
    gravite: str = "moyenne"
    responsable_id: Optional[int] = None


class ReclamationPatchIn(ApiModel):
    statut: Optional[str] = None
    gravite: Optional[str] = None
    resolution: Optional[str] = None
    responsable_id: Optional[int] = None


class AutomationRuleIn(ApiModel):
    nom: str
    declencheur: str
    conditions: List[Dict[str, Any]] = []
    action: str = "notifier"
    destinataire: str = "responsable"
    membre_id: Optional[int] = None
    parametres: Dict[str, Any] = {}
    delai_minutes: int = 0
    actif: bool = True


class ToggleRuleIn(ApiModel):
    actif: bool


class DecideExecutionIn(ApiModel):
    accepted: bool
    objet: str = ""
    texte: str = ""


class SendReminderIn(ApiModel):
    doc_id: int
    destinataire: str = ""
    objet: str = ""
    message: str = ""


def _ensure_company(db: Session, company_id: int) -> Company:
    c = db.query(Company).filter(Company.id == company_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Dossier entreprise introuvable.")
    # Auto-seed étapes par défaut (et démo CRM si c'est un dossier démo existant pré-migration)
    ensure_default_stages(db, company_id)
    if c.siren in ("892451203", "914782310"):
        seed_crm_demo_for_company(db, company_id)
    return c


# ---------------------------------------------------------------------------
# 1. Tableau de bord
# ---------------------------------------------------------------------------

@router.get("/dashboard")
def api_crm_dashboard(
    company_id: int,
    fiscal_year_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    responsable_id: Optional[int] = Query(default=None),
    inactive_days: int = Query(default=90, ge=7, le=365),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return get_crm_dashboard(
        db,
        company_id,
        fiscal_year_id=fiscal_year_id,
        date_from=date_from,
        date_to=date_to,
        responsable_id=responsable_id,
        inactive_days=inactive_days,
    )


# ---------------------------------------------------------------------------
# 2. Prospects
# ---------------------------------------------------------------------------

@router.get("/prospects")
def api_list_prospects(
    company_id: int,
    search: str = Query(default=""),
    statut: str = Query(default=""),
    qualification: str = Query(default=""),
    responsable_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return list_prospects(db, company_id, search=search, statut=statut, qualification=qualification, responsable_id=responsable_id)


@router.post("/prospects")
def api_create_prospect(
    company_id: int,
    payload: ProspectIn,
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    if not payload.raison_sociale.strip():
        raise HTTPException(status_code=400, detail="La raison sociale est obligatoire.")
    p = CrmProspect(company_id=company_id, **payload.model_dump())
    p.raison_sociale = p.raison_sociale.strip()
    db.add(p)
    db.flush()
    trigger_crm_event(
        db,
        company_id,
        "prospect_cree",
        {
            "nom": p.raison_sociale,
            "email": p.contact_email or p.email,
            "prospect_id": p.id,
        },
        responsable_id=p.responsable_id,
    )
    db.commit()
    db.refresh(p)
    return _serialize_prospect(p, _user_map(db))


@router.put("/prospects/{prospect_id}")
def api_update_prospect(
    company_id: int,
    prospect_id: int,
    payload: ProspectIn,
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    p = db.query(CrmProspect).filter(CrmProspect.id == prospect_id, CrmProspect.company_id == company_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    if p.statut == "converti":
        raise HTTPException(status_code=400, detail="Un prospect converti en client n'est plus modifiable.")
    for k, v in payload.model_dump().items():
        setattr(p, k, v)
    p.raison_sociale = p.raison_sociale.strip()
    p.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(p)
    return _serialize_prospect(p, _user_map(db))


@router.delete("/prospects/{prospect_id}")
def api_delete_prospect(company_id: int, prospect_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    p = db.query(CrmProspect).filter(CrmProspect.id == prospect_id, CrmProspect.company_id == company_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    owned = [i for (i,) in db.query(CrmOpportunity.id).filter(CrmOpportunity.prospect_id == prospect_id)]
    for attached in (CrmOpportunityHistory, CrmOpportunityQuote):
        db.query(attached).filter(attached.opportunity_id.in_(owned)).delete(synchronize_session=False)
    db.query(CrmOpportunity).filter(CrmOpportunity.prospect_id == prospect_id).delete()
    db.query(CrmActivity).filter(CrmActivity.prospect_id == prospect_id).delete()
    db.query(CrmTask).filter(CrmTask.prospect_id == prospect_id).delete()
    db.query(CrmProposition).filter(CrmProposition.prospect_id == prospect_id).delete()
    db.delete(p)
    db.commit()
    return {"status": "deleted", "prospect_id": prospect_id}


@router.get("/prospects/{prospect_id}/candidates")
def api_prospect_candidates(company_id: int, prospect_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    p = db.query(CrmProspect).filter(CrmProspect.id == prospect_id, CrmProspect.company_id == company_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    return {"candidates": find_conversion_candidates(db, company_id, p)}


@router.post("/prospects/{prospect_id}/convert")
def api_convert_prospect(
    company_id: int,
    prospect_id: int,
    payload: ConvertProspectIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return convert_prospect_to_client(
        db,
        company_id,
        prospect_id,
        existing_third_party_id=payload.existing_third_party_id,
        actor=x_zl_actor,
    )


@router.post("/prospects/{prospect_id}/anonymize")
def api_anonymize_prospect(
    company_id: int,
    prospect_id: int,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return anonymize_prospect_rgpd(db, company_id, prospect_id, actor=x_zl_actor)


@router.post("/prospects/import")
async def api_import_prospects(
    company_id: int,
    file: UploadFile = File(...),
    default_user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    raw = await file.read()
    return import_prospects_csv(db, company_id, raw, file.filename or "prospects.csv", default_user_id=default_user_id)


# ---------------------------------------------------------------------------
# 3. Pipeline Kanban & Opportunités
# ---------------------------------------------------------------------------

@router.get("/pipeline")
def api_get_pipeline(
    company_id: int,
    responsable_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return get_pipeline_overview(db, company_id, responsable_id=responsable_id)


@router.put("/pipeline/stages")
def api_save_stages(company_id: int, payload: StagesBulkIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    for item in payload.stages:
        if not item.nom.strip():
            raise HTTPException(status_code=400, detail="Chaque étape doit avoir un nom.")
        if item.id:
            st = db.query(CrmPipelineStage).filter(CrmPipelineStage.id == item.id, CrmPipelineStage.company_id == company_id).first()
            if st:
                st.nom = item.nom.strip()
                st.ordre = item.ordre
                st.probabilite = max(0, min(100, item.probabilite))
                st.nature = item.nature
                st.active = item.active
        else:
            db.add(
                CrmPipelineStage(
                    company_id=company_id,
                    nom=item.nom.strip(),
                    ordre=item.ordre,
                    probabilite=max(0, min(100, item.probabilite)),
                    nature=item.nature,
                    active=item.active,
                )
            )
    db.commit()
    return {"stages": [_serialize_stage(s) for s in ensure_default_stages(db, company_id)]}


@router.delete("/pipeline/stages/{stage_id}")
def api_delete_stage(company_id: int, stage_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    st = db.query(CrmPipelineStage).filter(CrmPipelineStage.id == stage_id, CrmPipelineStage.company_id == company_id).first()
    if not st:
        raise HTTPException(status_code=404, detail="Étape introuvable.")
    used = db.query(CrmOpportunity).filter(CrmOpportunity.stage_id == stage_id).count()
    if used > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Impossible de supprimer cette étape : {used} opportunité(s) y sont rattachées. Désactivez-la à la place.",
        )
    db.delete(st)
    db.commit()
    return {"status": "deleted"}


@router.get("/opportunities")
def api_list_opportunities(
    company_id: int,
    prospect_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    stages = ensure_default_stages(db, company_id)
    smap = {s.id: s for s in stages}
    umap = _user_map(db)
    pmap = {p.id: p for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    q = db.query(CrmOpportunity).filter(CrmOpportunity.company_id == company_id)
    if prospect_id:
        q = q.filter(CrmOpportunity.prospect_id == prospect_id)
    opps = q.order_by(CrmOpportunity.created_at.desc()).all()
    hist = (
        db.query(CrmOpportunityHistory)
        .filter(CrmOpportunityHistory.opportunity_id.in_([o.id for o in opps] or [-1]))
        .order_by(CrmOpportunityHistory.changed_at.desc())
        .all()
    )
    hmap: Dict[int, List[CrmOpportunityHistory]] = {}
    for h in hist:
        hmap.setdefault(h.opportunity_id, []).append(h)
    return [_serialize_opportunity(o, pmap, smap, umap, hmap.get(o.id, [])) for o in opps]


@router.post("/opportunities")
def api_create_opportunity(
    company_id: int,
    payload: OpportunityIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    p = db.query(CrmProspect).filter(CrmProspect.id == payload.prospect_id, CrmProspect.company_id == company_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    st = db.query(CrmPipelineStage).filter(CrmPipelineStage.id == payload.stage_id, CrmPipelineStage.company_id == company_id).first()
    if not st:
        raise HTTPException(status_code=404, detail="Étape pipeline introuvable.")

    o = CrmOpportunity(
        company_id=company_id,
        prospect_id=p.id,
        stage_id=st.id,
        titre=payload.titre.strip(),
        montant_ht=round(float(payload.montant_ht or 0), 2),
        probabilite=max(0, min(100, payload.probabilite)),
        date_prevue=payload.date_prevue,
        responsable_id=payload.responsable_id or p.responsable_id,
    )
    db.add(o)
    db.flush()
    db.add(
        CrmOpportunityHistory(
            opportunity_id=o.id,
            stage_before_id=None,
            stage_after_id=st.id,
            actor_name=x_zl_actor,
        )
    )
    db.commit()
    db.refresh(o)
    smap = {s.id: s for s in ensure_default_stages(db, company_id)}
    return _serialize_opportunity(o, {p.id: p}, smap, _user_map(db))


@router.post("/opportunities/{opp_id}/move")
def api_move_opportunity(
    company_id: int,
    opp_id: int,
    payload: MoveOpportunityIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return move_opportunity_stage(db, company_id, opp_id, payload.stage_id, actor=x_zl_actor)


@router.delete("/opportunities/{opp_id}")
def api_delete_opportunity(company_id: int, opp_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    o = db.query(CrmOpportunity).filter(CrmOpportunity.id == opp_id, CrmOpportunity.company_id == company_id).first()
    if not o:
        raise HTTPException(status_code=404, detail="Opportunité introuvable.")
    db.query(CrmOpportunityHistory).filter(CrmOpportunityHistory.opportunity_id == opp_id).delete()
    db.query(CrmOpportunityQuote).filter(CrmOpportunityQuote.opportunity_id == opp_id).delete()
    db.delete(o)
    db.commit()
    return {"status": "deleted"}


# ---------------------------------------------------------------------------
# 4. Propositions commerciales
# ---------------------------------------------------------------------------

@router.get("/propositions")
def api_list_propositions(
    company_id: int,
    prospect_id: Optional[int] = Query(default=None),
    third_party_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    q = db.query(CrmProposition).filter(CrmProposition.company_id == company_id)
    if prospect_id:
        q = q.filter(CrmProposition.prospect_id == prospect_id)
    if third_party_id:
        q = q.filter(CrmProposition.third_party_id == third_party_id)
    rows = q.order_by(CrmProposition.date_proposition.desc(), CrmProposition.id.desc()).all()
    pmap = {p.id: p for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    tpmap = {t.id: t for t in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
    umap = _user_map(db)
    return [_serialize_proposition(r, pmap, tpmap, umap) for r in rows]


@router.post("/propositions")
def api_create_proposition(company_id: int, payload: PropositionIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    if not payload.prospect_id and not payload.third_party_id:
        raise HTTPException(status_code=400, detail="Choisissez un prospect ou un client destinataire.")
    lignes = [l.model_dump() for l in payload.lignes]
    total_ht = round(sum(float(l.get("honoraires") or 0) for l in lignes), 2)
    pr = CrmProposition(
        company_id=company_id,
        prospect_id=payload.prospect_id,
        third_party_id=payload.third_party_id,
        opportunity_id=payload.opportunity_id,
        titre=payload.titre.strip(),
        date_proposition=payload.date_proposition,
        validite=payload.validite,
        lignes_json=json.dumps(lignes, ensure_ascii=False),
        total_ht=total_ht,
        periodicite=payload.periodicite,
        taux_horaire=payload.taux_horaire,
        statut=payload.statut if payload.statut in ("brouillon", "envoyee") else "brouillon",
        responsable_id=payload.responsable_id,
        notes=payload.notes,
        envoyee_le=datetime.utcnow() if payload.statut == "envoyee" else None,
    )
    db.add(pr)
    db.flush()
    if pr.statut == "envoyee":
        dest_nom, dest_email = _resolve_dest(db, pr.prospect_id, pr.third_party_id)
        trigger_crm_event(
            db,
            company_id,
            "proposition_envoyee",
            {"nom": dest_nom, "email": dest_email, "titre": pr.titre, "montant": total_ht, "prospect_id": pr.prospect_id, "third_party_id": pr.third_party_id},
            responsable_id=pr.responsable_id,
        )
    db.commit()
    db.refresh(pr)
    pmap = {p.id: p for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    tpmap = {t.id: t for t in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
    return _serialize_proposition(pr, pmap, tpmap, _user_map(db))


def _resolve_dest(db: Session, prospect_id: Optional[int], third_party_id: Optional[int]) -> tuple[str, str]:
    if third_party_id:
        tp = db.query(ThirdParty).filter(ThirdParty.id == third_party_id).first()
        if tp:
            return tp.name, tp.email or ""
    if prospect_id:
        p = db.query(CrmProspect).filter(CrmProspect.id == prospect_id).first()
        if p:
            return p.raison_sociale, (p.contact_email or p.email or "")
    return "", ""


@router.put("/propositions/{prop_id}")
def api_update_proposition(company_id: int, prop_id: int, payload: PropositionIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    pr = db.query(CrmProposition).filter(CrmProposition.id == prop_id, CrmProposition.company_id == company_id).first()
    if not pr:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    if pr.statut in ("acceptee", "refusee"):
        raise HTTPException(status_code=400, detail="Une proposition clôturée n'est plus modifiable.")

    was_draft = pr.statut == "brouillon"
    lignes = [l.model_dump() for l in payload.lignes]
    total_ht = round(sum(float(l.get("honoraires") or 0) for l in lignes), 2)
    pr.titre = payload.titre.strip()
    pr.date_proposition = payload.date_proposition
    pr.validite = payload.validite
    pr.lignes_json = json.dumps(lignes, ensure_ascii=False)
    pr.total_ht = total_ht
    pr.periodicite = payload.periodicite
    pr.taux_horaire = payload.taux_horaire
    pr.opportunity_id = payload.opportunity_id
    pr.responsable_id = payload.responsable_id
    pr.notes = payload.notes
    if payload.statut == "envoyee" and was_draft:
        pr.statut = "envoyee"
        pr.envoyee_le = datetime.utcnow()
        dest_nom, dest_email = _resolve_dest(db, pr.prospect_id, pr.third_party_id)
        trigger_crm_event(
            db,
            company_id,
            "proposition_envoyee",
            {"nom": dest_nom, "email": dest_email, "titre": pr.titre, "montant": total_ht, "prospect_id": pr.prospect_id, "third_party_id": pr.third_party_id},
            responsable_id=pr.responsable_id,
        )
    pr.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(pr)
    pmap = {p.id: p for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    tpmap = {t.id: t for t in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
    return _serialize_proposition(pr, pmap, tpmap, _user_map(db))


@router.post("/propositions/{prop_id}/decide")
def api_decide_proposition(
    company_id: int,
    prop_id: int,
    payload: DecidePropositionIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return decide_proposition(db, company_id, prop_id, payload.accepted, payload.motif_refus, actor=x_zl_actor)


@router.get("/propositions/{prop_id}/pdf")
def api_proposition_pdf(company_id: int, prop_id: int, db: Session = Depends(get_db)):
    company = _ensure_company(db, company_id)
    pr = db.query(CrmProposition).filter(CrmProposition.id == prop_id, CrmProposition.company_id == company_id).first()
    if not pr:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    pdf_bytes = generate_proposition_pdf(db, company, pr)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="proposition-{prop_id}.pdf"'},
    )


@router.post("/propositions/{prop_id}/to-doc")
def api_proposition_to_doc(company_id: int, prop_id: int, payload: PropositionToDocIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    pr = db.query(CrmProposition).filter(CrmProposition.id == prop_id, CrmProposition.company_id == company_id).first()
    if not pr:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    tp_id = pr.third_party_id
    if not tp_id and pr.prospect_id:
        conv = convert_prospect_to_client(db, company_id, pr.prospect_id)
        tp_id = conv["third_party_id"]
        pr.third_party_id = tp_id
    if not tp_id:
        raise HTTPException(status_code=400, detail="Aucun client rattaché à cette proposition.")

    if payload.doc_type not in ("DEVIS", "FACTURE"):
        raise HTTPException(status_code=400, detail="Type de document inconnu.")
    today = date.today()
    company = db.query(Company).filter(Company.id == company_id).first()
    tva_rate = normal_vat_rate(company)
    tva = round(float(pr.total_ht or 0) * tva_rate / 100.0, 2)
    ttc = round(float(pr.total_ht or 0) + tva, 2)
    doc = CommercialDoc(
        company_id=company_id,
        fiscal_year_id=payload.fiscal_year_id,
        third_party_id=tp_id,
        doc_type=payload.doc_type,
        doc_number=next_doc_number(db, company_id, payload.doc_type, today),
        issue_date=today,
        due_date=today + timedelta(days=30),
        status="EMIS",
        description=pr.titre[:250],
        amount_ht=round(float(pr.total_ht or 0), 2),
        tva_rate=tva_rate,
        amount_tva=tva,
        amount_ttc=ttc,
    )
    db.add(doc)
    db.flush()
    pr.linked_doc_id = doc.id
    db.commit()
    return {"doc_id": doc.id, "doc_number": doc.doc_number, "amount_ttc": doc.amount_ttc}


@router.delete("/propositions/{prop_id}")
def api_delete_proposition(company_id: int, prop_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    pr = db.query(CrmProposition).filter(CrmProposition.id == prop_id, CrmProposition.company_id == company_id).first()
    if not pr:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    if pr.statut != "brouillon":
        raise HTTPException(status_code=400, detail="Seul un brouillon peut être supprimé.")
    db.delete(pr)
    db.commit()
    return {"status": "deleted"}


# ---------------------------------------------------------------------------
# 5. Activités, Tâches, Réclamations & Agenda
# ---------------------------------------------------------------------------

@router.get("/activities")
def api_get_activities(
    company_id: int,
    prospect_id: Optional[int] = Query(default=None),
    third_party_id: Optional[int] = Query(default=None),
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    pmap = {p.id: p.raison_sociale for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    tpmap = {t.id: t.name for t in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
    umap = _user_map(db)

    aq = db.query(CrmActivity).filter(CrmActivity.company_id == company_id)
    tq = db.query(CrmTask).filter(CrmTask.company_id == company_id)
    rq = db.query(CrmReclamation).filter(CrmReclamation.company_id == company_id)

    if prospect_id:
        aq = aq.filter(CrmActivity.prospect_id == prospect_id)
        tq = tq.filter(CrmTask.prospect_id == prospect_id)
        rq = rq.filter(CrmReclamation.id == -1)
    if third_party_id:
        aq = aq.filter(CrmActivity.third_party_id == third_party_id)
        tq = tq.filter(CrmTask.third_party_id == third_party_id)
        rq = rq.filter(CrmReclamation.third_party_id == third_party_id)
    if user_id:
        aq = aq.filter(CrmActivity.created_by_id == user_id)
        tq = tq.filter(CrmTask.assigne_id == user_id)
        rq = rq.filter(CrmReclamation.responsable_id == user_id)

    acts = aq.order_by(CrmActivity.debut.desc()).all()
    tasks = tq.order_by(CrmTask.fait.asc(), CrmTask.echeance.asc().nullslast()).all()
    recls = rq.order_by(CrmReclamation.created_at.desc()).all()

    return {
        "activities": [
            {
                "id": a.id,
                "prospect_id": a.prospect_id,
                "third_party_id": a.third_party_id,
                "target_name": tpmap.get(a.third_party_id) or pmap.get(a.prospect_id) or "—",
                "target_type": "client" if a.third_party_id else ("prospect" if a.prospect_id else ""),
                "type_activite": a.type_activite,
                "sens": a.sens or "",
                "objet": a.objet,
                "contenu": a.contenu or "",
                "debut": a.debut.isoformat() if a.debut else None,
                "fin": a.fin.isoformat() if a.fin else None,
                "lieu": a.lieu or "",
                "participants": json.loads(a.participants_json or "[]"),
                "visibilite": a.visibilite or "interne",
                "created_by_id": a.created_by_id,
                "created_by_name": umap[a.created_by_id].full_name if a.created_by_id in umap else a.created_by_name,
            }
            for a in acts
        ],
        "tasks": [
            {
                "id": t.id,
                "prospect_id": t.prospect_id,
                "third_party_id": t.third_party_id,
                "target_name": tpmap.get(t.third_party_id) or pmap.get(t.prospect_id) or "—",
                "target_type": "client" if t.third_party_id else ("prospect" if t.prospect_id else ""),
                "titre": t.titre,
                "description": t.description or "",
                "echeance": t.echeance.isoformat() if t.echeance else None,
                "rappel_le": t.rappel_le.isoformat() if t.rappel_le else None,
                "priorite": t.priorite or "normale",
                "statut": t.statut or "a_faire",
                "fait": bool(t.fait),
                "assigne_id": t.assigne_id,
                "assigne_name": umap[t.assigne_id].full_name if t.assigne_id in umap else "",
                "termine_le": t.termine_le.isoformat() if t.termine_le else None,
            }
            for t in tasks
        ],
        "reclamations": [
            {
                "id": r.id,
                "third_party_id": r.third_party_id,
                "client_name": tpmap.get(r.third_party_id, "—"),
                "objet": r.objet,
                "description": r.description or "",
                "gravite": r.gravite or "moyenne",
                "statut": r.statut or "ouverte",
                "responsable_id": r.responsable_id,
                "responsable_name": umap[r.responsable_id].full_name if r.responsable_id in umap else "",
                "resolution": r.resolution or "",
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "resolue_le": r.resolue_le.isoformat() if r.resolue_le else None,
            }
            for r in recls
        ],
    }


@router.post("/activities")
def api_create_activity(
    company_id: int,
    payload: ActivityIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    a = CrmActivity(
        company_id=company_id,
        prospect_id=payload.prospect_id,
        third_party_id=payload.third_party_id,
        type_activite=payload.type_activite,
        sens=payload.sens if payload.type_activite in ("appel", "email") else "",
        objet=payload.objet.strip(),
        contenu=payload.contenu,
        debut=payload.debut or datetime.utcnow(),
        fin=payload.fin if payload.type_activite == "rendez_vous" else None,
        lieu=payload.lieu if payload.type_activite == "rendez_vous" else "",
        participants_json=json.dumps(payload.participants),
        visibilite=payload.visibilite,
        created_by_id=payload.created_by_id,
        created_by_name=x_zl_actor,
    )
    db.add(a)
    db.commit()
    db.refresh(a)
    return {"id": a.id, "status": "created"}


@router.delete("/activities/{act_id}")
def api_delete_activity(company_id: int, act_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    a = db.query(CrmActivity).filter(CrmActivity.id == act_id, CrmActivity.company_id == company_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Activité introuvable.")
    db.delete(a)
    db.commit()
    return {"status": "deleted"}


@router.post("/tasks")
def api_create_task(company_id: int, payload: TaskIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    t = CrmTask(
        company_id=company_id,
        prospect_id=payload.prospect_id,
        third_party_id=payload.third_party_id,
        titre=payload.titre.strip(),
        description=payload.description,
        echeance=payload.echeance,
        rappel_le=payload.rappel_le,
        priorite=payload.priorite,
        assigne_id=payload.assigne_id,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"id": t.id, "status": "created"}


@router.patch("/tasks/{task_id}")
def api_patch_task(company_id: int, task_id: int, payload: TaskPatchIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    t = db.query(CrmTask).filter(CrmTask.id == task_id, CrmTask.company_id == company_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Tâche introuvable.")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(t, k, v)
    if payload.fait is True:
        t.statut = "terminee"
        t.termine_le = datetime.utcnow()
    elif payload.fait is False:
        t.statut = "a_faire"
        t.termine_le = None
    db.commit()
    return {"id": t.id, "fait": t.fait, "statut": t.statut}


@router.delete("/tasks/{task_id}")
def api_delete_task(company_id: int, task_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    t = db.query(CrmTask).filter(CrmTask.id == task_id, CrmTask.company_id == company_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Tâche introuvable.")
    db.delete(t)
    db.commit()
    return {"status": "deleted"}


@router.post("/reclamations")
def api_create_reclamation(company_id: int, payload: ReclamationIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    tp = db.query(ThirdParty).filter(ThirdParty.id == payload.third_party_id, ThirdParty.company_id == company_id).first()
    if not tp:
        raise HTTPException(status_code=404, detail="Client introuvable.")
    r = CrmReclamation(
        company_id=company_id,
        third_party_id=tp.id,
        objet=payload.objet.strip(),
        description=payload.description,
        gravite=payload.gravite,
        responsable_id=payload.responsable_id,
    )
    db.add(r)
    db.flush()
    trigger_crm_event(
        db,
        company_id,
        "reclamation_ouverte",
        {"nom": tp.name, "email": tp.email or "", "titre": r.objet, "third_party_id": tp.id},
        responsable_id=r.responsable_id,
    )
    db.commit()
    db.refresh(r)
    return {"id": r.id, "status": "created"}


@router.patch("/reclamations/{rec_id}")
def api_patch_reclamation(company_id: int, rec_id: int, payload: ReclamationPatchIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    r = db.query(CrmReclamation).filter(CrmReclamation.id == rec_id, CrmReclamation.company_id == company_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Réclamation introuvable.")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(r, k, v)
    if r.statut in ("resolue", "close") and not r.resolue_le:
        r.resolue_le = datetime.utcnow()
    db.commit()
    return {"id": r.id, "statut": r.statut}


@router.delete("/reclamations/{rec_id}")
def api_delete_reclamation(company_id: int, rec_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    r = db.query(CrmReclamation).filter(CrmReclamation.id == rec_id, CrmReclamation.company_id == company_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Réclamation introuvable.")
    db.delete(r)
    db.commit()
    return {"status": "deleted"}


# ---------------------------------------------------------------------------
# 6. Automatisations (Règles, file « À valider », historique)
# ---------------------------------------------------------------------------

@router.get("/automations")
def api_get_automations(company_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    rules = (
        db.query(CrmAutomationRule)
        .filter(CrmAutomationRule.company_id == company_id)
        .order_by(CrmAutomationRule.id.asc())
        .all()
    )
    execs = (
        db.query(CrmAutomationExecution)
        .filter(CrmAutomationExecution.company_id == company_id)
        .order_by(CrmAutomationExecution.prevue_le.desc(), CrmAutomationExecution.id.desc())
        .limit(60)
        .all()
    )
    return {
        "rules": [
            {
                "id": r.id,
                "nom": r.nom,
                "declencheur": r.declencheur,
                "conditions": json.loads(r.conditions_json or "[]"),
                "action": r.action,
                "destinataire": r.destinataire,
                "membre_id": r.membre_id,
                "parametres": json.loads(r.parametres_json or "{}"),
                "delai_minutes": int(r.delai_minutes or 0),
                "actif": bool(r.actif),
            }
            for r in rules
        ],
        "executions": [
            {
                "id": x.id,
                "rule_id": x.rule_id,
                "rule_name": x.rule_name,
                "event_type": x.event_type,
                "statut": x.statut,
                "resultat": json.loads(x.resultat_json or "{}"),
                "erreur": x.erreur or "",
                "prevue_le": x.prevue_le.isoformat() if x.prevue_le else None,
                "executee_le": x.executee_le.isoformat() if x.executee_le else None,
            }
            for x in execs
        ],
    }


@router.post("/automations/rules")
def api_create_rule(company_id: int, payload: AutomationRuleIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    r = CrmAutomationRule(
        company_id=company_id,
        nom=payload.nom.strip(),
        declencheur=payload.declencheur,
        conditions_json=json.dumps(payload.conditions, ensure_ascii=False),
        action=payload.action,
        destinataire=payload.destinataire,
        membre_id=payload.membre_id,
        parametres_json=json.dumps(payload.parametres, ensure_ascii=False),
        delai_minutes=max(0, int(payload.delai_minutes or 0)),
        actif=payload.actif,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return {"id": r.id, "status": "created"}


@router.put("/automations/rules/{rule_id}")
def api_update_rule(company_id: int, rule_id: int, payload: AutomationRuleIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    r = db.query(CrmAutomationRule).filter(CrmAutomationRule.id == rule_id, CrmAutomationRule.company_id == company_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Règle introuvable.")
    r.nom = payload.nom.strip()
    r.declencheur = payload.declencheur
    r.conditions_json = json.dumps(payload.conditions, ensure_ascii=False)
    r.action = payload.action
    r.destinataire = payload.destinataire
    r.membre_id = payload.membre_id
    r.parametres_json = json.dumps(payload.parametres, ensure_ascii=False)
    r.delai_minutes = max(0, int(payload.delai_minutes or 0))
    r.actif = payload.actif
    db.commit()
    return {"id": r.id, "status": "updated"}


@router.patch("/automations/rules/{rule_id}/toggle")
def api_toggle_rule(company_id: int, rule_id: int, payload: ToggleRuleIn, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    r = db.query(CrmAutomationRule).filter(CrmAutomationRule.id == rule_id, CrmAutomationRule.company_id == company_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Règle introuvable.")
    r.actif = payload.actif
    db.commit()
    return {"id": r.id, "actif": r.actif}


@router.delete("/automations/rules/{rule_id}")
def api_delete_rule(company_id: int, rule_id: int, db: Session = Depends(get_db)):
    _ensure_company(db, company_id)
    r = db.query(CrmAutomationRule).filter(CrmAutomationRule.id == rule_id, CrmAutomationRule.company_id == company_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Règle introuvable.")
    db.query(CrmAutomationExecution).filter(CrmAutomationExecution.rule_id == rule_id).delete()
    db.delete(r)
    db.commit()
    return {"status": "deleted"}


@router.post("/automations/executions/{exec_id}/decide")
def api_decide_execution(
    company_id: int,
    exec_id: int,
    payload: DecideExecutionIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    ex = db.query(CrmAutomationExecution).filter(
        CrmAutomationExecution.id == exec_id, CrmAutomationExecution.company_id == company_id
    ).first()
    if not ex:
        raise HTTPException(status_code=404, detail="Exécution introuvable.")
    res = json.loads(ex.resultat_json or "{}")
    if payload.objet.strip():
        res["objet"] = payload.objet.strip()
    if payload.texte.strip():
        res["texte"] = payload.texte.strip()
    ex.resultat_json = json.dumps(res, ensure_ascii=False)
    ex.statut = "executee" if payload.accepted else "refusee"
    ex.executee_le = datetime.utcnow()
    if payload.accepted:
        db.add(
            CrmActivity(
                company_id=company_id,
                type_activite="email",
                sens="sortant",
                objet=res.get("objet") or ex.rule_name,
                contenu=res.get("texte") or "",
                debut=datetime.utcnow(),
                visibilite="partagee",
                created_by_name=x_zl_actor,
            )
        )
    db.commit()
    return {"id": ex.id, "statut": ex.statut}


# ---------------------------------------------------------------------------
# 7. Assistant CRM & Risques Clients
# ---------------------------------------------------------------------------

@router.get("/assistant/risks")
def api_assistant_risks(
    company_id: int,
    fiscal_year_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    return compute_client_risks(db, company_id, fiscal_year_id=fiscal_year_id)


@router.post("/assistant/send-reminder")
def api_assistant_send_reminder(
    company_id: int,
    payload: SendReminderIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    doc = db.query(CommercialDoc).filter(CommercialDoc.id == payload.doc_id, CommercialDoc.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Facture introuvable.")
    doc.reminder_count = int(doc.reminder_count or 0) + 1
    db.add(
        CrmActivity(
            company_id=company_id,
            third_party_id=doc.third_party_id,
            type_activite="email",
            sens="sortant",
            objet=payload.objet.strip() or f"Relance n°{doc.reminder_count} — {doc.doc_number}",
            contenu=payload.message.strip(),
            debut=datetime.utcnow(),
            visibilite="partagee",
            created_by_name=x_zl_actor,
        )
    )
    db.commit()
    return {
        "status": "sent",
        "doc_number": doc.doc_number,
        "reminder_count": doc.reminder_count,
        "message": f"Relance n°{doc.reminder_count} enregistrée et tracée dans le journal client ({doc.doc_number}).",
    }
