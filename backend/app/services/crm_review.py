"""Revue du CRM du cabinet : ce qui dort, ce qui expire, ce qui presse. Ne modifie rien et ne sort aucune coordonnée."""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from ..models import CrmActivity, CrmOpportunity, CrmPipelineStage, CrmProposition, CrmProspect, CrmReclamation, CrmTask, ThirdParty
from .crm_mzc import compute_client_risks


def review_crm(db: Session, company_id: int, inactive_days: int = 30, today: Optional[date] = None) -> dict:
    today = today or date.today()
    limit = datetime.combine(today, datetime.min.time()) - timedelta(days=inactive_days)

    def rows(model):
        return db.query(model).filter(model.company_id == company_id).order_by(model.id.asc()).all()

    stages = {s.id: s for s in sorted(rows(CrmPipelineStage), key=lambda s: (s.ordre, s.id))}
    prospects = {p.id: p for p in rows(CrmProspect) if p.anonymise_le is None}
    clients = {t.id: t.name for t in rows(ThirdParty) if t.party_type == "CLIENT"}
    acts, tasks, opps, props = rows(CrmActivity), rows(CrmTask), rows(CrmOpportunity), rows(CrmProposition)

    last_contact: dict = {}
    for a in acts:
        if a.debut and a.debut <= datetime.combine(today, datetime.max.time()):
            for key in (("prospect", a.prospect_id), ("client", a.third_party_id)):
                if key[1]:
                    last_contact[key] = max(last_contact.get(key, a.debut), a.debut)
    planned = {("prospect", t.prospect_id) for t in tasks if not t.fait} | {
        ("prospect", a.prospect_id) for a in acts if a.debut and a.debut.date() > today
    }

    def name(prospect_id: Optional[int], client_id: Optional[int] = None) -> str:
        if client_id in clients:
            return clients[client_id]
        return prospects[prospect_id].raison_sociale if prospect_id in prospects else "—"

    def last(prospect_id: Optional[int]) -> Optional[str]:
        seen = last_contact.get(("prospect", prospect_id))
        return str(seen.date()) if seen else None

    columns, stale = [], []
    for st in stages.values():
        in_stage = [o for o in opps if o.stage_id == st.id]
        columns.append({
            "etape_id": st.id, "etape": st.nom, "nature": st.nature, "nombre": len(in_stage),
            "montant_ht": round(sum(o.montant_ht or 0 for o in in_stage), 2),
            "montant_pondere": round(sum((o.montant_ht or 0) * (o.probabilite or 0) / 100 for o in in_stage), 2),
        })
        if st.nature != "en_cours":
            continue
        for o in in_stage:
            reasons = []
            if o.date_prevue and o.date_prevue < today:
                reasons.append(f"date prévue dépassée depuis {(today - o.date_prevue).days} jours")
            seen = last_contact.get(("prospect", o.prospect_id))
            if seen is None or seen < limit:
                reasons.append("aucun échange enregistré" if seen is None else f"sans échange depuis {(today - seen.date()).days} jours")
            if ("prospect", o.prospect_id) not in planned:
                reasons.append("aucune action prévue")
            if reasons:
                stale.append({
                    "opportunite_id": o.id, "prospect_id": o.prospect_id, "prospect": name(o.prospect_id), "titre": o.titre, "etape": st.nom,
                    "montant_ht": round(o.montant_ht or 0, 2), "date_prevue": str(o.date_prevue) if o.date_prevue else None,
                    "dernier_echange": last(o.prospect_id), "motifs": reasons,
                })
    stale.sort(key=lambda o: (-len(o["motifs"]), -o["montant_ht"]))

    with_opp = {o.prospect_id for o in opps}
    risks = compute_client_risks(db, company_id)
    running = [c for c in columns if c["nature"] == "en_cours"]
    won, lost = (sum(c["nombre"] for c in columns if c["nature"] == n) for n in ("gagnee", "perdue"))
    return {
        "date": str(today),
        "pipeline": {
            "etapes": columns,
            "en_cours_nombre": sum(c["nombre"] for c in running),
            "en_cours_montant_ht": round(sum(c["montant_ht"] for c in running), 2),
            "en_cours_pondere": round(sum(c["montant_pondere"] for c in running), 2),
            "taux_conversion_pct": round(won / (won + lost) * 100, 1) if won + lost else None,
        },
        "opportunites_a_relancer": stale,
        "prospects_sans_opportunite": [
            {"prospect_id": p.id, "prospect": p.raison_sociale, "qualification": p.qualification, "dernier_echange": last(p.id)}
            for p in prospects.values() if p.statut == "actif" and p.id not in with_opp
        ],
        "propositions_en_attente": [
            {"proposition_id": pr.id, "destinataire": name(pr.prospect_id, pr.third_party_id), "titre": pr.titre, "statut": pr.statut,
             "total_ht": round(pr.total_ht or 0, 2), "validite": str(pr.validite) if pr.validite else None,
             "expiree": bool(pr.validite and pr.validite < today)}
            for pr in props if pr.statut in ("brouillon", "envoyee")
        ],
        "taches_en_retard": [
            {"tache_id": t.id, "titre": t.titre, "pour": name(t.prospect_id, t.third_party_id), "echeance": str(t.echeance), "priorite": t.priorite}
            for t in tasks if not t.fait and t.echeance and t.echeance < today
        ],
        "reclamations_ouvertes": [
            {"reclamation_id": r.id, "client": clients.get(r.third_party_id, "—"), "objet": r.objet, "gravite": r.gravite, "ouverte_le": str(r.created_at.date())}
            for r in rows(CrmReclamation) if r.statut in ("ouverte", "en_cours")
        ],
        "clients_a_risque": [
            {"client_id": c["client_id"], "client": c["raison_sociale"], "score": c["score"], "niveau": c["niveau"], "motifs": c["motifs"]}
            for c in risks["clients_a_risque"]
        ],
        "factures_en_retard": [
            {"facture": d["doc_number"], "client": d["client_name"], "echeance": d["due_date"], "jours_de_retard": d["days_late"],
             "montant_ttc": d["amount_ttc"], "relances": d["reminder_count"]}
            for d in risks["factures_en_souffrance"]
        ],
    }
