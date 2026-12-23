"""
Mission « Suspens 471 » : donner à chaque ligne en attente sa vraie imputation, ou une question précise au client.

- CERTAIN     : une seule facture ouverte du même montant, et le libellé cite son tiers ou son numéro ;
- A_CONFIRMER : montant seul, ou compte habituel des opérations du même nom ;
- le reste devient une question. Rien n'est soldé avec un compte deviné.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Dict, List

from sqlalchemy.orm import Session

from ...models import Company, FiscalYear, JournalEntry
from ..tva import find_vat_lock
from . import lettrage
from .commun import Ligne, centimes, euros, jour, lire_lignes, total
from .etude import A_CONFIRMER, CERTAIN, Etude, apercu, cite, ligne_ecriture, lire_pieces, mots, question_existante, sans_deja_demande

_FACTURES = ("401", "404", "411")
# Une opération du même nom y est passée sans facture : frais bancaires, impôts, cotisations, virements internes…
_HABITUELS = ("6", "43", "444", "447", "421")


def _habitudes(db: Session, company_id: int) -> List[tuple]:
    """(mots du libellé, compte, date) des opérations de banque passées directement, en deux lignes, sur un compte."""
    trouvees = []
    for e in db.query(JournalEntry).filter(JournalEntry.company_id == company_id):
        if len(e.lines) != 2:
            continue
        banque = [l for l in e.lines if l.account_num.startswith("512")]
        autre = [l for l in e.lines if l.account_num.startswith(_HABITUELS)]
        if banque and autre:
            sens = 1 if centimes(autre[0].debit) else -1
            trouvees.append((mots(e.label, autre[0].line_label), autre[0].account_num, sens, e.ecriture_date))
    return trouvees


def _imputer(e: Etude, l: Ligne, categorie: str, motif: str, compte: str, facture: Ligne = None) -> None:
    lignes = [
        ligne_ecriture(l.compte, l.libelle, -l.montant, l.tiers, l.nom_tiers),
        ligne_ecriture(compte, l.libelle, l.montant, facture.tiers if facture else "", facture.nom_tiers if facture else ""),
    ]
    lettrer = [{"ligne": 0, "avec": [l.id]}] + ([{"ligne": 1, "avec": [facture.id]}] if facture else [])
    e.groupe(
        f"l{l.id}", categorie, (facture.nom_tiers if facture else "") or l.libelle, motif, l.montant,
        {"type": "ECRITURE", "journal": "OD", "date": l.date.isoformat(), "piece_ref": l.piece or f"471-{l.id}",
         "libelle": f"Imputation du suspens : {l.libelle}", "lignes": lignes, "lettrer": lettrer},
        lignes=[l.resume()] + ([facture.resume()] if facture else []), ecriture=apercu(lignes), compte=compte,
    )


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Suspens du 471, exercice {fy.millesime}")
    solde = total(lire_lignes(db, company.id, ["471"], fiscal_year_id=fy.id))
    ouvertes = lire_lignes(db, company.id, ["471"], fiscal_year_id=fy.id, non_lettrees=True)
    e.indicateur = ("Solde du 471", solde)
    e.montant("Solde du 471", solde)
    e.nombre("Lignes ouvertes", len(ouvertes))
    if not ouvertes:
        e.resume = "aucune ligne en attente."
        return e

    compenses = [g for g in lettrage.analyser(db, company.id, fy, ["471"])["groupes"] if g["categorie"] == CERTAIN]
    if compenses:
        faites = {i for g in compenses for i in g["ligne_ids"]}
        ouvertes = [l for l in ouvertes if l.id not in faites]
        e.signaler("Lignes déjà compensées", f"{len(faites)} lignes du 471 s'annulent entre elles.",
                   "Lettrez-les : aucune écriture n'est nécessaire.", sum(g["montant_cents"] for g in compenses))
        e.suite("Lettrer le 471", "Lettre le compte 471")

    factures = [f for f in lire_lignes(db, company.id, _FACTURES, fiscal_year_id=fy.id, non_lettrees=True)
                if (f.montant > 0) == f.compte.startswith("411")]
    par_montant: Dict[int, List[Ligne]] = defaultdict(list)
    for f in factures:
        par_montant[-f.montant].append(f)
    # Une sortie d'argent (471 au débit) règle un fournisseur, une entrée règle un client : le signe le dit déjà
    possibles = {l.id: par_montant[l.montant] for l in ouvertes}
    preuves = {l.id: [f for f in possibles[l.id] if (f.ref and f.ref in l.citees) or cite(f.nom_tiers, l.libelle)] for l in ouvertes}
    demandes = Counter(f.id for l in ouvertes for f in preuves[l.id])
    prises: set = set()
    reste: List[Ligne] = []

    for l in sorted(ouvertes, key=lambda l: (not preuves[l.id], l.date, l.id)):
        libres = [f for f in preuves[l.id] if f.id not in prises]
        seule = len(preuves[l.id]) == 1 and demandes[preuves[l.id][0].id] == 1
        simples = [f for f in possibles[l.id] if f.id not in prises]
        if (libres or simples) and find_vat_lock(db, company.id, fy.id, l.date):
            e.signaler("Période de TVA verrouillée", f"{l.libelle}, {euros(l.montant)} le {jour(l.date)} : une facture du même montant est ouverte.",
                       "Déverrouillez la période ou imputez la ligne à la main sur la période suivante.", l.montant, lignes=[l.resume()])
        elif libres:
            f = libres[0]
            prises.add(f.id)
            motif = f"Règle la facture {f.piece or f.libelle} du {jour(f.date)} : même montant, " + ("numéro cité" if f.ref and f.ref in l.citees else "tiers cité")
            if not seule:
                _imputer(e, l, A_CONFIRMER, f"{motif}, mais plusieurs factures ou opérations se ressemblent : est-ce bien celle-ci ?", f.compte, f)
            elif f.date > l.date:
                _imputer(e, l, A_CONFIRMER, f"{motif}, mais la facture est postérieure au règlement : est-ce un acompte ?", f.compte, f)
            else:
                _imputer(e, l, CERTAIN, motif, f.compte, f)
        elif len(simples) == 1:
            prises.add(simples[0].id)
            f = simples[0]
            _imputer(e, l, A_CONFIRMER, f"Même montant que la facture {f.piece or f.libelle} de {f.nom_tiers or 'tiers inconnu'} du {jour(f.date)}, "
                     "mais le libellé ne cite ni le tiers ni le numéro : est-ce bien elle ?", f.compte, f)
        else:
            reste.append(l)

    pieces = [p for p in lire_pieces(db, company.id) if not p.ecriture_id and p.ttc]
    habitudes = _habitudes(db, company.id) if reste else []
    questions: Dict[str, List[Ligne]] = defaultdict(list)
    for l in reste:
        piece = next((p for p in pieces if p.ttc == abs(l.montant) and (cite(p.tiers, l.libelle) or not l.libelle)), None)
        if piece:
            e.signaler("Une pièce attend dans la GED", f"{piece.fichier} porte le même montant que « {l.libelle} », {euros(l.montant)} le {jour(l.date)}.",
                       "Saisissez la facture, puis relancez cette mission : la ligne du 471 la soldera.", l.montant, lignes=[l.resume()])
            e.suite("Saisir les factures en attente", "Saisis les factures en attente")
            continue
        connus = mots(l.libelle)
        cles = [h for h in habitudes if connus and max(sorted(connus), key=len) in h[0] and h[2] == (1 if l.montant > 0 else -1)]
        comptes = {h[1] for h in cles}
        if len(cles) >= 2 and len(comptes) == 1:
            compte = comptes.pop()
            _imputer(e, l, A_CONFIRMER, f"Passé {len(cles)} fois en {compte}, la dernière le {jour(max(h[3] for h in cles))} : même nature ? "
                     "Aucune TVA n'est déduite sans facture.", compte)
            continue
        if len(possibles[l.id]) > 1:
            e.signaler("Plusieurs factures possibles", f"« {l.libelle} », {euros(l.montant)} le {jour(l.date)} : {len(possibles[l.id])} factures ouvertes ont ce montant.",
                       "Demandez au client laquelle est réglée.", l.montant, lignes=[l.resume()])
        questions[l.compte].append(l)

    a_demander: List[str] = []
    for compte, lignes in questions.items():
        textes = {l.id: f"- {jour(l.date)}, {euros(abs(l.montant))} {'payés' if l.montant > 0 else 'reçus'}, « {l.libelle} » : "
                  + ("à quoi correspond cette dépense ? Merci de joindre la facture." if l.montant > 0 else "d'où vient cette somme ?") for l in lignes}
        a_demander += textes.values()
        nouvelles = sans_deja_demande(list(textes.values()), question_existante(db, company.id, fy.id, compte)[0])
        if nouvelles:
            e.groupe(f"question{compte}", A_CONFIRMER, "Questions au client",
                     f"Enregistrer {len(nouvelles)} question(s) sur le compte {compte}, qui passe « à justifier ». Les lignes restent au 471.",
                     sum(abs(l.montant) for l in lignes if textes[l.id] in nouvelles),
                     {"type": "REVISER", "compte": compte, "question": "\n".join(nouvelles), "statut": "A_JUSTIFIER"},
                     lignes=[l.resume() for l in lignes if textes[l.id] in nouvelles], compte=compte)
    if a_demander:
        e.nombre("Lignes sans explication", len(a_demander))
        e.message("Questions au client", "Bonjour,\n\nPour finaliser votre comptabilité, pouvez-vous nous préciser ces opérations ?\n\n" + "\n".join(a_demander) + "\n\nMerci d'avance.")
    e.resume = f"{len(ouvertes) + sum(len(g['ligne_ids']) for g in compenses)} lignes ouvertes, solde de {euros(solde)}."
    return e
