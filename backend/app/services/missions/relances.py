"""
Mission « Balance âgée et relances » : relancer les bons clients, du bon montant.

Un client dont un règlement attend quelque part n'est pas relancé. Les messages sont préparés, jamais envoyés.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List

from sqlalchemy.orm import Session

from ...models import BankTransaction, CommercialDoc, Company, FacturXInvoice, FiscalYear, ThirdParty
from .commun import Ligne, euros, jour, lire_lignes, sans_accent, total
from .etude import A_CONFIRMER, CERTAIN, Etude, note_existante

_TRANCHES = ((0, "Non échu"), (30, "1 à 30 jours"), (60, "31 à 60 jours"), (90, "61 à 90 jours"))
_ACTIONS = ("", "rappel courtois", "relance ferme", "appel, puis mise en demeure", "mise en demeure, et avis sur la dépréciation (416 et 491)")
_FORMES = (" sarl", " sas", " sasu", " eurl", " sa ", " sci", " snc", " scop", " selarl", " association", " mairie", " commune")


def _tranche(retard: int) -> int:
    return next((i for i, (limite, _) in enumerate(_TRANCHES) if retard <= limite), len(_TRANCHES))


def _message(client: str, factures: List[tuple], total_du: int, pire: int, professionnel: bool) -> str:
    lignes = "\n".join(f"- {f.piece or f.libelle} du {jour(f.date)}, échue le {jour(ech)} : {euros(f.montant)}" for f, ech, _r in factures)
    debut = {
        1: "Sauf erreur de notre part, ces factures restent à régler :",
        2: "Malgré leur échéance dépassée, ces factures ne sont toujours pas réglées :",
        3: "Nous n'avons pas reçu le règlement de ces factures, échues depuis plus de deux mois :",
    }.get(pire, "Nous vous mettons en demeure de régler sous huit jours ces factures, échues depuis plus de trois mois :")
    fin = "Si votre paiement s'est croisé avec ce message, merci de ne pas en tenir compte."
    if pire >= 2 and professionnel:
        fin = ("Le retard de paiement ouvre droit à des pénalités et à une indemnité forfaitaire de 40 € par facture "
               "(Code de commerce, articles L441-10 et D441-5).\n" + fin)
    return f"Bonjour,\n\n{debut}\n\n{lignes}\n\nTotal dû : {euros(total_du)}\nCoordonnées de paiement : [à compléter]\n\n{fin}\n\nCordialement,"


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    auj = date.today()
    e = Etude(f"Relances clients au {jour(auj)}")
    toutes = lire_lignes(db, company.id, ["411"], fiscal_year_id=fy.id)
    ouvertes = lire_lignes(db, company.id, ["411"], fiscal_year_id=fy.id, non_lettrees=True)
    if not ouvertes:
        e.resume = "aucune créance client ouverte."
        return e
    echeances: Dict[int, date] = {}
    for modele in (FacturXInvoice, CommercialDoc):
        echeances.update({i: d for i, d in db.query(modele.linked_entry_id, modele.due_date).filter(modele.company_id == company.id, modele.linked_entry_id.is_not(None))})
    fiches = {(t.code_aux or "").strip().upper(): t for t in db.query(ThirdParty).filter(ThirdParty.company_id == company.id, ThirdParty.party_type == "CLIENT")}
    # Règlements qui attendent ailleurs : relevé non rapproché, compte d'attente, exercice suivant
    en_attente: Dict[int, str] = {}
    for t in db.query(BankTransaction).filter(BankTransaction.company_id == company.id, BankTransaction.reconciled.is_(False), BankTransaction.amount_cents > 0):
        en_attente.setdefault(t.amount_cents, f"une opération du relevé non rapprochée, du {jour(t.booking_date)}")
    for l in lire_lignes(db, company.id, ["471"], non_lettrees=True):
        if l.montant < 0:
            en_attente.setdefault(-l.montant, f"une somme reçue au 471 le {jour(l.date)}")
    regles_ensuite = {(l.tiers, -l.montant) for l in lire_lignes(db, company.id, ["411"], du=fy.end_date + timedelta(days=1)) if l.montant < 0 and l.tiers}

    par_client: Dict[tuple, List[Ligne]] = defaultdict(list)
    for l in ouvertes:
        par_client[(l.compte, l.tiers or ("" if l.compte.strip("0") == "411" else l.compte))].append(l)
    tranches = [0] * (len(_TRANCHES) + 1)
    noms: Dict[str, set] = defaultdict(set)
    retards: List[tuple] = []

    for (compte, code), lignes in par_client.items():
        nom = next((l.nom_tiers for l in lignes if l.nom_tiers), "") or (fiches[code.upper()].name if code.upper() in fiches else "") or f"Compte {compte} sans tiers"
        if code:
            noms[sans_accent(nom)].add(code)
        delai = fiches[code.upper()].payment_terms_days if code.upper() in fiches and fiches[code.upper()].payment_terms_days is not None else 30
        factures = []
        for l in lignes:
            ech = echeances.get(l.entry_id) or (l.date if l.montant < 0 or l.a_nouveau else l.date + timedelta(days=delai))
            retard = max(0, (auj - ech).days)
            tranches[_tranche(retard)] += l.montant
            if l.montant > 0:
                factures.append((l, ech, retard))
        solde, resumes = total(lignes), [l.resume() for l in lignes]
        if solde <= 0:
            if solde:
                e.signaler("Client créditeur", f"{euros(-solde)} en sa faveur : avoir, acompte ou trop-perçu.", "À traiter, pas à relancer.", solde, nom, resumes)
            continue
        echues = [f for f in factures if f[2] > 0]
        if not echues:
            continue
        if not code:
            e.signaler("Factures sans tiers", f"{euros(solde)} sur le {compte} sans nom de client.", "Précisez le tiers : ZLCompta ne sait pas qui relancer.", solde, nom, resumes)
        elif any(l.montant < 0 for l in lignes):
            e.signaler("Règlement ou avoir non lettré", f"Solde de {euros(solde)}, avec des sommes au crédit à rapprocher.",
                       "Lettrez d'abord ce client : on ne sait pas encore quelles factures sont dues.", solde, nom, resumes)
            e.suite("Lettrer les clients", "Lettre les clients")
        else:
            motif = next((en_attente[m] for m in [solde, *(f[0].montant for f in echues)] if m in en_attente), "")
            if not motif and any((code, f[0].montant) in regles_ensuite for f in echues):
                motif = "un règlement saisi sur l'exercice suivant"
            if motif:
                e.signaler("Règlement probable en attente", f"{euros(solde)} dus, mais {motif} porte le même montant.", "Relance suspendue : vérifiez cette opération.", solde, nom, resumes)
                continue
            retards.append((sum(f[0].montant for f in echues), nom, compte, code, echues))

    for du, nom, compte, code, echues in sorted(retards, key=lambda r: (-r[0], r[1])):
        fiche = fiches.get(code.upper())
        pro = bool(fiche and fiche.siren) or any(f in f" {sans_accent(nom)} " for f in _FORMES)
        pire = _tranche(max(r for _f, _e, r in echues))
        reprise = any(f.a_nouveau for f, _e, _r in echues)
        e.message(f"{nom} : {_ACTIONS[pire]}", _message(nom, sorted(echues, key=lambda f: f[1]), du, pire, pro))
        trace = f"Relance préparée ({_ACTIONS[pire]}) : {len(echues)} facture(s) échue(s), {euros(du)}."
        if trace in note_existante(db, company.id, fy.id, f"{compte}:{code}"):
            continue
        motif = f"{len(echues)} facture(s) échue(s), jusqu'à {max(r for _f, _e, r in echues)} jours de retard. Proposé : {_ACTIONS[pire]}."
        if reprise:
            motif += " Une facture vient de l'exercice précédent : son échéance réelle est à vérifier."
        e.groupe(f"{compte}-{code}", A_CONFIRMER if reprise else CERTAIN, nom, motif, du,
                 {"type": "REVISER", "compte": compte, "tiers": code, "note": trace}, lignes=[f.resume() for f, _e, _r in echues], compte=compte)

    for nom, codes in noms.items():
        if len(codes) > 1:
            e.signaler("Même client sous plusieurs codes", f"{', '.join(sorted(codes))} portent le même nom.", "Regroupez-les avant de relancer.", tiers=nom.upper())
    solde, repris = total(toutes), sum(tranches)
    for libelle, montant in zip([t[1] for t in _TRANCHES] + ["Plus de 90 jours"], tranches):
        e.montant(libelle, montant)
    e.montant("Total ouvert", repris)
    if solde != repris:
        e.signaler("Écart de contrôle", f"Les lignes ouvertes font {euros(repris)}, le solde du 411 {euros(solde)}.", "Un lettrage est déséquilibré : vérifiez le 411.", solde - repris)
    en_retard = sum(r[0] for r in retards)
    e.resume = f"{len(retards)} client(s) à relancer pour {euros(en_retard)}." if retards else "aucun client à relancer avec certitude."
    if retards and repris > 0:
        premier = max(retards)
        e.resume += f" Le premier, {premier[1]}, doit {euros(premier[0])}."
    return e
