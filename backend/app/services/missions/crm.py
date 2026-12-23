"""
Mission « Revue du CRM » : dix prochaines actions au plus, datées et justifiées. Rien n'est envoyé, aucune affaire n'est déclarée gagnée ou perdue.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from ...models import Company, CrmProposition, CrmReclamation, CrmTask, FiscalYear
from ..crm_review import review_crm
from .commun import centimes, euros, jour
from .etude import A_CONFIRMER, CERTAIN, Etude

MAXIMUM = 10


def _jour_ouvre(quand: date) -> date:
    while quand.weekday() >= 5:
        quand += timedelta(days=1)
    return quand


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    auj = date.today()
    e = Etude(f"Revue commerciale au {jour(auj)}")
    r = review_crm(db, company.id)
    pipe = r["pipeline"]
    e.nombre("Opportunités en cours", pipe["en_cours_nombre"])
    e.montant("Montant HT en cours", centimes(pipe["en_cours_montant_ht"]))
    e.montant("Montant pondéré", centimes(pipe["en_cours_pondere"]))
    ouvertes = db.query(CrmTask).filter(CrmTask.company_id == company.id, CrmTask.fait.is_(False)).all()
    suivis = {("p", t.prospect_id) for t in ouvertes if t.prospect_id} | {("c", t.third_party_id) for t in ouvertes if t.third_party_id}
    propositions = {p.id: p for p in db.query(CrmProposition).filter(CrmProposition.company_id == company.id)}
    actions = 0
    laissees = 0

    def proposer(categorie: str, cible: tuple, nom: str, titre: str, motif: str, dans: int, priorite: str = "normale", montant: float = 0.0) -> None:
        nonlocal actions, laissees
        if not cible[1] or cible in suivis:  # une tâche ouverte couvre déjà ce contact
            return
        if actions >= MAXIMUM:
            laissees += 1
            return
        suivis.add(cible)
        actions += 1
        quand = _jour_ouvre(auj + timedelta(days=dans))
        e.groupe(f"{cible[0]}{cible[1]}", categorie, nom, f"{titre}, pour le {jour(quand)}. {motif}", centimes(montant), {
            "type": "TACHE_CRM", "prospect_id" if cible[0] == "p" else "client_id": cible[1], "titre": titre, "description": motif,
            "echeance": quand.isoformat(), "priorite": priorite,
        })

    plaignants = {x.id: x.third_party_id for x in db.query(CrmReclamation).filter(CrmReclamation.company_id == company.id)}
    for rec in sorted(r["reclamations_ouvertes"], key=lambda x: (x["gravite"] != "haute", x["ouverte_le"])):
        detail = f"Réclamation ouverte le {jour(date.fromisoformat(rec['ouverte_le']))} : {rec['objet']}."
        e.signaler("Réclamation ouverte", detail, "À traiter avant toute démarche commerciale.", tiers=rec["client"])
        proposer(CERTAIN, ("c", plaignants[rec["reclamation_id"]]), rec["client"], f"Répondre à la réclamation de {rec['client']}", detail, 1, "haute")

    for p in sorted(r["propositions_en_attente"], key=lambda x: (not x["expiree"], x["statut"] != "envoyee", x["validite"] or "9999")):
        prop = propositions[p["proposition_id"]]
        cible = ("p", prop.prospect_id) if prop.prospect_id else ("c", prop.third_party_id)
        fin = date.fromisoformat(p["validite"]) if p["validite"] else None
        if p["expiree"]:
            proposer(CERTAIN, cible, p["destinataire"], f"Relancer {p['destinataire']} sur sa proposition", f"« {p['titre']} » a expiré le {jour(fin)}.", 1, "haute", p["total_ht"])
        elif p["statut"] == "brouillon":
            proposer(CERTAIN, cible, p["destinataire"], f"Terminer la proposition de {p['destinataire']}", f"« {p['titre']} » n'a jamais été envoyée.", 3, montant=p["total_ht"])
        elif fin and fin <= auj + timedelta(days=15):
            proposer(CERTAIN, cible, p["destinataire"], f"Relancer {p['destinataire']} avant expiration", f"« {p['titre']} » expire le {jour(fin)}.", 2, "haute", p["total_ht"])

    for t in r["taches_en_retard"][:MAXIMUM]:
        e.signaler("Tâche en retard", f"{t['titre']}, prévue le {jour(date.fromisoformat(t['echeance']))}.", "Faites-la, ou changez sa date dans le CRM.", tiers=t["pour"])

    for o in r["opportunites_a_relancer"]:
        jamais = "aucun échange enregistré" in o["motifs"]
        motif = f"« {o['titre']} », étape {o['etape']} : {', '.join(o['motifs'])}."
        proposer(A_CONFIRMER if jamais else CERTAIN, ("p", o["prospect_id"]), o["prospect"], f"Relancer {o['prospect']}",
                 motif + (" Un échange a-t-il eu lieu sans être noté ?" if jamais else ""), 3, montant=o["montant_ht"])
    for c in r["clients_a_risque"]:
        proposer(A_CONFIRMER, ("c", c["client_id"]), c["client"], f"Appeler {c['client']}", f"Score de risque {c['score']} : {', '.join(x.rstrip('.') for x in c['motifs'])}. C'est un indice, pas un jugement.", 5)
    for p in r["prospects_sans_opportunite"]:
        proposer(A_CONFIRMER, ("p", p["prospect_id"]), p["prospect"], f"Qualifier {p['prospect']}", "Aucune opportunité ouverte : à qualifier ou à abandonner.", 7)

    e.resume = f"{pipe['en_cours_nombre']} opportunités en cours pour {euros(centimes(pipe['en_cours_montant_ht']))} HT, {actions} action(s) proposée(s)."
    if laissees:
        e.resume += f" {laissees} autre(s) contact(s) restent à voir ensuite."
    return e
