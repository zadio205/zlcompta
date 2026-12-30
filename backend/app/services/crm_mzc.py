"""
Service métier CRM Cabinet (portage intégral du CRM MZC-Expert pour ZLCompta) :
- Tableau de bord direction (KPIs, Honoraires vs Temps, CA & Rentabilité par client, Clients sans échange, Répartition collaborateurs)
- Prospects (CRUD, enrichissement INSEE, import CSV/Excel sans doublons, anonymisation RGPD, détection doublons & conversion en client)
- Pipeline commercial Kanban (étapes paramétrables, drag-and-drop avec historique, taux de conversion, montant pondéré)
- Propositions commerciales multi-lignes de missions (PDF officiel ReportLab, envoi, décision client synchronisée au pipeline, création devis/facture)
- Activités, Tâches, Réclamations & Agenda (journal chronologique unifié par fiche client ou prospect)
- Automatisations (règles conditionnelles, file « À valider » avant tout envoi client, historique d'exécution)
- Assistant CRM & Risques Clients (scoring multi-signaux, synthèse & plan d'action, relances rédigées)
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from ..database import upkeep
from ..models import (
    CommercialDoc,
    Company,
    CrmActivity,
    CrmAutomationExecution,
    CrmAutomationRule,
    CrmOpportunity,
    CrmOpportunityHistory,
    CrmPipelineStage,
    CrmProposition,
    CrmProspect,
    CrmReclamation,
    CrmTask,
    FiscalYear,
    LocalUser,
    ThirdParty,
)
from .paf import append_audit_block
from .time_tracking import cabinet_time, margin_pct
from .usage import ENTREPRISE, get_usage

DEFAULT_PIPELINE_STAGES = [
    {"nom": "Prospection", "ordre": 10, "probabilite": 10, "nature": "en_cours", "active": True},
    {"nom": "Qualification", "ordre": 20, "probabilite": 25, "nature": "en_cours", "active": True},
    {"nom": "Proposition envoyée", "ordre": 30, "probabilite": 55, "nature": "en_cours", "active": True},
    {"nom": "Négociation", "ordre": 40, "probabilite": 80, "nature": "en_cours", "active": True},
    {"nom": "Gagnée", "ordre": 50, "probabilite": 100, "nature": "gagnee", "active": True},
    {"nom": "Perdue", "ordre": 60, "probabilite": 0, "nature": "perdue", "active": True},
]

# Celles d'une TPE ou PME, qui vend au devis
QUOTE_SENT_STAGE = "Devis remis"
SALE_PIPELINE_STAGES = [
    {"nom": "Nouveau contact", "ordre": 10, "probabilite": 10, "nature": "en_cours", "active": True},
    {"nom": "Besoin précisé", "ordre": 20, "probabilite": 30, "nature": "en_cours", "active": True},
    {"nom": QUOTE_SENT_STAGE, "ordre": 30, "probabilite": 60, "nature": "en_cours", "active": True},
    {"nom": "Négociation", "ordre": 40, "probabilite": 80, "nature": "en_cours", "active": True},
    {"nom": "Gagnée", "ordre": 50, "probabilite": 100, "nature": "gagnee", "active": True},
    {"nom": "Perdue", "ordre": 60, "probabilite": 0, "nature": "perdue", "active": True},
]

MISSION_TYPE_LABELS = {
    "tenue": "Tenue comptable",
    "presentation": "Présentation des comptes annuels",
    "examen": "Examen limité",
    "fiscal": "Missions fiscales & liasses",
    "social": "Social & paie",
    "juridique": "Secrétariat juridique annuel",
    "conseil": "Conseil & pilotage",
}

PERIODICITE_LABELS = {
    "mensuelle": "Mensuelle",
    "trimestrielle": "Trimestrielle",
    "annuelle": "Annuelle",
    "ponctuelle": "Ponctuelle",
}

ORIGINE_LABELS = {
    "recommandation": "Recommandation",
    "site_web": "Site web",
    "reseau": "Réseau / LinkedIn",
    "salon": "Salon / Événement",
    "prospection": "Prospection directe",
    "partenaire": "Partenaire (banque, avocat)",
    "autre": "Autre",
}


def _norm(s: Optional[str]) -> str:
    txt = (s or "").strip().lower()
    txt = unicodedata.normalize("NFD", txt)
    txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", txt).strip()


def _digits(s: Optional[str]) -> str:
    return re.sub(r"\D", "", s or "")


def ensure_default_stages(db: Session, company_id: int) -> List[CrmPipelineStage]:
    stages = (
        db.query(CrmPipelineStage)
        .filter(CrmPipelineStage.company_id == company_id)
        .order_by(CrmPipelineStage.ordre.asc(), CrmPipelineStage.id.asc())
        .all()
    )
    if stages:
        return stages
    defaults = SALE_PIPELINE_STAGES if get_usage(db) == ENTREPRISE else DEFAULT_PIPELINE_STAGES
    created = [CrmPipelineStage(company_id=company_id, **st) for st in defaults]
    with upkeep(db):
        db.add_all(created)
    db.commit()
    for row in created:
        db.refresh(row)
    return created


def seed_crm_demo_for_company(db: Session, company_id: int) -> None:
    """Peuple un jeu de données CRM MZC réaliste pour les dossiers de démonstration."""
    stages = ensure_default_stages(db, company_id)
    if db.query(CrmProspect).filter(CrmProspect.company_id == company_id).count() > 0:
        return

    users = db.query(LocalUser).order_by(LocalUser.id.asc()).all()
    u_ec = users[0].id if len(users) > 0 else None
    u_col = users[1].id if len(users) > 1 else u_ec
    u_dir = users[2].id if len(users) > 2 else u_ec

    parties = db.query(ThirdParty).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT").all()
    tp1 = parties[0] if len(parties) > 0 else None
    tp2 = parties[1] if len(parties) > 1 else tp1

    st_by_name = {s.nom: s for s in stages}
    st_prosp = st_by_name.get("Prospection", stages[0])
    st_qual = st_by_name.get("Qualification", stages[1])
    st_prop = st_by_name.get("Proposition envoyée", stages[2])
    st_nego = st_by_name.get("Négociation", stages[3])

    p1 = CrmProspect(
        company_id=company_id,
        raison_sociale="SAS NovaMed Biotech",
        siren="901234567",
        siret="90123456700014",
        forme_juridique="SAS",
        naf="7211Z",
        adresse="14 Avenue Jean Jaurès",
        code_postal="69007",
        ville="Lyon",
        territoire="FRM",
        email="direction@novamed-biotech.fr",
        telephone="04 72 18 45 90",
        contact_nom="Dr. Camille Perrot",
        contact_fonction="Présidente",
        contact_email="c.perrot@novamed-biotech.fr",
        origine="recommandation",
        qualification="chaud",
        statut="actif",
        responsable_id=u_ec,
        notes="Levée de fonds Série A prévue T2. Besoin tenue comptable, CIR/JEI et reporting trimestriel.",
    )
    p2 = CrmProspect(
        company_id=company_id,
        raison_sociale="SARL Boulangerie des Halles",
        siren="845129630",
        siret="84512963000021",
        forme_juridique="SARL",
        naf="1071C",
        adresse="6 Cours Lafayette",
        code_postal="69003",
        ville="Lyon",
        territoire="FRM",
        email="contact@boulangerie-halles.fr",
        telephone="04 78 60 11 22",
        contact_nom="Julien Mercier",
        contact_fonction="Gérant",
        contact_email="j.mercier@boulangerie-halles.fr",
        origine="partenaire",
        qualification="tiede",
        statut="actif",
        responsable_id=u_col,
        notes="Ouverture d'un 2e point de vente — recherche changement d'expert-comptable avec 8 bulletins de paie.",
    )
    p3 = CrmProspect(
        company_id=company_id,
        raison_sociale="SCI Horizon Immobilier",
        siren="889341205",
        siret="88934120500019",
        forme_juridique="SCI",
        naf="6820B",
        adresse="22 Rue Garibaldi",
        code_postal="69006",
        ville="Lyon",
        territoire="FRM",
        email="gestion@sci-horizon.fr",
        telephone="06 14 28 39 40",
        contact_nom="Marc Delacroix",
        contact_fonction="Associé gérant",
        contact_email="m.delacroix@sci-horizon.fr",
        origine="site_web",
        qualification="chaud",
        statut="actif",
        responsable_id=u_ec,
        notes="SCI à l'IS — 3 locaux commerciaux, liasse 2065 + 2072 annuelle.",
    )
    p4 = CrmProspect(
        company_id=company_id,
        raison_sociale="EURL Studio Kinetik",
        siren="912458732",
        forme_juridique="EURL",
        naf="7410Z",
        ville="Villeurbanne",
        territoire="FRM",
        email="hello@studio-kinetik.fr",
        contact_nom="Léa Fontenay",
        contact_fonction="Fondatrice",
        contact_email="lea@studio-kinetik.fr",
        origine="reseau",
        qualification="froid",
        statut="actif",
        responsable_id=u_col,
        notes="Passage micro-entreprise vers EURL envisagé au semestre prochain.",
    )
    db.add_all([p1, p2, p3, p4])
    db.flush()

    today = date.today()
    o1 = CrmOpportunity(
        company_id=company_id,
        prospect_id=p1.id,
        stage_id=st_nego.id,
        titre="Mission complète + CIR & Reporting investisseurs",
        montant_ht=14400.0,
        probabilite=80,
        date_prevue=today + timedelta(days=12),
        responsable_id=u_ec,
    )
    o2 = CrmOpportunity(
        company_id=company_id,
        prospect_id=p2.id,
        stage_id=st_prop.id,
        titre="Tenue comptable + Social 8 salariés",
        montant_ht=8400.0,
        probabilite=55,
        date_prevue=today + timedelta(days=25),
        responsable_id=u_col,
    )
    o3 = CrmOpportunity(
        company_id=company_id,
        prospect_id=p3.id,
        stage_id=st_qual.id,
        titre="Comptabilité SCI IS & déclaration annuelle",
        montant_ht=3600.0,
        probabilite=35,
        date_prevue=today + timedelta(days=35),
        responsable_id=u_ec,
    )
    o4 = CrmOpportunity(
        company_id=company_id,
        prospect_id=p4.id,
        stage_id=st_prosp.id,
        titre="Création EURL & accompagnement démarrage",
        montant_ht=2800.0,
        probabilite=15,
        date_prevue=today + timedelta(days=60),
        responsable_id=u_col,
    )
    db.add_all([o1, o2, o3, o4])
    db.flush()

    for opp in (o1, o2, o3, o4):
        db.add(
            CrmOpportunityHistory(
                opportunity_id=opp.id,
                stage_before_id=None,
                stage_after_id=opp.stage_id,
                actor_name="Claire Moreau (Expert-Comptable)",
            )
        )

    # Propositions commerciales
    prop1_lignes = [
        {"type": "tenue", "libelle": "Tenue comptable mensuelle & révision", "honoraires": 8400.0},
        {"type": "fiscal", "libelle": "Liasse fiscale IS + dossier CIR/JEI", "honoraires": 3600.0},
        {"type": "conseil", "libelle": "Reporting trimestriel investisseurs", "honoraires": 2400.0},
    ]
    prop2_lignes = [
        {"type": "tenue", "libelle": "Tenue comptable & TVA CA3", "honoraires": 5400.0},
        {"type": "social", "libelle": "Gestion sociale & 8 bulletins/mois", "honoraires": 3000.0},
    ]
    prop3_lignes = [
        {"type": "presentation", "libelle": "Révision annuelle & plaquette comptes annuels", "honoraires": 6000.0},
        {"type": "juridique", "libelle": "Secrétariat juridique & AGOA", "honoraires": 1200.0},
    ]
    pr1 = CrmProposition(
        company_id=company_id,
        prospect_id=p1.id,
        opportunity_id=o1.id,
        titre="Accompagnement Comptable, Fiscal & CIR — NovaMed Biotech",
        date_proposition=today - timedelta(days=5),
        validite=today + timedelta(days=25),
        lignes_json=json.dumps(prop1_lignes, ensure_ascii=False),
        total_ht=14400.0,
        periodicite="mensuelle",
        taux_horaire=185.0,
        statut="envoyee",
        responsable_id=u_ec,
        notes="Rendez-vous de closing fixé la semaine prochaine.",
        envoyee_le=datetime.utcnow() - timedelta(days=5),
    )
    pr2 = CrmProposition(
        company_id=company_id,
        prospect_id=p2.id,
        opportunity_id=o2.id,
        titre="Mission Tenue & Social — Boulangerie des Halles",
        date_proposition=today - timedelta(days=2),
        validite=today + timedelta(days=28),
        lignes_json=json.dumps(prop2_lignes, ensure_ascii=False),
        total_ht=8400.0,
        periodicite="mensuelle",
        taux_horaire=140.0,
        statut="brouillon",
        responsable_id=u_col,
        notes="Attente confirmation du nombre exact d'apprentis.",
    )
    pr3 = CrmProposition(
        company_id=company_id,
        third_party_id=tp1.id if tp1 else None,
        prospect_id=None if tp1 else p3.id,
        titre="Renouvellement mission annuelle & juridique 2026",
        date_proposition=today - timedelta(days=14),
        validite=today + timedelta(days=16),
        lignes_json=json.dumps(prop3_lignes, ensure_ascii=False),
        total_ht=7200.0,
        periodicite="trimestrielle",
        taux_horaire=165.0,
        statut="acceptee",
        responsable_id=u_ec,
        envoyee_le=datetime.utcnow() - timedelta(days=14),
        decidee_le=datetime.utcnow() - timedelta(days=8),
    )
    db.add_all([pr1, pr2, pr3])

    # Activités, tâches & réclamation
    now = datetime.utcnow()
    acts = [
        CrmActivity(
            company_id=company_id,
            prospect_id=p1.id,
            type_activite="rendez_vous",
            sens="",
            objet="Point de négociation proposition & calendrier CIR",
            contenu="Validation du périmètre reporting trimestriel avec la présidente.",
            debut=now + timedelta(days=2, hours=2),
            fin=now + timedelta(days=2, hours=3),
            lieu="Visioconférence / Cabinet Lyon 2e",
            participants_json=json.dumps([u_ec] if u_ec else []),
            visibilite="partagee",
            created_by_id=u_ec,
            created_by_name="Claire Moreau (Expert-Comptable)",
        ),
        CrmActivity(
            company_id=company_id,
            prospect_id=p2.id,
            type_activite="appel",
            sens="sortant",
            objet="Découverte besoin social & volume factures mensuel",
            contenu="Environ 90 factures achats/mois + caisse journalière. Souhaite dématérialisation GED.",
            debut=now - timedelta(days=3),
            visibilite="interne",
            created_by_id=u_col,
            created_by_name="Lucas Bernard (Collaborateur)",
        ),
    ]
    if tp1:
        acts.append(
            CrmActivity(
                company_id=company_id,
                third_party_id=tp1.id,
                type_activite="compte_rendu",
                sens="",
                objet="Réunion pré-clôture 2025 & arbitrage dividendes",
                contenu="Validation des provisions et projection IS 2025. Client satisfait.",
                debut=now - timedelta(days=9),
                visibilite="partagee",
                created_by_id=u_ec,
                created_by_name="Claire Moreau (Expert-Comptable)",
            )
        )
    if tp2:
        acts.append(
            CrmActivity(
                company_id=company_id,
                third_party_id=tp2.id,
                type_activite="rendez_vous",
                sens="",
                objet="Point de suivi impayé & calendrier Factur-X 2026",
                contenu="Revue de l'échéancier de règlement et formation portail.",
                debut=now + timedelta(days=4, hours=4),
                fin=now + timedelta(days=4, hours=5),
                lieu="Locaux Maison Botanique",
                participants_json=json.dumps([u_ec, u_col] if u_ec and u_col else []),
                visibilite="partagee",
                created_by_id=u_ec,
                created_by_name="Claire Moreau (Expert-Comptable)",
            )
        )
    db.add_all(acts)

    tasks = [
        CrmTask(
            company_id=company_id,
            prospect_id=p1.id,
            titre="Envoyer comparatif statut JEI / CIR avant le rendez-vous",
            description="Préparer note 1 page sur l'exonération sociale JEI.",
            echeance=today + timedelta(days=1),
            rappel_le=today,
            priorite="haute",
            statut="en_cours",
            assigne_id=u_ec,
        ),
        CrmTask(
            company_id=company_id,
            prospect_id=p2.id,
            titre="Relancer Julien Mercier pour le nombre de bulletins",
            description="Finaliser la proposition brouillon Boulangerie des Halles.",
            echeance=today - timedelta(days=1),
            rappel_le=today - timedelta(days=2),
            priorite="normale",
            statut="a_faire",
            assigne_id=u_col,
        ),
    ]
    if tp2:
        tasks.append(
            CrmTask(
                company_id=company_id,
                third_party_id=tp2.id,
                titre="Confirmer l'encaissement FAC-2025-088",
                description="Vérifier virement Maison Botanique SAS (8 160 € TTC).",
                echeance=today + timedelta(days=3),
                rappel_le=today + timedelta(days=1),
                priorite="haute",
                statut="a_faire",
                assigne_id=u_dir,
            )
        )
    db.add_all(tasks)

    if tp2:
        db.add(
            CrmReclamation(
                company_id=company_id,
                third_party_id=tp2.id,
                objet="Délai de retour sur question TVA intracommunautaire",
                description="Le dirigeant attendait la confirmation du taux applicable sur une prestation suisse.",
                gravite="moyenne",
                statut="en_cours",
                responsable_id=u_ec,
            )
        )

    # Automatisations par défaut
    r1 = CrmAutomationRule(
        company_id=company_id,
        nom="Relance proposition sans réponse à J+7",
        declencheur="proposition_envoyee",
        conditions_json=json.dumps([{"champ": "montant", "op": "gte", "valeur": 2000}]),
        action="email",
        destinataire="client",
        parametres_json=json.dumps({
            "objet": "Suivi de notre proposition — {titre}",
            "texte": "Bonjour,\n\nNous revenons vers vous concernant notre proposition « {titre} » transmise pour {nom}. Nous restons à votre disposition pour en échanger.\n\nBien cordialement,\nLe Cabinet",
        }, ensure_ascii=False),
        delai_minutes=168 * 60,
        actif=True,
    )
    r2 = CrmAutomationRule(
        company_id=company_id,
        nom="Tâche d'ouverture de dossier sur opportunité gagnée",
        declencheur="opportunite_gagnee",
        conditions_json="[]",
        action="tache",
        destinataire="responsable",
        parametres_json=json.dumps({
            "titre": "Préparer l'onboarding et la lettre de mission — {nom}",
            "texte": "Convertir le prospect en fiche client, collecter KYC/KBIS et émettre la lettre de mission.",
            "echeance_jours": 3,
        }, ensure_ascii=False),
        delai_minutes=0,
        actif=True,
    )
    r3 = CrmAutomationRule(
        company_id=company_id,
        nom="Relance facture échue à validation",
        declencheur="facture_en_retard",
        conditions_json=json.dumps([{"champ": "montant", "op": "gte", "valeur": 500}]),
        action="relance",
        destinataire="client",
        parametres_json=json.dumps({
            "objet": "Rappel d'échéance facture — {nom}",
            "texte": "Bonjour,\n\nSauf erreur ou omission de notre part, la facture {numero} d'un montant de {montant} € demeure en attente de règlement.\n\nMerci d'avance pour votre retour.",
        }, ensure_ascii=False),
        delai_minutes=72 * 60,
        actif=True,
    )
    db.add_all([r1, r2, r3])
    db.flush()

    # Une exécution "à valider" + une exécutée pour illustrer le flux humain-dans-la-boucle
    db.add_all([
        CrmAutomationExecution(
            company_id=company_id,
            rule_id=r1.id,
            rule_name=r1.nom,
            event_type="proposition_envoyee",
            statut="a_valider",
            resultat_json=json.dumps({
                "objet": "Suivi de notre proposition — Accompagnement Comptable, Fiscal & CIR",
                "texte": "Bonjour Dr. Perrot,\n\nNous revenons vers vous suite à notre proposition d'accompagnement comptable, fiscal et CIR pour SAS NovaMed Biotech (14 400 € HT / an).\n\nSouhaitez-vous que nous parcourions ensemble le calendrier de mise en place ?\n\nBien cordialement,\nClaire Moreau",
                "destinataire": "c.perrot@novamed-biotech.fr",
                "nom": "SAS NovaMed Biotech",
            }, ensure_ascii=False),
            prevue_le=now,
        ),
        CrmAutomationExecution(
            company_id=company_id,
            rule_id=r2.id,
            rule_name=r2.nom,
            event_type="proposition_acceptee",
            statut="executee",
            resultat_json=json.dumps({
                "titre": "Préparer l'onboarding et la lettre de mission — Groupe Lumière SA",
                "destinataire": "Claire Moreau (Expert-Comptable)",
            }, ensure_ascii=False),
            prevue_le=now - timedelta(days=8),
            executee_le=now - timedelta(days=8),
        ),
    ])
    db.commit()


# ---------------------------------------------------------------------------
# Utilitaires de sérialisation
# ---------------------------------------------------------------------------

def _user_map(db: Session) -> Dict[int, LocalUser]:
    return {u.id: u for u in db.query(LocalUser).all()}


def _serialize_stage(s: CrmPipelineStage) -> dict:
    return {
        "id": s.id,
        "nom": s.nom,
        "ordre": s.ordre,
        "probabilite": s.probabilite,
        "nature": s.nature,
        "active": bool(s.active),
    }


def _serialize_prospect(p: CrmProspect, umap: Dict[int, LocalUser]) -> dict:
    resp = umap.get(p.responsable_id) if p.responsable_id else None
    return {
        "id": p.id,
        "company_id": p.company_id,
        "raison_sociale": p.raison_sociale,
        "siren": p.siren or "",
        "siret": p.siret or "",
        "forme_juridique": p.forme_juridique or "",
        "naf": p.naf or "",
        "adresse": p.adresse or "",
        "code_postal": p.code_postal or "",
        "ville": p.ville or "",
        "territoire": p.territoire or "FRM",
        "email": p.email or "",
        "telephone": p.telephone or "",
        "contact_nom": p.contact_nom or "",
        "contact_fonction": p.contact_fonction or "",
        "contact_email": p.contact_email or "",
        "origine": p.origine or "autre",
        "qualification": p.qualification or "froid",
        "statut": p.statut or "actif",
        "responsable_id": p.responsable_id,
        "responsable_name": resp.full_name if resp else "",
        "converted_third_party_id": p.converted_third_party_id,
        "notes": p.notes or "",
        "anonymise_le": p.anonymise_le.isoformat() if p.anonymise_le else None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


def _serialize_opportunity(
    o: CrmOpportunity,
    pmap: Dict[int, CrmProspect],
    smap: Dict[int, CrmPipelineStage],
    umap: Dict[int, LocalUser],
    history: Optional[List[CrmOpportunityHistory]] = None,
) -> dict:
    p = pmap.get(o.prospect_id)
    st = smap.get(o.stage_id)
    resp = umap.get(o.responsable_id) if o.responsable_id else None
    return {
        "id": o.id,
        "prospect_id": o.prospect_id,
        "prospect_name": p.raison_sociale if p else "Prospect",
        "prospect_statut": p.statut if p else "actif",
        "stage_id": o.stage_id,
        "stage_nom": st.nom if st else "—",
        "stage_nature": st.nature if st else "en_cours",
        "titre": o.titre,
        "montant_ht": round(float(o.montant_ht or 0), 2),
        "probabilite": int(o.probabilite or 0),
        "montant_pondere": round(float(o.montant_ht or 0) * int(o.probabilite or 0) / 100.0, 2),
        "date_prevue": o.date_prevue.isoformat() if o.date_prevue else None,
        "responsable_id": o.responsable_id,
        "responsable_name": resp.full_name if resp else "",
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "history": [
            {
                "id": h.id,
                "stage_before_id": h.stage_before_id,
                "stage_before_nom": smap[h.stage_before_id].nom if h.stage_before_id in smap else None,
                "stage_after_id": h.stage_after_id,
                "stage_after_nom": smap[h.stage_after_id].nom if h.stage_after_id in smap else "—",
                "actor_name": h.actor_name,
                "changed_at": h.changed_at.isoformat() if h.changed_at else None,
            }
            for h in (history or [])
        ],
    }


def _serialize_proposition(
    pr: CrmProposition,
    pmap: Dict[int, CrmProspect],
    tpmap: Dict[int, ThirdParty],
    umap: Dict[int, LocalUser],
) -> dict:
    try:
        lignes = json.loads(pr.lignes_json or "[]")
    except Exception:
        lignes = []
    today = date.today()
    statut_affiche = pr.statut
    if pr.statut == "envoyee" and pr.validite and pr.validite < today:
        statut_affiche = "expiree"
    p = pmap.get(pr.prospect_id) if pr.prospect_id else None
    tp = tpmap.get(pr.third_party_id) if pr.third_party_id else None
    resp = umap.get(pr.responsable_id) if pr.responsable_id else None
    return {
        "id": pr.id,
        "prospect_id": pr.prospect_id,
        "third_party_id": pr.third_party_id,
        "opportunity_id": pr.opportunity_id,
        "destinataire_nom": tp.name if tp else (p.raison_sociale if p else "—"),
        "destinataire_type": "client" if tp else ("prospect" if p else ""),
        "titre": pr.titre,
        "date_proposition": pr.date_proposition.isoformat() if pr.date_proposition else None,
        "validite": pr.validite.isoformat() if pr.validite else None,
        "lignes": lignes,
        "total_ht": round(float(pr.total_ht or 0), 2),
        "periodicite": pr.periodicite or "mensuelle",
        "taux_horaire": pr.taux_horaire,
        "statut": pr.statut,
        "statut_affiche": statut_affiche,
        "motif_refus": pr.motif_refus or "",
        "responsable_id": pr.responsable_id,
        "responsable_name": resp.full_name if resp else "",
        "notes": pr.notes or "",
        "envoyee_le": pr.envoyee_le.isoformat() if pr.envoyee_le else None,
        "decidee_le": pr.decidee_le.isoformat() if pr.decidee_le else None,
        "linked_doc_id": pr.linked_doc_id,
    }


# ---------------------------------------------------------------------------
# Moteur d'automatisations (human-in-the-loop)
# ---------------------------------------------------------------------------

def _render_template(tpl: str, ctx: Dict[str, Any]) -> str:
    result = tpl or ""
    for k, v in ctx.items():
        result = result.replace("{" + str(k) + "}", str(v if v is not None else ""))
    return result


def _matches_conditions(conditions: List[dict], ctx: Dict[str, Any]) -> bool:
    for cond in conditions:
        champ = cond.get("champ", "")
        op = cond.get("op", "eq")
        expected = cond.get("valeur")
        actual = ctx.get(champ)
        try:
            if op == "gte" and float(actual or 0) < float(expected or 0):
                return False
            elif op == "lte" and float(actual or 0) > float(expected or 0):
                return False
            elif op == "gt" and float(actual or 0) <= float(expected or 0):
                return False
            elif op == "lt" and float(actual or 0) >= float(expected or 0):
                return False
            elif op == "eq" and _norm(str(actual or "")) != _norm(str(expected or "")):
                return False
            elif op == "contains" and _norm(str(expected or "")) not in _norm(str(actual or "")):
                return False
        except Exception:
            return False
    return True


def trigger_crm_event(
    db: Session,
    company_id: int,
    event_type: str,
    context: Dict[str, Any],
    responsable_id: Optional[int] = None,
) -> List[CrmAutomationExecution]:
    rules = (
        db.query(CrmAutomationRule)
        .filter(
            CrmAutomationRule.company_id == company_id,
            CrmAutomationRule.declencheur == event_type,
            CrmAutomationRule.actif.is_(True),
        )
        .all()
    )
    created: List[CrmAutomationExecution] = []
    now = datetime.utcnow()
    for r in rules:
        try:
            conds = json.loads(r.conditions_json or "[]")
            params = json.loads(r.parametres_json or "{}")
        except Exception:
            conds, params = [], {}
        if not _matches_conditions(conds, context):
            continue

        prevue = now + timedelta(minutes=int(r.delai_minutes or 0))
        if r.action in ("email", "relance"):
            res_payload = {
                "objet": _render_template(params.get("objet") or r.nom, context),
                "texte": _render_template(params.get("texte") or "", context),
                "destinataire": context.get("email") or context.get("destinataire") or "",
                "nom": context.get("nom") or "",
                "numero": context.get("numero") or "",
                "modele": "relance_vente" if r.action == "relance" else "email",
            }
            ex = CrmAutomationExecution(
                company_id=company_id,
                rule_id=r.id,
                rule_name=r.nom,
                event_type=event_type,
                statut="a_valider",
                resultat_json=json.dumps(res_payload, ensure_ascii=False),
                prevue_le=prevue,
            )
            db.add(ex)
            created.append(ex)
        elif r.action == "tache":
            titre = _render_template(params.get("titre") or r.nom, context)
            desc = _render_template(params.get("texte") or "", context)
            jours = int(params.get("echeance_jours") or 3)
            target_user = r.membre_id if r.destinataire == "membre" and r.membre_id else responsable_id
            t = CrmTask(
                company_id=company_id,
                prospect_id=context.get("prospect_id"),
                third_party_id=context.get("third_party_id"),
                titre=titre[:200],
                description=desc,
                echeance=date.today() + timedelta(days=max(0, jours)),
                priorite="normale",
                statut="a_faire",
                assigne_id=target_user,
            )
            db.add(t)
            ex = CrmAutomationExecution(
                company_id=company_id,
                rule_id=r.id,
                rule_name=r.nom,
                event_type=event_type,
                statut="executee",
                resultat_json=json.dumps({"titre": titre, "destinataire": context.get("nom", "")}, ensure_ascii=False),
                prevue_le=prevue,
                executee_le=now,
            )
            db.add(ex)
            created.append(ex)
        else:
            titre = _render_template(params.get("titre") or r.nom, context)
            ex = CrmAutomationExecution(
                company_id=company_id,
                rule_id=r.id,
                rule_name=r.nom,
                event_type=event_type,
                statut="executee",
                resultat_json=json.dumps({"titre": titre, "nom": context.get("nom", "")}, ensure_ascii=False),
                prevue_le=prevue,
                executee_le=now,
            )
            db.add(ex)
            created.append(ex)
    return created


# ---------------------------------------------------------------------------
# 1. Tableau de bord CRM Direction
# ---------------------------------------------------------------------------

def get_crm_dashboard(
    db: Session,
    company_id: int,
    fiscal_year_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    responsable_id: Optional[int] = None,
    inactive_days: int = 90,
) -> dict:
    stages = ensure_default_stages(db, company_id)
    smap = {s.id: s for s in stages}
    umap = _user_map(db)

    today = date.today()
    fiscal_year = db.get(FiscalYear, fiscal_year_id) if fiscal_year_id else None
    if fiscal_year and fiscal_year.company_id != company_id:
        fiscal_year = None
    # Une seule période pour tout l'écran : celle de l'exercice choisi, comme les honoraires et les temps
    date_from = date_from or (fiscal_year.start_date if fiscal_year else date(today.year, 1, 1))
    date_to = date_to or (fiscal_year.end_date if fiscal_year else date(today.year, 12, 31))

    parties = db.query(ThirdParty).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT").all()
    prospects = db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()
    opps = db.query(CrmOpportunity).filter(CrmOpportunity.company_id == company_id).all()
    acts = db.query(CrmActivity).filter(CrmActivity.company_id == company_id).all()
    tasks = db.query(CrmTask).filter(CrmTask.company_id == company_id).all()
    props = db.query(CrmProposition).filter(CrmProposition.company_id == company_id).all()

    docs_q = db.query(CommercialDoc).filter(CommercialDoc.company_id == company_id)
    if fiscal_year_id:
        docs_q = docs_q.filter(CommercialDoc.fiscal_year_id == fiscal_year_id)
    docs = docs_q.all()

    if responsable_id:
        prospects = [p for p in prospects if p.responsable_id == responsable_id]
        opps = [o for o in opps if o.responsable_id == responsable_id]
        acts = [a for a in acts if a.created_by_id == responsable_id]
        tasks = [t for t in tasks if t.assigne_id == responsable_id]
        props = [pr for pr in props if pr.responsable_id == responsable_id]

    clients_actifs = [tp for tp in parties if (tp.status or "ACTIF") == "ACTIF"]
    prospects_actifs = [p for p in prospects if p.statut == "actif"]
    opps_en_cours = [o for o in opps if smap.get(o.stage_id) and smap[o.stage_id].nature == "en_cours"]
    opps_montant = sum(float(o.montant_ht or 0) for o in opps_en_cours)
    opps_pondere = sum(float(o.montant_ht or 0) * int(o.probabilite or 0) / 100.0 for o in opps_en_cours)

    now = datetime.utcnow()
    rdvs = [a for a in acts if a.type_activite == "rendez_vous"]
    rdvs_a_venir = [a for a in rdvs if a.debut and a.debut >= now - timedelta(hours=12)]
    actions_en_retard = [t for t in tasks if not t.fait and t.echeance and t.echeance < today]

    # Honoraires HT : factures + propositions acceptées
    factures = [d for d in docs if d.doc_type == "FACTURE"]
    avoirs = [d for d in docs if d.doc_type == "AVOIR"]
    honoraires_docs = sum(float(d.amount_ht or 0) for d in factures) - sum(float(d.amount_ht or 0) for d in avoirs)
    acceptees = [
        pr for pr in props
        if pr.statut == "acceptee" and not pr.linked_doc_id
        and (not fiscal_year or not pr.date_proposition or date_from <= pr.date_proposition <= date_to)
    ]
    honoraires_props = sum(float(pr.total_ht or 0) for pr in acceptees)
    honoraires_total = round(max(0.0, honoraires_docs + honoraires_props), 2)

    # Temps réellement saisis (écran « Temps passés »), sur la même période que les honoraires
    temps = cabinet_time(
        db,
        company_id,
        parties,
        date_from=fiscal_year.start_date if fiscal_year else None,
        date_to=fiscal_year.end_date if fiscal_year else None,
        user_id=responsable_id,
    )
    minutes_total, valeur_temps = temps.minutes, temps.value
    taux_marge = margin_pct(honoraires_total, minutes_total, valeur_temps)

    # Série mensuelle sur 12 mois
    mois_labels = ["Jan", "Fév", "Mar", "Avr", "Mai", "Jun", "Jul", "Aoû", "Sep", "Oct", "Nov", "Déc"]
    par_mois = [{"mois": i + 1, "libelle": mois_labels[i], "honoraires": 0.0, "valeur_temps": 0.0} for i in range(12)]
    for d in factures:
        if d.issue_date:
            par_mois[d.issue_date.month - 1]["honoraires"] = round(
                par_mois[d.issue_date.month - 1]["honoraires"] + float(d.amount_ht or 0), 2
            )
    for pr in acceptees:
        if pr.date_proposition:
            par_mois[pr.date_proposition.month - 1]["honoraires"] = round(
                par_mois[pr.date_proposition.month - 1]["honoraires"] + float(pr.total_ht or 0), 2
            )
    for month, value in temps.value_by_month.items():
        par_mois[month - 1]["valeur_temps"] = round(value, 2)

    # CA & rentabilité par client
    ca_par_client = []
    rentabilite = []
    sans_interaction = []
    cutoff_dt = now - timedelta(days=inactive_days)
    for tp in clients_actifs:
        ca = sum(float(d.amount_ht or 0) for d in factures if d.third_party_id == tp.id)
        ca -= sum(float(d.amount_ht or 0) for d in avoirs if d.third_party_id == tp.id)
        ca += sum(float(pr.total_ht or 0) for pr in acceptees if pr.third_party_id == tp.id)
        ca = round(max(0.0, ca), 2)
        tp_acts = [a for a in acts if a.third_party_id == tp.id]
        mins, val_t = temps.by_client.get(tp.id, (0, 0.0))
        if ca > 0:
            ca_par_client.append({"client_id": tp.id, "raison_sociale": tp.name, "honoraires": ca})
        if ca > 0 or mins > 0:
            rentabilite.append({
                "client_id": tp.id,
                "raison_sociale": tp.name,
                "honoraires": ca,
                "minutes": mins if temps.available else None,
                "valeur_temps": round(val_t, 2) if temps.available else None,
                "marge_pct": margin_pct(ca, mins, val_t),
            })
        last_dt = max((a.debut for a in tp_acts if a.debut), default=None)
        if last_dt is None or last_dt < cutoff_dt:
            sans_interaction.append({
                "client_id": tp.id,
                "raison_sociale": tp.name,
                "dernier_echange": last_dt.isoformat() if last_dt else None,
            })

    ca_par_client.sort(key=lambda x: x["honoraires"], reverse=True)
    rentabilite.sort(key=lambda x: x["honoraires"], reverse=True)

    # Propositions à suivre / renouveler
    propositions_a_suivre = [
        {
            "id": pr.id,
            "titre": pr.titre,
            "statut": pr.statut,
            "validite": pr.validite.isoformat() if pr.validite else None,
            "total_ht": round(float(pr.total_ht or 0), 2),
        }
        for pr in props
        if pr.statut in ("brouillon", "envoyee")
    ]

    # Répartition par collaborateur
    par_collaborateur = []
    for uid, u in umap.items():
        u_prosp = sum(1 for p in prospects if p.responsable_id == uid and p.statut == "actif")
        u_opps = [o for o in opps_en_cours if o.responsable_id == uid]
        u_acts = [a for a in acts if a.created_by_id == uid]
        u_mins, u_value = temps.by_user.get(uid, (0, 0.0))
        par_collaborateur.append({
            "user_id": uid,
            "name": u.full_name,
            "role": u.role,
            "prospects": u_prosp,
            "opportunites": len(u_opps),
            "opportunites_montant": round(sum(float(o.montant_ht or 0) for o in u_opps), 2),
            "activites": len(u_acts),
            "minutes": u_mins if temps.available else None,
            "valeur_temps": round(u_value, 2) if temps.available else None,
        })

    return {
        "periode": {"du": date_from.isoformat(), "au": date_to.isoformat()},
        "indicateurs": {
            "clients_actifs": len(clients_actifs),
            "nouveaux_prospects": len([p for p in prospects if p.created_at and date_from <= p.created_at.date() <= date_to]),
            "prospects_actifs": len(prospects_actifs),
            "opportunites": len(opps_en_cours),
            "opportunites_montant": round(opps_montant, 2),
            "opportunites_pondere": round(opps_pondere, 2),
            "rendez_vous": len(rdvs),
            "rendez_vous_a_venir": len(rdvs_a_venir),
            "actions_en_retard": len(actions_en_retard),
            "honoraires": honoraires_total,
            "minutes": minutes_total if temps.available else None,
            "valeur_temps": round(valeur_temps, 2) if temps.available else None,
            "taux_marge": taux_marge,
        },
        "temps": {"disponible": temps.available, "motif": temps.reason, "sans_client": temps.unmatched},
        "par_mois": par_mois,
        "ca_par_client": ca_par_client,
        "rentabilite": rentabilite,
        "sans_interaction": sans_interaction,
        "propositions_a_suivre": propositions_a_suivre,
        "par_collaborateur": par_collaborateur,
    }


# ---------------------------------------------------------------------------
# 2. Prospects (liste, fiche, doublons, conversion, RGPD, import CSV)
# ---------------------------------------------------------------------------

def list_prospects(
    db: Session,
    company_id: int,
    search: str = "",
    statut: str = "",
    qualification: str = "",
    responsable_id: Optional[int] = None,
) -> List[dict]:
    umap = _user_map(db)
    q = db.query(CrmProspect).filter(CrmProspect.company_id == company_id)
    if statut:
        q = q.filter(CrmProspect.statut == statut)
    if qualification:
        q = q.filter(CrmProspect.qualification == qualification)
    if responsable_id:
        q = q.filter(CrmProspect.responsable_id == responsable_id)
    rows = q.order_by(CrmProspect.created_at.desc(), CrmProspect.id.desc()).all()
    if search.strip():
        needle = _norm(search)
        rows = [
            p for p in rows
            if needle in _norm(f"{p.raison_sociale} {p.siren} {p.ville} {p.contact_nom} {p.email}")
        ]
    return [_serialize_prospect(p, umap) for p in rows]


def find_conversion_candidates(db: Session, company_id: int, prospect: CrmProspect) -> List[dict]:
    parties = db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()
    candidates = []
    p_siren = _digits(prospect.siren)
    p_norm = _norm(prospect.raison_sociale)
    for tp in parties:
        tp_siren = _digits(tp.siren)
        tp_norm = _norm(tp.name)
        if p_siren and tp_siren and p_siren == tp_siren:
            candidates.insert(0, {"id": tp.id, "name": tp.name, "siren": tp.siren, "city": tp.city, "motif": "siren"})
        elif p_norm and tp_norm and p_norm == tp_norm:
            candidates.append({"id": tp.id, "name": tp.name, "siren": tp.siren, "city": tp.city, "motif": "nom"})
        elif p_norm and tp_norm and len(p_norm) >= 4 and (p_norm in tp_norm or tp_norm in p_norm):
            candidates.append({"id": tp.id, "name": tp.name, "siren": tp.siren, "city": tp.city, "motif": "proche"})
    return candidates


def convert_prospect_to_client(
    db: Session,
    company_id: int,
    prospect_id: int,
    existing_third_party_id: Optional[int] = None,
    actor: str = "Cabinet",
) -> dict:
    p = db.query(CrmProspect).filter(CrmProspect.id == prospect_id, CrmProspect.company_id == company_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    if p.statut == "converti" and p.converted_third_party_id:
        tp = db.query(ThirdParty).filter(ThirdParty.id == p.converted_third_party_id).first()
        return {"third_party_id": p.converted_third_party_id, "name": tp.name if tp else p.raison_sociale, "created": False}

    # Vérifier contrainte même SIREN
    candidates = find_conversion_candidates(db, company_id, p)
    same_siren = next((c for c in candidates if c["motif"] == "siren"), None)
    target_id = same_siren["id"] if same_siren else existing_third_party_id

    created_new = False
    if target_id:
        tp = db.query(ThirdParty).filter(ThirdParty.id == target_id, ThirdParty.company_id == company_id).first()
        if not tp:
            raise HTTPException(status_code=404, detail="Fiche client cible introuvable.")
    else:
        code_base = re.sub(r"[^A-Z0-9]", "", (p.raison_sociale or "CLIENT").upper())[:8] or "CLI"
        existing_codes = {x.code_aux for x in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
        code = f"C-{code_base}"
        idx = 2
        while code in existing_codes:
            code = f"C-{code_base[:6]}{idx}"
            idx += 1
        siren_digits = _digits(p.siren)[:9]
        tva_intra = ""
        if len(siren_digits) == 9:
            key = (12 + 3 * (int(siren_digits) % 97)) % 97
            tva_intra = f"FR{key:02d}{siren_digits}"
        tp = ThirdParty(
            company_id=company_id,
            party_type="CLIENT",
            code_aux=code,
            name=p.raison_sociale,
            siren=siren_digits,
            siret=_digits(p.siret)[:14],
            tva_intracom=tva_intra,
            address=p.adresse or "",
            postal_code=p.code_postal or "",
            city=p.ville or "",
            contact_name=p.contact_nom or "",
            email=p.email or p.contact_email or "",
            phone=p.telephone or "",
            payment_terms_days=30,
            status="ACTIF",
            notes=f"Converti depuis prospect CRM (origine : {ORIGINE_LABELS.get(p.origine, p.origine)}).",
        )
        db.add(tp)
        db.flush()
        created_new = True

    p.statut = "converti"
    p.converted_third_party_id = tp.id
    # Rattacher propositions, activités et tâches au client créé si besoin
    db.query(CrmProposition).filter(CrmProposition.prospect_id == p.id, CrmProposition.third_party_id.is_(None)).update(
        {"third_party_id": tp.id}
    )
    db.query(CrmActivity).filter(CrmActivity.prospect_id == p.id, CrmActivity.third_party_id.is_(None)).update(
        {"third_party_id": tp.id}
    )
    db.query(CrmTask).filter(CrmTask.prospect_id == p.id, CrmTask.third_party_id.is_(None)).update(
        {"third_party_id": tp.id}
    )
    append_audit_block(
        db,
        company_id,
        event_type="CRM_PROSPECT_CONVERTED",
        reference=f"PROSPECT-{p.id}",
        payload={"prospect_id": p.id, "third_party_id": tp.id, "name": tp.name, "created": created_new},
        actor_name=actor,
    )
    db.commit()
    return {"third_party_id": tp.id, "name": tp.name, "created": created_new}


def anonymize_prospect_rgpd(db: Session, company_id: int, prospect_id: int, actor: str = "Cabinet") -> dict:
    p = db.query(CrmProspect).filter(CrmProspect.id == prospect_id, CrmProspect.company_id == company_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    p.raison_sociale = f"Prospect anonymisé #{p.id}"
    p.siren = ""
    p.siret = ""
    p.adresse = ""
    p.code_postal = ""
    p.email = ""
    p.telephone = ""
    p.contact_nom = ""
    p.contact_fonction = ""
    p.contact_email = ""
    p.notes = ""
    p.statut = "abandonne"
    p.anonymise_le = datetime.utcnow()
    # Effacer le contenu nominatif des activités
    for act in db.query(CrmActivity).filter(CrmActivity.prospect_id == p.id).all():
        act.contenu = "[Contenu anonymisé RGPD]"
    append_audit_block(
        db,
        company_id,
        event_type="CRM_PROSPECT_RGPD_ANONYMIZED",
        reference=f"PROSPECT-{p.id}",
        payload={"prospect_id": p.id},
        actor_name=actor,
    )
    db.commit()
    return {"status": "anonymized", "prospect_id": p.id}


def import_prospects_csv(db: Session, company_id: int, raw_bytes: bytes, filename: str, default_user_id: Optional[int] = None) -> dict:
    rows: List[List[str]] = []
    if filename.lower().endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        ws = wb.active
        for r in ws.iter_rows(values_only=True):
            rows.append([str(c).strip() if c is not None else "" for c in r])
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        delim = ";" if text.count(";") >= text.count(",") else ","
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]

    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="Le fichier doit contenir une ligne d'en-têtes et au moins une ligne de prospect.")

    headers = [_norm(h) for h in rows[0]]

    def _find_col(aliases: List[str]) -> int:
        for i, h in enumerate(headers):
            for a in aliases:
                if a in h:
                    return i
        return -1

    idx_name = _find_col(["raison sociale", "societe", "entreprise", "nom"])
    if idx_name < 0:
        raise HTTPException(status_code=400, detail="Colonne « Raison sociale » ou « Société » introuvable.")
    idx_siren = _find_col(["siren", "siret"])
    idx_forme = _find_col(["forme"])
    idx_ville = _find_col(["ville", "commune"])
    idx_email = _find_col(["email", "e mail", "mail"])
    idx_tel = _find_col(["telephone", "tel", "phone"])
    idx_contact = _find_col(["contact", "dirigeant"])
    idx_origine = _find_col(["origine", "source"])

    existing_sirens = {_digits(x.siren) for x in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all() if x.siren}
    existing_sirens |= {_digits(x.siren) for x in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all() if x.siren}
    existing_names = {_norm(x.raison_sociale) for x in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    existing_names |= {_norm(x.name) for x in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}

    imported = 0
    skipped_duplicates = 0
    errors = []
    for line_no, r in enumerate(rows[1:], start=2):
        def _val(idx: int) -> str:
            return r[idx].strip() if 0 <= idx < len(r) else ""

        name = _val(idx_name)
        if not name:
            errors.append(f"Ligne {line_no} : raison sociale vide")
            continue
        raw_siren = _digits(_val(idx_siren))
        siren = raw_siren[:9] if len(raw_siren) >= 9 else raw_siren
        siret = raw_siren[:14] if len(raw_siren) == 14 else ""

        if (siren and siren in existing_sirens) or _norm(name) in existing_names:
            skipped_duplicates += 1
            continue

        orig_raw = _norm(_val(idx_origine))
        origine = "autre"
        for k in ORIGINE_LABELS:
            if k.replace("_", " ") in orig_raw:
                origine = k
                break

        p = CrmProspect(
            company_id=company_id,
            raison_sociale=name[:200],
            siren=siren,
            siret=siret,
            forme_juridique=_val(idx_forme)[:40],
            ville=_val(idx_ville)[:100],
            email=_val(idx_email).lower()[:150],
            telephone=_val(idx_tel)[:40],
            contact_nom=_val(idx_contact)[:150],
            origine=origine,
            qualification="froid",
            statut="actif",
            responsable_id=default_user_id,
        )
        db.add(p)
        if siren:
            existing_sirens.add(siren)
        existing_names.add(_norm(name))
        imported += 1

    db.commit()
    return {
        "imported": imported,
        "skipped_duplicates": skipped_duplicates,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 3. Pipeline Kanban & Opportunités
# ---------------------------------------------------------------------------

def get_pipeline_overview(db: Session, company_id: int, responsable_id: Optional[int] = None) -> dict:
    stages = ensure_default_stages(db, company_id)
    smap = {s.id: s for s in stages}
    umap = _user_map(db)
    pmap = {p.id: p for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}

    q = db.query(CrmOpportunity).filter(CrmOpportunity.company_id == company_id)
    if responsable_id:
        q = q.filter(CrmOpportunity.responsable_id == responsable_id)
    opps = q.order_by(CrmOpportunity.created_at.desc()).all()

    hist_rows = (
        db.query(CrmOpportunityHistory)
        .filter(CrmOpportunityHistory.opportunity_id.in_([o.id for o in opps] or [-1]))
        .order_by(CrmOpportunityHistory.changed_at.desc())
        .all()
    )
    hmap: Dict[int, List[CrmOpportunityHistory]] = {}
    for h in hist_rows:
        hmap.setdefault(h.opportunity_id, []).append(h)

    serialized_opps = [_serialize_opportunity(o, pmap, smap, umap, hmap.get(o.id, [])) for o in opps]

    en_cours_montant = 0.0
    en_cours_pondere = 0.0
    en_cours_nombre = 0
    gagnees_montant = 0.0
    gagnees_nombre = 0
    perdues_nombre = 0

    colonnes = []
    for st in stages:
        if not st.active and not any(o["stage_id"] == st.id for o in serialized_opps):
            continue
        col_opps = [o for o in serialized_opps if o["stage_id"] == st.id]
        col_montant = round(sum(o["montant_ht"] for o in col_opps), 2)
        col_pondere = round(sum(o["montant_pondere"] for o in col_opps), 2)
        colonnes.append({
            "stage": _serialize_stage(st),
            "nombre": len(col_opps),
            "montant": col_montant,
            "pondere": col_pondere,
            "opportunities": col_opps,
        })
        if st.nature == "en_cours":
            en_cours_montant += col_montant
            en_cours_pondere += col_pondere
            en_cours_nombre += len(col_opps)
        elif st.nature == "gagnee":
            gagnees_montant += col_montant
            gagnees_nombre += len(col_opps)
        elif st.nature == "perdue":
            perdues_nombre += len(col_opps)

    cloturees = gagnees_nombre + perdues_nombre
    taux_conversion = round((gagnees_nombre / cloturees) * 100.0, 1) if cloturees > 0 else None

    return {
        "stages": [_serialize_stage(s) for s in stages],
        "colonnes": colonnes,
        "kpis": {
            "en_cours_nombre": en_cours_nombre,
            "en_cours_montant": round(en_cours_montant, 2),
            "en_cours_pondere": round(en_cours_pondere, 2),
            "gagnees_nombre": gagnees_nombre,
            "gagnees_montant": round(gagnees_montant, 2),
            "perdues_nombre": perdues_nombre,
            "taux_conversion": taux_conversion,
        },
    }


def move_opportunity_stage(
    db: Session,
    company_id: int,
    opp_id: int,
    new_stage_id: int,
    actor: str = "Cabinet",
) -> dict:
    o = db.query(CrmOpportunity).filter(CrmOpportunity.id == opp_id, CrmOpportunity.company_id == company_id).first()
    if not o:
        raise HTTPException(status_code=404, detail="Opportunité introuvable.")
    st = db.query(CrmPipelineStage).filter(CrmPipelineStage.id == new_stage_id, CrmPipelineStage.company_id == company_id).first()
    if not st:
        raise HTTPException(status_code=404, detail="Étape cible introuvable.")

    prev_stage_id = o.stage_id
    o.stage_id = st.id
    o.probabilite = st.probabilite
    o.updated_at = datetime.utcnow()
    db.add(
        CrmOpportunityHistory(
            opportunity_id=o.id,
            stage_before_id=prev_stage_id,
            stage_after_id=st.id,
            actor_name=actor,
        )
    )

    prospect = db.query(CrmProspect).filter(CrmProspect.id == o.prospect_id).first()
    if st.nature == "gagnee":
        trigger_crm_event(
            db,
            company_id,
            "opportunite_gagnee",
            {
                "nom": prospect.raison_sociale if prospect else "",
                "titre": o.titre,
                "montant": o.montant_ht,
                "email": prospect.contact_email or prospect.email if prospect else "",
                "prospect_id": o.prospect_id,
            },
            responsable_id=o.responsable_id,
        )

    db.commit()
    db.refresh(o)
    smap = {s.id: s for s in ensure_default_stages(db, company_id)}
    umap = _user_map(db)
    pmap = {prospect.id: prospect} if prospect else {}
    return _serialize_opportunity(o, pmap, smap, umap)


# ---------------------------------------------------------------------------
# 4. Propositions commerciales + PDF officiel ReportLab + Décision
# ---------------------------------------------------------------------------

def generate_proposition_pdf(db: Session, company: Company, prop: CrmProposition) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("PropTitle", parent=styles["Heading1"], fontSize=16, textColor=colors.HexColor("#14291a"), spaceAfter=4)
    sub_style = ParagraphStyle("PropSub", parent=styles["Normal"], fontSize=9.5, textColor=colors.HexColor("#5c7361"), spaceAfter=12)
    h2_style = ParagraphStyle("PropH2", parent=styles["Heading2"], fontSize=11.5, textColor=colors.HexColor("#14291a"), spaceBefore=10, spaceAfter=6)
    norm_style = ParagraphStyle("PropNorm", parent=styles["Normal"], fontSize=9.5, leading=13, textColor=colors.HexColor("#1f2937"))

    dest_name = "Client / Prospect"
    dest_extra = ""
    if prop.third_party_id:
        tp = db.query(ThirdParty).filter(ThirdParty.id == prop.third_party_id).first()
        if tp:
            dest_name = tp.name
            dest_extra = " • ".join([x for x in [f"SIREN {tp.siren}" if tp.siren else "", tp.address, tp.city] if x])
    elif prop.prospect_id:
        pr = db.query(CrmProspect).filter(CrmProspect.id == prop.prospect_id).first()
        if pr:
            dest_name = pr.raison_sociale
            dest_extra = " • ".join([x for x in [f"SIREN {pr.siren}" if pr.siren else "", pr.adresse, pr.ville] if x])

    story = [
        Paragraph(f"PROPOSITION COMMERCIALE — {company.name}", title_style),
        Paragraph(
            f"Émise le {prop.date_proposition.strftime('%d/%m/%Y') if prop.date_proposition else '—'}"
            + (f" • Valable jusqu'au {prop.validite.strftime('%d/%m/%Y')}" if prop.validite else "")
            + f" • Facturation : {PERIODICITE_LABELS.get(prop.periodicite, prop.periodicite)}",
            sub_style,
        ),
        Paragraph(f"<b>Destinataire :</b> {dest_name}" + (f"<br/>{dest_extra}" if dest_extra else ""), norm_style),
        Spacer(1, 8),
        Paragraph(f"<b>Objet :</b> {prop.titre}", h2_style),
    ]

    try:
        lignes = json.loads(prop.lignes_json or "[]")
    except Exception:
        lignes = []

    tbl_data = [["Mission", "Détail de la prestation", "Honoraires HT / an"]]
    for l in lignes:
        m_lbl = MISSION_TYPE_LABELS.get(l.get("type", "tenue"), l.get("type", "Mission"))
        tbl_data.append([
            Paragraph(m_lbl, norm_style),
            Paragraph(str(l.get("libelle") or "—"), norm_style),
            f"{float(l.get('honoraires') or 0):,.2f} €".replace(",", " ").replace(".", ","),
        ])
    total_ht = float(prop.total_ht or 0)
    tva = round(total_ht * 0.20, 2)
    ttc = round(total_ht + tva, 2)
    tbl_data.append(["", Paragraph("<b>Total annuel HT</b>", norm_style), f"{total_ht:,.2f} €".replace(",", " ").replace(".", ",")])
    tbl_data.append(["", Paragraph("TVA estimée (20 %)", norm_style), f"{tva:,.2f} €".replace(",", " ").replace(".", ",")])
    tbl_data.append(["", Paragraph("<b>Total annuel TTC</b>", norm_style), f"{ttc:,.2f} €".replace(",", " ").replace(".", ",")])

    tbl = Table(tbl_data, colWidths=[45 * mm, 92 * mm, 37 * mm])
    tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#14291a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("ALIGN", (2, 0), (2, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -4), 0.4, colors.HexColor("#dfe8d5")),
            ("LINEABOVE", (0, -3), (-1, -3), 1.0, colors.HexColor("#65a30d")),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f4f7f0")),
            ("FONTNAME", (2, -3), (2, -1), "Helvetica-Bold"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ])
    )
    story.append(tbl)
    story.append(Spacer(1, 10))

    if prop.taux_horaire:
        story.append(
            Paragraph(
                f"<b>Prestations hors forfait :</b> facturées au taux horaire de {float(prop.taux_horaire):.2f} € HT/h sur accord préalable.",
                norm_style,
            )
        )
        story.append(Spacer(1, 8))

    story.append(
        Paragraph(
            "Bon pour accord — Date, nom du signataire et signature précédés de la mention « Lu et approuvé » :",
            norm_style,
        )
    )
    story.append(Spacer(1, 22))
    story.append(
        Paragraph(
            f"{company.name} • SIREN {company.siren} • {company.address} {company.postal_code} {company.city}",
            sub_style,
        )
    )
    doc.build(story)
    return buf.getvalue()


def decide_proposition(
    db: Session,
    company_id: int,
    prop_id: int,
    accepted: bool,
    motif_refus: str = "",
    actor: str = "Cabinet",
) -> dict:
    pr = db.query(CrmProposition).filter(CrmProposition.id == prop_id, CrmProposition.company_id == company_id).first()
    if not pr:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    pr.statut = "acceptee" if accepted else "refusee"
    pr.motif_refus = "" if accepted else (motif_refus or "").strip()
    pr.decidee_le = datetime.utcnow()

    # Synchroniser automatiquement l'opportunité liée vers l'étape gagnée / perdue
    if pr.opportunity_id:
        stages = ensure_default_stages(db, company_id)
        target_nature = "gagnee" if accepted else "perdue"
        target_stage = next((s for s in stages if s.nature == target_nature and s.active), None)
        if target_stage:
            opp = db.query(CrmOpportunity).filter(CrmOpportunity.id == pr.opportunity_id).first()
            if opp and opp.stage_id != target_stage.id:
                prev = opp.stage_id
                opp.stage_id = target_stage.id
                opp.probabilite = target_stage.probabilite
                db.add(
                    CrmOpportunityHistory(
                        opportunity_id=opp.id,
                        stage_before_id=prev,
                        stage_after_id=target_stage.id,
                        actor_name=actor,
                    )
                )

    if accepted:
        dest_name = ""
        dest_email = ""
        if pr.third_party_id:
            tp = db.query(ThirdParty).filter(ThirdParty.id == pr.third_party_id).first()
            if tp:
                dest_name, dest_email = tp.name, tp.email
        elif pr.prospect_id:
            p = db.query(CrmProspect).filter(CrmProspect.id == pr.prospect_id).first()
            if p:
                dest_name, dest_email = p.raison_sociale, (p.contact_email or p.email)
        trigger_crm_event(
            db,
            company_id,
            "proposition_acceptee",
            {
                "nom": dest_name,
                "titre": pr.titre,
                "montant": pr.total_ht,
                "email": dest_email,
                "prospect_id": pr.prospect_id,
                "third_party_id": pr.third_party_id,
            },
            responsable_id=pr.responsable_id,
        )

    db.commit()
    db.refresh(pr)
    pmap = {p.id: p for p in db.query(CrmProspect).filter(CrmProspect.company_id == company_id).all()}
    tpmap = {t.id: t for t in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
    return _serialize_proposition(pr, pmap, tpmap, _user_map(db))


# ---------------------------------------------------------------------------
# 5. Assistant CRM & Risques Clients (scoring déterministe + recommandations)
# ---------------------------------------------------------------------------

def compute_client_risks(db: Session, company_id: int, fiscal_year_id: Optional[int] = None) -> dict:
    today = date.today()
    now = datetime.utcnow()
    parties = db.query(ThirdParty).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT").all()
    acts = db.query(CrmActivity).filter(CrmActivity.company_id == company_id).all()
    recls = db.query(CrmReclamation).filter(CrmReclamation.company_id == company_id).all()
    docs_q = db.query(CommercialDoc).filter(CommercialDoc.company_id == company_id)
    if fiscal_year_id:
        docs_q = docs_q.filter(CommercialDoc.fiscal_year_id == fiscal_year_id)
    docs = docs_q.all()

    risks = []
    overdue_docs = []

    for d in docs:
        if d.doc_type == "FACTURE" and d.status != "PAYE" and d.due_date and d.due_date < today:
            days_late = (today - d.due_date).days
            tp = next((p for p in parties if p.id == d.third_party_id), None)
            overdue_docs.append({
                "doc_id": d.id,
                "doc_number": d.doc_number,
                "client_id": d.third_party_id,
                "client_name": tp.name if tp else "Client",
                "client_email": tp.email if tp else "",
                "due_date": d.due_date.isoformat(),
                "days_late": days_late,
                "amount_ttc": round(float(d.amount_ttc or 0), 2),
                "reminder_count": int(d.reminder_count or 0),
                "draft_subject": f"Relance facture {d.doc_number} échue depuis {days_late} jours",
                "draft_message": (
                    f"Bonjour,\n\n"
                    f"Sauf erreur ou omission de notre part, la facture {d.doc_number} d'un montant de {float(d.amount_ttc or 0):,.2f} € TTC, "
                    f"arrivée à échéance le {d.due_date.strftime('%d/%m/%Y')} ({days_late} jours de retard), demeure impayée.\n\n"
                    f"Nous vous remercions de bien vouloir procéder à son règlement ou de nous confirmer la date de virement prévue.\n\n"
                    f"Bien cordialement,\nLe Cabinet"
                ).replace(",", " "),
            })

    for tp in parties:
        score = 0
        motifs = []
        actions = []

        # 1. Impayés / retard
        tp_late = [d for d in overdue_docs if d["client_id"] == tp.id]
        if tp_late:
            late_sum = sum(x["amount_ttc"] for x in tp_late)
            max_days = max(x["days_late"] for x in tp_late)
            score += min(45, 20 + (max_days // 10) * 5)
            motifs.append(f"{len(tp_late)} facture(s) en retard ({late_sum:,.0f} € TTC, max {max_days} j).".replace(",", " "))
            actions.append("Engager une relance amiable téléphonique puis par e-mail avec échéancier.")

        # 2. Réclamations ouvertes
        tp_recls = [r for r in recls if r.third_party_id == tp.id and r.statut in ("ouverte", "en_cours")]
        if tp_recls:
            high = any(r.gravite == "haute" for r in tp_recls)
            score += 35 if high else 20
            motifs.append(f"{len(tp_recls)} réclamation(s) ouverte(s)" + (" (gravité haute)." if high else "."))
            actions.append("Traiter prioritairement la réclamation et consigner la résolution dans le journal.")

        # 3. Absence d'échange
        tp_acts = [a for a in acts if a.third_party_id == tp.id and a.debut]
        last_dt = max((a.debut for a in tp_acts), default=None)
        if last_dt is None:
            score += 20
            motifs.append("Aucun échange enregistré dans le journal relation client.")
            actions.append("Planifier un appel de courtoisie / point de situation trimestriel.")
        else:
            days_silent = (now - last_dt).days
            if days_silent >= 60:
                score += min(30, 15 + (days_silent - 60) // 15 * 5)
                motifs.append(f"Sans échange depuis {days_silent} jours.")
                actions.append("Reprendre contact avant la prochaine échéance fiscale.")

        # 4. KYC / statut
        if (tp.kyc_risk_level or "FAIBLE") == "RENFORCE":
            score += 15
            motifs.append("Vigilance LAB / KYC renforcée.")
            actions.append("Mettre à jour la fiche KYC et vérifier les bénéficiaires effectifs.")

        if score > 0:
            risks.append({
                "client_id": tp.id,
                "raison_sociale": tp.name,
                "email": tp.email or "",
                "score": min(100, score),
                "niveau": "ELEVE" if score >= 50 else ("MODERE" if score >= 25 else "FAIBLE"),
                "motifs": motifs,
                "action_recommandee": actions[0] if actions else "Maintenir le suivi habituel.",
                "synthese": f"{tp.name} présente un indice de vigilance de {min(100, score)}/100 : " + " ".join(motifs),
            })

    risks.sort(key=lambda x: x["score"], reverse=True)
    overdue_docs.sort(key=lambda x: x["days_late"], reverse=True)
    return {
        "clients_a_risque": risks,
        "factures_en_souffrance": overdue_docs,
    }
