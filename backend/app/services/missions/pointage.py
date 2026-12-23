"""
Mission « Pointage » : associe les lignes d'un compte 512 aux opérations du relevé importé, puis prouve l'écart.

    Solde comptable à la date d'arrêté
  − lignes comptables sans opération au relevé
  + opérations du relevé sans ligne comptable
  = Solde théorique du relevé, à comparer au solde réel

L'analyse ne modifie rien. Un cas « à confirmer » compte comme non pointé des deux côtés tant qu'il n'est pas tranché.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from ...models import Account, BankTransaction, FiscalYear
from .commun import Budget, Ligne, euros, jour, lire_lignes, references, sans_accent, sommes_exactes, total

CERTAIN, A_CONFIRMER = "CERTAIN", "A_CONFIRMER"
_AVANT, _AVANT_CHEQUE, _APRES = 10, 60, 5  # jours entre l'écriture et la banque
_LOIN = 60


@dataclass
class Operation:
    id: int
    date: date
    libelle: str
    montant: int  # centimes, entrée d'argent positive : même signe que le débit du 512
    ecriture_id: Optional[int]
    rapprochee: bool
    compte_suggere: str
    citees: frozenset

    def resume(self) -> dict:
        return {"operation_id": self.id, "date": self.date.isoformat(), "libelle": self.libelle, "montant": self.montant / 100,
                "compte_suggere": self.compte_suggere}


def comptes_de_banque(db: Session, company_id: int, fy: FiscalYear) -> List[dict]:
    """Comptes 512 mouvementés sur l'exercice ou présents dans les relevés importés."""
    numeros = {l.compte for l in lire_lignes(db, company_id, ["512"], fiscal_year_id=fy.id)}
    numeros |= {(n or "512000") for (n,) in db.query(BankTransaction.bank_account).filter(BankTransaction.company_id == company_id).distinct()}
    noms = dict(db.query(Account.number, Account.label).filter(Account.company_id == company_id, Account.number.in_(numeros)).all())
    return [{"compte": n, "libelle": noms.get(n, "Banque")} for n in sorted(numeros)]


def _lire_operations(db: Session, company_id: int, compte: str, du: date, au: date) -> tuple[List[Operation], int]:
    rows = (
        db.query(BankTransaction)
        .filter(
            BankTransaction.company_id == company_id,
            BankTransaction.booking_date >= du,
            BankTransaction.booking_date <= au,
        )
        .order_by(BankTransaction.booking_date, BankTransaction.id)
        .all()
    )
    ops, devises = [], 0
    for t in rows:
        if (t.bank_account or "512000") != compte or t.is_pending or not t.amount_cents:
            continue
        if (t.currency or "EUR").upper() != "EUR":
            devises += 1
            continue
        ops.append(Operation(t.id, t.booking_date, t.label or "", int(t.amount_cents), t.linked_entry_id, bool(t.reconciled),
                             t.suggested_account or "", references(t.label)))
    return ops, devises


def montants_des_operations(db: Session, company_id: int, compte: str, du: date, au: date) -> Dict[int, int]:
    return {o.id: o.montant for o in _lire_operations(db, company_id, compte, du, au)[0]}


def _cheque(op: Operation, ligne: Ligne) -> bool:
    texte = sans_accent(f"{op.libelle} {ligne.libelle} {ligne.piece}")
    return op.montant < 0 and any(m in texte for m in ("cheque", "chq", "chque"))


def _dans_les_delais(op: Operation, ligne: Ligne) -> bool:
    ecart = (op.date - ligne.date).days
    return -_APRES <= ecart <= (_AVANT_CHEQUE if _cheque(op, ligne) else _AVANT)


def _designation(x) -> str:
    return f"« {x.libelle[:60]} » du {jour(x.date)}"


class _Rapprochement:
    def __init__(self, ops: List[Operation], lignes: List[Ligne]):
        self.ops: Dict[int, Operation] = {o.id: o for o in ops}
        self.lignes: Dict[int, Ligne] = {l.id: l for l in lignes}
        self.certains: List[tuple] = []  # (lignes, opérations, motif)
        self.a_confirmer: List[tuple] = []
        self.signalements: List[dict] = []
        self.budget = Budget()

    def associer(self, lignes: Sequence[Ligne], ops: Sequence[Operation], motif: str) -> None:
        self.certains.append((list(lignes), list(ops), motif))
        for l in lignes:
            del self.lignes[l.id]
        for o in ops:
            del self.ops[o.id]

    def liens_valides(self, liens: Sequence[tuple]) -> None:
        """Regroupements déjà validés par l'utilisateur : une remise groupée ne se retrouve pas ligne à ligne."""
        for ligne_ids, op_ids in liens:
            lignes = [self.lignes[i] for i in ligne_ids if i in self.lignes and self.lignes[i].pointee]
            ops = [self.ops[i] for i in op_ids if i in self.ops]
            if len(lignes) == len(ligne_ids) and ops and len(ops) == len(op_ids) and total(lignes) == sum(o.montant for o in ops):
                self.associer(lignes, ops, "Déjà pointée")

    def signaler(self, titre: str, detail: str, conseil: str, montant: int = 0, lignes=(), ops=()) -> None:
        self.signalements.append({
            "titre": titre, "detail": detail, "conseil": conseil, "montant_cents": abs(montant),
            "lignes": [l.resume() for l in lignes], "operations": [o.resume() for o in ops],
        })

    def liens_directs(self) -> None:
        for op in list(self.ops.values()):
            if op.ecriture_id is None:
                continue
            de_l_ecriture = [l for l in self.lignes.values() if l.entry_id == op.ecriture_id]
            exacte = next((l for l in de_l_ecriture if l.montant == op.montant), None)
            if exacte:
                self.associer([exacte], [op], "Opération déjà rapprochée de cette écriture dans ZLCompta")

    def deja_pointees(self) -> None:
        ops_du_montant = defaultdict(list)
        for op in self.ops.values():
            ops_du_montant[op.montant].append(op)
        paires = [
            (abs((op.date - l.date).days), l, op)
            for l in self.lignes.values() if l.pointee and not l.a_nouveau
            for op in ops_du_montant.get(l.montant, ()) if abs((op.date - l.date).days) <= _LOIN
        ]
        for _, ligne, op in sorted(paires, key=lambda p: (p[0], p[1].id, p[2].id)):
            if ligne.id in self.lignes and op.id in self.ops:
                self.associer([ligne], [op], "Déjà pointée")

    def remises_deja_pointees(self) -> None:
        """Lignes pointées à la main pour une seule opération : sinon celle-ci passerait pour oubliée."""
        for op in list(self.ops.values()):
            candidats = [l for l in self.lignes.values() if l.pointee and not l.a_nouveau and l.montant * op.montant > 0 and _dans_les_delais(op, l)]
            solutions = sommes_exactes(sorted(candidats, key=lambda l: abs((l.date - op.date).days))[:20], op.montant, 5, self.budget)
            if len(solutions) == 1:
                self.associer(solutions[0], [op], "Déjà pointée")

    def _candidats(self, delais=_dans_les_delais) -> tuple[dict, dict]:
        par_montant = defaultdict(list)
        for l in self.lignes.values():
            if not l.pointee and not l.a_nouveau:
                par_montant[l.montant].append(l)
        pour_op, pour_ligne = defaultdict(list), defaultdict(list)
        for op in self.ops.values():
            for l in par_montant.get(op.montant, ()):
                if delais(op, l):
                    pour_op[op.id].append(l)
                    pour_ligne[l.id].append(op)
        return pour_op, pour_ligne

    def certaines(self) -> None:
        """Une seule candidate de chaque côté, ou une seule qui porte la même référence. Recommence tant que cela dénoue des cas."""
        while True:
            pour_op, pour_ligne = self._candidats()
            trouvees = []
            for op_id, lignes in pour_op.items():
                op = self.ops[op_id]
                if len(lignes) == 1 and len(pour_ligne[lignes[0].id]) == 1:
                    trouvees.append((lignes[0], op, "Même montant, même sens, dates proches"))
                    continue
                meme_ref = [l for l in lignes if l.citees & op.citees]
                if len(meme_ref) == 1 and sum(1 for o in pour_ligne[meme_ref[0].id] if o.citees & meme_ref[0].citees) == 1:
                    trouvees.append((meme_ref[0], op, "Même montant et même référence"))
            for ligne, op, motif in trouvees:
                if ligne.id in self.lignes and op.id in self.ops:
                    self.associer([ligne], [op], motif)
            if not trouvees:
                return

    def _proposer(self, lignes: List[Ligne], ops: List[Operation], question: str) -> None:
        self.a_confirmer.append((lignes, ops, question))

    def douteuses(self) -> set[int]:
        """Paires à trancher : la plus proche en date est proposée, jamais retenue d'office."""
        lignes_prises: set[int] = set()
        ops_prises: set[int] = set()

        def proposer_paires(delais, question) -> None:
            pour_op, pour_ligne = self._candidats(delais)
            paires = sorted(
                ((abs((self.ops[o].date - l.date).days), o, l) for o, ls in pour_op.items() for l in ls),
                key=lambda p: (p[0], p[1], p[2].id),
            )
            for ecart, op_id, ligne in paires:
                if op_id in ops_prises or ligne.id in lignes_prises:
                    continue
                op = self.ops[op_id]
                self._proposer([ligne], [op], question(op, ligne, len(pour_op[op_id]), len(pour_ligne[ligne.id]), ecart))
                ops_prises.add(op_id)
                lignes_prises.add(ligne.id)

        proposer_paires(
            _dans_les_delais,
            lambda op, l, nl, no, _: f"{nl} écriture(s) et {no} opération(s) possibles à {euros(abs(op.montant))} : "
            f"{_designation(l)} est-elle bien l'opération {_designation(op)} ?",
        )
        proposer_paires(
            lambda op, l: abs((op.date - l.date).days) <= _LOIN,
            lambda op, l, _nl, _no, ecart: f"Même montant, mais {ecart} jours d'écart entre {_designation(l)} et l'opération {_designation(op)} : est-ce la même ?",
        )
        # Remise groupée : plusieurs lignes comptables pour une seule opération
        for op in sorted(self.ops.values(), key=lambda o: -abs(o.montant)):
            if op.id in ops_prises:
                continue
            candidats = [
                l for l in self.lignes.values()
                if l.id not in lignes_prises and not l.pointee and not l.a_nouveau
                and l.montant * op.montant > 0 and abs(l.montant) < abs(op.montant) and _dans_les_delais(op, l)
            ]
            candidats = sorted(candidats, key=lambda l: abs((l.date - op.date).days))[:20]
            solutions = sommes_exactes(candidats, op.montant, 5, self.budget)
            if len(solutions) == 1:
                self._proposer(
                    list(solutions[0]), [op],
                    f"{len(solutions[0])} écritures font ensemble {euros(abs(op.montant))}, le montant de l'opération {_designation(op)} : est-ce une remise groupée ?",
                )
                ops_prises.add(op.id)
                lignes_prises.update(l.id for l in solutions[0])
        return lignes_prises | {-o for o in ops_prises}

    def erreurs_de_saisie(self, pris: set[int]) -> None:
        ops = [o for o in self.ops.values() if -o.id not in pris]
        vues: set[int] = set()
        for ligne in self.lignes.values():
            if ligne.id in pris or ligne.pointee or ligne.a_nouveau:
                continue
            for op in ops:
                if op.id in vues or not _dans_les_delais(op, ligne):
                    continue
                ecart = abs(ligne.montant - op.montant)
                if op.montant == -ligne.montant:
                    titre, cause = "Sens inversé", "le débit et le crédit semblent inversés"
                elif op.montant * ligne.montant > 0 and sorted(str(op.montant)) == sorted(str(ligne.montant)):
                    titre, cause = "Chiffres inversés", "deux chiffres semblent inversés"
                elif op.montant * ligne.montant > 0 and ecart % 9 == 0 and ecart * 10 <= abs(op.montant) and ligne.citees & op.citees:
                    titre, cause = "Montant proche", "même référence et écart divisible par 9"
                else:
                    continue
                vues.add(op.id)
                self.signaler(
                    titre,
                    f"{_designation(ligne)} : {euros(ligne.montant)} en comptabilité, {euros(op.montant)} à la banque ; {cause}",
                    "Ne pointez pas : corrigez l'écriture d'après la pièce, puis relancez le pointage.",
                    ecart, [ligne], [op],
                )
                break


def analyser(db: Session, company_id: int, fy: FiscalYear, compte: str, arrete: date, solde_releve_cents: int, liens: Sequence[tuple] = ()) -> dict:
    toutes = [l for l in lire_lignes(db, company_id, [compte], fiscal_year_id=fy.id, au=arrete) if l.compte == compte]
    ops, en_devise = _lire_operations(db, company_id, compte, fy.start_date, arrete)
    premiere_op = ops[0].date if ops else None
    solde_ouverture = solde_releve_cents - sum(o.montant for o in ops)

    r = _Rapprochement(ops, toutes)
    r.liens_valides(liens)
    r.liens_directs()
    r.deja_pointees()
    r.certaines()
    r.remises_deja_pointees()
    _exercice_precedent(db, company_id, fy, compte, r)
    pris = r.douteuses()
    r.erreurs_de_saisie(pris)

    a_nouveaux = [l for l in r.lignes.values() if l.a_nouveau]
    if a_nouveaux and ops and total(a_nouveaux) == solde_ouverture:
        for l in a_nouveaux:
            r.certains.append(([l], [], "À-nouveau égal au solde d'ouverture du relevé"))
    for l in a_nouveaux:
        del r.lignes[l.id]

    for l in r.lignes.values():
        # Avant la première opération importée, une ligne pointée l'a été sur un relevé que ZLCompta n'a pas
        if l.pointee and premiere_op and l.date >= premiere_op:
            r.signaler("Ligne pointée sans opération", f"{_designation(l)} ({euros(l.montant)}) est pointée mais absente du relevé",
                       "Vérifiez le relevé, puis dépointez la ligne si elle n'y figure pas.", l.montant, [l])

    en_compta = [l for l in r.lignes.values() if not l.pointee]
    en_banque = list(r.ops.values())
    solde_comptable = total(toutes)
    theorique = solde_comptable - total(en_compta) + sum(o.montant for o in en_banque)

    if premiere_op and any(not l.pointee and not l.a_nouveau and (premiere_op - l.date).days > _AVANT for l in r.lignes.values()):
        r.signaler("Relevé incomplet", f"Les opérations importées commencent le {jour(premiere_op)}, alors que des écritures non pointées sont plus anciennes",
                   "Importez les relevés manquants dans le module Banque, puis relancez le pointage.")
    if en_devise:
        r.signaler("Opérations en devise", f"{en_devise} opération(s) en devise ne sont pas prises en compte", "Pointez-les à la main.")
    a_ne_pas_ressaisir = [o for _, os, _ in r.certains for o in os if not o.rapprochee and o.ecriture_id is None]
    if a_ne_pas_ressaisir:
        r.signaler(
            "Opérations déjà comptabilisées", f"{len(a_ne_pas_ressaisir)} opération(s) encore « en suspens » dans le module Banque ont déjà leur écriture",
            "Ne les comptabilisez pas dans le module Banque : l'opération serait saisie deux fois.",
        )

    def groupe(categorie, lignes, operations, motif):
        return {
            "key": f"p{min(l.id for l in lignes)}", "categorie": categorie, "compte": compte, "motif": motif,
            "tiers": lignes[0].libelle[:80] if len(lignes) == 1 else f"{len(lignes)} écritures",
            "montant_cents": total(lignes), "ligne_ids": [l.id for l in lignes],
            "attendu": {str(l.id): l.montant for l in lignes},
            "lignes": [l.resume() for l in lignes], "operations": [o.resume() for o in operations],
        }

    de_l_exercice = {l.id for l in toutes}
    certains = [
        groupe(CERTAIN, ls, os, motif) for ls, os, motif in r.certains
        if all(l.id in de_l_exercice and not l.pointee for l in ls)
    ]
    certains.sort(key=lambda g: (g["lignes"][0]["date"], g["key"]))
    a_confirmer = [groupe(A_CONFIRMER, ls, os, question) for ls, os, question in r.a_confirmer]
    proposees = {i for g in a_confirmer for i in g["ligne_ids"]} | {-o["operation_id"] for g in a_confirmer for o in g["operations"]}
    return {
        "compte": compte,
        "date_arrete": arrete.isoformat(),
        "nb_operations": len(ops),
        "nb_ecritures": len(toutes),
        "deja_pointees": sum(1 for l in toutes if l.pointee),
        "etat": {
            "solde_comptable_cents": solde_comptable,
            "en_compta_pas_en_banque_cents": total(en_compta),
            "en_banque_pas_en_compta_cents": sum(o.montant for o in en_banque),
            "solde_theorique_cents": theorique,
            "solde_releve_cents": solde_releve_cents,
            "ecart_cents": solde_releve_cents - theorique,
        },
        "groupes": certains + a_confirmer,
        "signalements": r.signalements,
        "certains": len(certains),
        "lignes_certaines": sum(len(g["ligne_ids"]) for g in certains),
        "montant_certain_cents": sum(abs(g["montant_cents"]) for g in certains),
        "a_confirmer": len(a_confirmer),
        "en_compta_pas_en_banque": [l.resume() for l in en_compta if l.id not in proposees],
        "en_banque_pas_en_compta": [o.resume() for o in en_banque if -o.id not in proposees],
        "partielle": r.budget.epuise,
    }


def _exercice_precedent(db: Session, company_id: int, fy: FiscalYear, compte: str, r: _Rapprochement) -> None:
    """Chèque émis en décembre et débité en janvier : son écriture est dans l'exercice précédent, déjà comprise dans l'à-nouveau."""
    anciennes = [
        l for l in lire_lignes(db, company_id, [compte], du=fy.start_date - timedelta(days=_LOIN), au=fy.start_date - timedelta(days=1))
        if l.compte == compte and not l.pointee and not l.a_nouveau
    ]
    if not anciennes:
        return
    possibles, _ = r._candidats()
    for l in anciennes:
        ops = [o for o in r.ops.values() if o.id not in possibles and o.montant == l.montant and _dans_les_delais(o, l)]
        memes = [m for m in anciennes if m.montant == l.montant]
        if len(ops) == 1 and len(memes) == 1:
            r.lignes[l.id] = l
            r.associer([l], [ops[0]], "Écriture de l'exercice précédent")
