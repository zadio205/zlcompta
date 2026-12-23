"""
Mission « Lettrage » : relie chaque facture à son règlement et classe les cas.

- CERTAIN    : même tiers, total exact, et référence citée ou montant unique des deux côtés ;
- A_CONFIRMER : total exact, mais un doute (montants identiques, tiers absent, règlement antérieur…) ;
- signalement : à ne pas lettrer (écart, tiers différents, doublon probable).

L'analyse ne modifie rien. Le lettrage ne change aucun solde.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Dict, List, Sequence

from sqlalchemy.orm import Session

from ...models import FiscalYear
from .commun import Budget, Ligne, euros, jour, lire_lignes, sommes_exactes, total

COMPTES_PAR_DEFAUT = ("411", "401")
CERTAIN, A_CONFIRMER = "CERTAIN", "A_CONFIRMER"
_JOURS_DOUBLON = 7
_ECART_MAX = 5000  # 50 € et 3 % : au-delà, ce sont deux opérations sans rapport
_CANDIDATS_MAX = 25


class _Analyse:
    def __init__(self) -> None:
        self.groupes: List[dict] = []
        self.signalements: List[dict] = []
        self.budget = Budget()

    def groupe(self, categorie: str, lignes: Sequence[Ligne], motif: str) -> None:
        lignes = sorted(lignes, key=lambda l: (l.date, l.id))
        if categorie == CERTAIN and _regle_avant_facture(lignes):
            categorie, motif = A_CONFIRMER, f"{motif}, mais le règlement est antérieur à la facture : est-ce bien le sien ?"
        nommee = next((l for l in lignes if l.tiers), lignes[0])
        self.groupes.append({
            "key": f"g{min(l.id for l in lignes)}",  # une ligne n'est que dans un groupe
            "categorie": categorie,
            "compte": lignes[0].compte,
            "tiers": nommee.nom_tiers or "Sans tiers",
            "motif": motif,
            "montant_cents": sum(l.montant for l in lignes if l.montant > 0),
            "ligne_ids": [l.id for l in lignes],
            "lignes": [l.resume() for l in lignes],
        })

    def signaler(self, titre: str, lignes: Sequence[Ligne], detail: str, conseil: str, montant: int = 0) -> None:
        self.signalements.append({
            "titre": titre,
            "compte": lignes[0].compte,
            "tiers": next((l.nom_tiers for l in lignes if l.nom_tiers), "Sans tiers"),
            "detail": detail,
            "conseil": conseil,
            "montant_cents": abs(montant),
            "lignes": [l.resume() for l in lignes],
        })


def _sens_facture(compte: str) -> int:
    """Côté des factures : débit (+1) pour les clients, crédit (-1) pour les fournisseurs, inconnu (0) ailleurs."""
    return 1 if compte.startswith("41") else -1 if compte.startswith("40") else 0


def _regle_avant_facture(lignes: Sequence[Ligne]) -> bool:
    sens = _sens_facture(lignes[0].compte)
    factures = [l.date for l in lignes if l.montant * sens > 0]
    reglements = [l.date for l in lignes if l.montant * sens < 0]
    return bool(factures and reglements) and min(reglements) < min(factures)


def _tiers_connu(ligne: Ligne) -> bool:
    # « 411DUPONT » : le compte est celui d'un seul client
    return bool(ligne.tiers) or not ligne.compte.isdigit()


def _designation(l: Ligne) -> str:
    return f"{l.piece or l.libelle} du {jour(l.date)}"


def _autre_facture_citee(debit: Ligne, credit: Ligne) -> str:
    """Référence de même forme que celle de la facture (FA-2025-012), mais différente, citée par le règlement."""
    facture, reglement = (debit, credit) if debit.montant * _sens_facture(debit.compte) > 0 else (credit, debit)
    if not facture.ref or facture.ref.isdigit():
        return ""
    forme = re.sub(r"\d", "9", facture.ref)
    autres = reglement.citees - {facture.ref, reglement.ref}
    return next((r for r in sorted(autres) if re.sub(r"\d", "9", r) == forme), "")


def _composantes(lignes: List[Ligne]) -> List[List[Ligne]]:
    """Lignes de sens opposés reliées par une référence citée. Une référence portée par plusieurs factures ne relie rien."""
    porteurs: Dict[tuple, set] = defaultdict(set)
    for l in lignes:
        if l.ref:
            porteurs[(l.ref, l.montant > 0)].add(l.entry_id)
    parent = {l.id: l.id for l in lignes}

    def racine(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    citant = defaultdict(list)
    for l in lignes:
        for r in l.citees:
            citant[r].append(l)
    for l in lignes:
        if not l.ref or len(porteurs[(l.ref, l.montant > 0)]) > 1:
            continue
        for autre in citant[l.ref]:
            if (autre.montant > 0) != (l.montant > 0):
                parent[racine(autre.id)] = racine(l.id)
    groupes = defaultdict(list)
    for l in lignes:
        groupes[racine(l.id)].append(l)
    return [g for g in groupes.values() if len(g) > 1]


def _doublons(a: _Analyse, lignes: List[Ligne]) -> None:
    sens = _sens_facture(lignes[0].compte)
    par_montant = defaultdict(list)
    for l in lignes:
        if l.montant * sens > 0 and not l.a_nouveau:
            par_montant[l.montant].append(l)
    for memes in par_montant.values():
        for i, l in enumerate(memes):
            for m in memes[i + 1:]:
                if l.entry_id == m.entry_id:
                    continue
                meme_ref = l.ref and l.ref == m.ref
                # Les numéros de nos propres factures de vente sont fiables : seuls les achats se jugent sur la date
                proches = sens < 0 and (m.date - l.date).days <= _JOURS_DOUBLON
                if meme_ref or proches:
                    a.signaler(
                        "Doublon probable", [l, m],
                        f"Deux factures de {euros(abs(l.montant))} : {_designation(l)} et {_designation(m)}",
                        "Vérifiez les deux pièces avant de lettrer, et supprimez l'écriture en trop s'il s'agit de la même facture.",
                        l.montant,
                    )
                    break


def _analyser_tiers(a: _Analyse, lignes: List[Ligne]) -> List[Ligne]:
    """Classe les lignes d'un compte et d'un tiers. Renvoie celles qui restent seules."""
    connu = _tiers_connu(lignes[0])
    categorie = CERTAIN if connu else A_CONFIRMER
    reserve = "" if connu else " ; aucun tiers sur ces lignes : est-ce bien le même ?"
    if connu:
        _doublons(a, lignes)

    prises: set[int] = set()
    # 1. Référence de la facture citée par le règlement
    for groupe in _composantes(lignes):
        ecart = total(groupe)
        if ecart == 0:
            a.groupe(categorie, groupe, "Référence citée et total exact" + reserve)
        elif connu:
            sens = _sens_facture(groupe[0].compte)
            partiel = ecart * sens > 0
            a.signaler(
                "Règlement partiel ou écart" if partiel else "Règlement supérieur à la facture", groupe,
                f"{' + '.join(_designation(l) for l in groupe[:4])} : écart de {euros(abs(ecart))}",
                "Ne lettrez pas. Attendez le solde, ou passez l'écart en 658/758 (différence de règlement), "
                "665/765 (escompte) ou 627 (frais bancaires).",
                ecart,
            )
        else:
            continue
        prises.update(l.id for l in groupe)

    # 2. Montant identique
    par_montant = defaultdict(lambda: ([], []))
    for l in lignes:
        if l.id not in prises:
            par_montant[abs(l.montant)][l.montant < 0].append(l)
    doute = False
    for montant, (debits, credits) in par_montant.items():
        if not debits or not credits:
            continue
        if len(debits) == len(credits) == 1:
            autre = _autre_facture_citee(debits[0], credits[0])
            if autre:
                a.groupe(A_CONFIRMER, [debits[0], credits[0]], f"Même montant, mais le règlement cite la pièce {autre} : est-ce bien cette facture ?")
            else:
                a.groupe(categorie, [debits[0], credits[0]], "Seule facture et seul règlement de ce montant" + reserve)
        else:
            doute = True
            for d, c in zip(debits, credits):
                a.groupe(
                    A_CONFIRMER, [d, c],
                    f"{len(debits)} débits et {len(credits)} crédits de {euros(montant)} : "
                    f"{_designation(d)} va-t-il avec {_designation(c)} ?",
                )
                prises.update((d.id, c.id))
            continue
        prises.update((debits[0].id, credits[0].id))

    # 3. Un règlement pour plusieurs factures, ou l'inverse
    reste = [l for l in lignes if l.id not in prises]
    if len(reste) >= 3 and total(reste) == 0:
        a.groupe(A_CONFIRMER if doute else categorie, reste, "Ces lignes soldent entièrement le tiers" + reserve)
        return []
    if not connu:
        return reste
    for seul in sorted(reste, key=lambda l: -abs(l.montant)):
        if seul.id in prises:
            continue
        candidats = [l for l in reste if l.id not in prises and l.montant * seul.montant < 0 and abs(l.montant) < abs(seul.montant)]
        candidats = sorted(candidats, key=lambda l: abs((l.date - seul.date).days))[:_CANDIDATS_MAX]
        solutions = sommes_exactes(candidats, -seul.montant, 4, a.budget)
        if len(solutions) == 1:
            groupe = [seul, *solutions[0]]
            a.groupe(
                A_CONFIRMER, groupe,
                f"{_designation(seul)} ({euros(abs(seul.montant))}) = {' + '.join(_designation(l) for l in solutions[0])} : "
                "total exact, sans référence. Est-ce bien ce regroupement ?",
            )
            prises.update(l.id for l in groupe)
        elif solutions:
            a.signaler(
                "Plusieurs regroupements possibles", [seul],
                f"{_designation(seul)} ({euros(abs(seul.montant))}) peut solder plusieurs combinaisons de lignes",
                "Demandez le détail du règlement au tiers, puis lettrez à la main dans le grand livre.",
                seul.montant,
            )
            prises.add(seul.id)
    reste = [l for l in reste if l.id not in prises]

    # 4. Écart de règlement
    for reglement in [l for l in reste if l.montant * _sens_facture(l.compte) < 0]:
        factures = [
            f for f in reste
            if f.id not in prises and f.montant * reglement.montant < 0
            and abs(f.montant + reglement.montant) <= min(_ECART_MAX, abs(f.montant) * 3 // 100)
        ]
        if reglement.id in prises or not factures:
            continue
        facture = min(factures, key=lambda f: abs(f.montant + reglement.montant))
        ecart = facture.montant + reglement.montant
        a.signaler(
            "Écart de règlement", [facture, reglement],
            f"{_designation(facture)} et {_designation(reglement)} : {euros(abs(ecart))} d'écart",
            "Ne lettrez pas avec un écart. Passez-le d'abord en 658/758 (différence de règlement), "
            "665/765 (escompte) ou 627 (frais bancaires).",
            ecart,
        )
        prises.update((facture.id, reglement.id))
    return [l for l in reste if l.id not in prises]


def _croiser_tiers(a: _Analyse, reste: List[Ligne]) -> None:
    """Lignes restées seules dont le montant existe en face chez un autre tiers, ou sur une ligne sans tiers."""
    par_montant = defaultdict(lambda: ([], []))
    for l in reste:
        par_montant[abs(l.montant)][l.montant < 0].append(l)
    for montant, (debits, credits) in par_montant.items():
        if len(debits) != 1 or len(credits) != 1:
            continue
        d, c = debits[0], credits[0]
        if d.tiers and c.tiers and d.tiers != c.tiers:
            a.signaler(
                "Tiers différents", [d, c],
                f"{euros(montant)} chez {d.nom_tiers} ({_designation(d)}) et chez {c.nom_tiers} ({_designation(c)})",
                "Ne lettrez pas : l'une des deux écritures est peut-être imputée au mauvais tiers.",
                montant,
            )
        elif d.tiers != c.tiers:
            seule = c if d.tiers else d
            a.groupe(
                A_CONFIRMER, [d, c],
                f"Même montant, mais aucun tiers sur {_designation(seule)} : est-ce bien {(d if d.tiers else c).nom_tiers} ?",
            )


def analyser(db: Session, company_id: int, fy: FiscalYear, comptes: Sequence[str] = COMPTES_PAR_DEFAUT) -> dict:
    lignes = lire_lignes(db, company_id, comptes, fiscal_year_id=fy.id, non_lettrees=True)
    par_compte: Dict[str, Dict[str, List[Ligne]]] = defaultdict(lambda: defaultdict(list))
    for l in lignes:
        par_compte[l.compte][l.tiers].append(l)
    a = _Analyse()
    for tiers in par_compte.values():
        reste: List[Ligne] = []
        for groupe in tiers.values():
            reste += _analyser_tiers(a, groupe)
        _croiser_tiers(a, reste)
    a.groupes.sort(key=lambda g: (g["categorie"] != CERTAIN, g["compte"], g["tiers"], g["lignes"][0]["date"]))
    a.signalements.sort(key=lambda s: -s["montant_cents"])
    certains = [g for g in a.groupes if g["categorie"] == CERTAIN]
    return {
        "comptes": list(comptes),
        "lignes_non_lettrees": len(lignes),
        "soldes_cents": {c: sum(total(g) for g in t.values()) for c, t in sorted(par_compte.items())},
        "groupes": a.groupes,
        "signalements": a.signalements,
        "certains": len(certains),
        "lignes_certaines": sum(len(g["ligne_ids"]) for g in certains),
        "montant_certain_cents": sum(g["montant_cents"] for g in certains),
        "a_confirmer": len(a.groupes) - len(certains),
        "partielle": a.budget.epuise,
    }
