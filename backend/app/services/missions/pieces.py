"""
Mission « Pièces manquantes » : ce que le client doit envoyer, sans lui demander ce qui est déjà dans la GED.

Écritures examinées = avec pièce + sans pièce + autre justificatif + sans facture par nature.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple

from sqlalchemy.orm import Session

from ...models import Company, FacturXInvoice, FiscalYear, JournalEntry
from .commun import centimes, euros, jour, reference, references
from .etude import A_CONFIRMER, CERTAIN, Etude, cite, ligne_ecran, lire_pieces, question_existante, sans_deja_demande

_SOURCES_SANS_FACTURE = ("AMORTISSEMENT", "REVISION_CUTOFF", "REVISION_CUTOFF_EXTOURNE", "CUTOFF", "EXTOURNE", "CESSION_IMMO", "EMPRUNT", "CLOTURE")
_COMPTES_SANS_FACTURE = ("603", "68", "28", "29", "69")
_INVENTAIRE = ("486", "487", "408", "418", "28", "29", "39", "49", "15")
_AUTRE_JUSTIFICATIF = {"64": "bulletins de paie ou DSN", "63": "avis d'imposition", "661": "échéancier du prêt", "627": "relevé bancaire"}
COMPTE_QUESTION = "401000"


@dataclass
class _SansPiece:
    ecriture: JournalEntry
    tiers: str
    ttc: int
    tva: int
    immobilisation: bool

    def resume(self) -> dict:
        e = self.ecriture
        return ligne_ecran(e.id, e.ecriture_date, e.piece_ref, self.tiers or e.label, self.ttc)

    def demande(self) -> str:
        ref = f", réf. {self.ecriture.piece_ref}" if reference(self.ecriture.piece_ref) else ""
        return f"- {jour(self.ecriture.piece_date or self.ecriture.ecriture_date)}, {self.tiers or self.ecriture.label}, {euros(self.ttc)}{ref}"


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    return etudier(db, company, fy)[0]


def etudier(db: Session, company: Company, fy: FiscalYear) -> Tuple[Etude, List[_SansPiece]]:
    """L'étude, et les écritures dont la facture est à demander au client (aussi proposées par l'espace client)."""
    e = Etude(f"Pièces manquantes, exercice {fy.millesime}")
    pieces = lire_pieces(db, company.id)
    justifiees = {p.ecriture_id for p in pieces if p.ecriture_id}
    justifiees |= {i for (i,) in db.query(FacturXInvoice.linked_entry_id).filter(FacturXInvoice.company_id == company.id) if i}
    avec = ecartees = 0
    autres: Dict[str, int] = defaultdict(int)
    manquantes: List[_SansPiece] = []
    for ecr in db.query(JournalEntry).filter(JournalEntry.company_id == company.id, JournalEntry.fiscal_year_id == fy.id).order_by(JournalEntry.ecriture_date, JournalEntry.id):
        comptes = [l.account_num for l in ecr.lines if l.account_num.startswith(("6", "2"))]
        if not comptes:
            continue
        if ecr.id in justifiees:
            avec += 1
        elif (ecr.journal_code.upper() in ("AN", "RAN", "ANO") or ecr.source in _SOURCES_SANS_FACTURE or (ecr.piece_ref or "").upper().startswith("EXT-")
              or all(c.startswith(_COMPTES_SANS_FACTURE) for c in comptes) or any(l.account_num.startswith(_INVENTAIRE) for l in ecr.lines)):
            ecartees += 1
        elif all(c.startswith(tuple(_AUTRE_JUSTIFICATIF)) for c in comptes):
            autres[next(v for k, v in _AUTRE_JUSTIFICATIF.items() if comptes[0].startswith(k))] += 1
        else:
            tiers = next((l.comp_aux_lib or l.comp_aux_num for l in ecr.lines if l.account_num.startswith("40") and (l.comp_aux_lib or l.comp_aux_num)), "")
            manquantes.append(_SansPiece(
                ecr, tiers or ecr.label, sum(centimes(l.debit) for l in ecr.lines),
                sum(centimes(l.debit) - centimes(l.credit) for l in ecr.lines if l.account_num.startswith("4456")),
                any(c.startswith("2") for c in comptes),
            ))

    libres = [p for p in pieces if not p.ecriture_id and p.ttc]
    prises: set = set()
    a_demander: List[_SansPiece] = []

    def preuve(m: _SansPiece, p) -> str:
        num = reference(p.numero)
        textes = [m.ecriture.label, m.ecriture.piece_ref, *(l.line_label for l in m.ecriture.lines)]
        if num and num in references(*textes):
            return "même montant et même numéro"
        if cite(p.tiers, *textes, m.tiers) and p.date in (m.ecriture.piece_date, m.ecriture.ecriture_date):
            return "même montant, même fournisseur et même date"
        return ""

    for m in manquantes:
        meme_montant = [p for p in libres if p.ttc == m.ttc and p.id not in prises]
        sures = [p for p in meme_montant if preuve(m, p)]
        p = sures[0] if sures else meme_montant[0] if len(meme_montant) == 1 else None
        if not p:
            a_demander.append(m)
            continue
        prises.add(p.id)
        certaine = len(sures) == 1
        if certaine:
            motif = f"{p.fichier} : {preuve(m, p)}"
        else:
            motif = f"{p.fichier} : {'plusieurs pièces se ressemblent' if sures else 'même montant seulement'}. Est-ce bien la facture de cette écriture ?"
        e.groupe(f"p{p.id}", CERTAIN if certaine else A_CONFIRMER, m.tiers, f"Déjà dans la GED. {motif}", m.ttc,
                 {"type": "RATTACHER", "piece_id": p.id, "ecriture_id": m.ecriture.id}, lignes=[m.resume()])

    vues: Dict[tuple, _SansPiece] = {}
    for m in manquantes:
        cle = (reference(m.ecriture.piece_ref), m.tiers, m.ttc)
        if cle[0] and cle in vues:
            e.signaler("Doublon possible", f"La pièce {m.ecriture.piece_ref} de {m.tiers} est passée deux fois, pour {euros(m.ttc)}.",
                       "Vérifiez avant de demander deux factures : l'une des écritures est peut-être de trop.", m.ttc, m.tiers, [vues[cle].resume(), m.resume()])
        vues[cle] = m

    a_demander.sort(key=lambda m: (m.tva <= 0, not m.immobilisation, -m.ttc))
    tva = sum(m.tva for m in a_demander if m.tva > 0)
    if tva:
        e.signaler("TVA déduite sans facture", f"{sum(1 for m in a_demander if m.tva > 0)} écritures, {euros(tva)} de TVA en jeu.",
                   "Sans facture, la déduction peut être remise en cause : ces pièces sont en tête de la demande.", tva)
    if a_demander:
        textes = [m.demande() for m in a_demander]
        compte = COMPTE_QUESTION
        nouvelles = sans_deja_demande(textes, question_existante(db, company.id, fy.id, compte)[0])
        if nouvelles:
            choisies = [m for m, t in zip(a_demander, textes) if t in nouvelles]
            e.groupe("question", A_CONFIRMER, "Demande au client", f"Garder la trace de {len(nouvelles)} pièce(s) demandée(s) dans la révision du compte {compte}.",
                     sum(m.ttc for m in choisies), {"type": "REVISER", "compte": compte, "question": "Pièces manquantes :\n" + "\n".join(nouvelles), "statut": "A_JUSTIFIER"},
                     lignes=[m.resume() for m in choisies], compte=compte)
        e.message("Demande de pièces au client", f"Bonjour,\n\nPour finaliser votre comptabilité {fy.millesime}, il nous manque {len(textes)} justificatif(s) :\n\n"
                  + "\n".join(textes) + "\n\nUne photo lisible ou le PDF suffit. Merci d'avance.")
    for nature, n in autres.items():
        e.signaler("Autre justificatif attendu", f"{n} écriture(s) sans facture par nature.", f"À justifier par : {nature}.")
    examinees = avec + len(manquantes) + sum(autres.values()) + ecartees
    e.nombre("Écritures examinées", examinees)
    e.nombre("Avec pièce", avec)
    e.nombre("Sans pièce", len(manquantes))
    e.nombre("Autre justificatif (paie, impôts, banque)", sum(autres.values()))
    e.nombre("Sans facture par nature", ecartees)
    e.montant("Montant des pièces à demander", sum(m.ttc for m in a_demander))
    if not examinees:
        e.resume = "aucune charge ni aucun investissement sur l'exercice."
        return e, []
    e.resume = f"{len(manquantes)} écriture(s) sans pièce sur {examinees} examinées, dont {len(a_demander)} à demander au client."
    return e, a_demander
