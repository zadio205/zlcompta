"""Lecture des lignes et outils communs aux missions. Tous les calculs se font en centimes entiers."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations
from typing import Iterable, List, Optional, Sequence

from sqlalchemy.orm import Session

from ...models import EntryLine, JournalEntry


def centimes(value) -> int:
    return round(float(value or 0.0) * 100)


def euros(cents: int) -> str:
    """12345678 → « 123 456,78 € »."""
    signe = "-" if cents < 0 else ""
    entier, reste = divmod(abs(cents), 100)
    return f"{signe}{entier:,}".replace(",", " ") + f",{reste:02d} €"


def jour(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def sans_accent(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", (texte or "").replace("’", "'").replace("\u202f", " ").replace("\xa0", " "))
    return "".join(c for c in decompose if not unicodedata.combining(c)).lower()


_DATE_OU_ANNEE = re.compile(r"(19|20)\d{2}|(19|20)\d{6}|\d{4}(19|20)\d{2}|\d{2}(19|20)\d{2}")


def reference(texte: str) -> str:
    """Forme comparable d'une référence de pièce, ou vide si elle ne distingue rien (« VIR », « 2025 », une date)."""
    ref = re.sub(r"[^A-Z0-9]", "", sans_accent(texte).upper())
    if len(ref) < 3 or not re.search(r"\d", ref) or _DATE_OU_ANNEE.fullmatch(ref):
        return ""
    return "" if ref.isdigit() and len(ref) < 4 else ref


def references(*textes: str) -> frozenset[str]:
    """Références citées dans des libellés : « VIR DUPONT FA-2025-12 » → {FA202512}."""
    mots = (m for t in textes for m in re.split(r"[^\w\-/.]+", t or ""))
    return frozenset(r for r in map(reference, mots) if r)


@dataclass
class Ligne:
    id: int
    entry_id: int
    compte: str
    tiers: str
    nom_tiers: str
    date: date
    piece: str
    libelle: str
    montant: int  # centimes, débit positif
    pointee: bool
    a_nouveau: bool
    lettree: bool = False
    ref: str = ""
    citees: frozenset = field(default_factory=frozenset)

    def resume(self) -> dict:
        return {
            "ligne_id": self.id,
            "date": self.date.isoformat(),
            "piece": self.piece,
            "libelle": self.libelle,
            "debit": max(self.montant, 0) / 100,
            "credit": max(-self.montant, 0) / 100,
        }


def lire_lignes(
    db: Session,
    company_id: int,
    comptes: Sequence[str],
    *,
    fiscal_year_id: Optional[int] = None,
    du: Optional[date] = None,
    au: Optional[date] = None,
    non_lettrees: bool = False,
) -> List[Ligne]:
    """Lignes non nulles des comptes commençant par ces racines, par date puis par numéro."""
    q = (
        db.query(EntryLine, JournalEntry.ecriture_date, JournalEntry.piece_ref, JournalEntry.label, JournalEntry.journal_code, JournalEntry.source)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id)
    )
    if fiscal_year_id is not None:
        q = q.filter(JournalEntry.fiscal_year_id == fiscal_year_id)
    if du is not None:
        q = q.filter(JournalEntry.ecriture_date >= du)
    if au is not None:
        q = q.filter(JournalEntry.ecriture_date <= au)
    if non_lettrees:
        q = q.filter((EntryLine.ecriture_let == "") | EntryLine.ecriture_let.is_(None))
    critere = EntryLine.account_num.startswith(comptes[0], autoescape=True)
    for racine in comptes[1:]:
        critere = critere | EntryLine.account_num.startswith(racine, autoescape=True)
    lignes = []
    for ln, quand, piece, titre, journal, source in q.filter(critere).order_by(JournalEntry.ecriture_date, EntryLine.id).all():
        montant = centimes(ln.debit) - centimes(ln.credit)
        if not montant:
            continue
        lignes.append(Ligne(
            id=ln.id, entry_id=ln.entry_id, compte=ln.account_num,
            tiers=(ln.comp_aux_num or "").strip(), nom_tiers=(ln.comp_aux_lib or ln.comp_aux_num or "").strip(),
            date=quand, piece=piece or "", libelle=ln.line_label or titre or "", montant=montant,
            pointee=bool(ln.is_pointed), a_nouveau=(journal or "").upper() in ("AN", "RAN", "ANO"),
            lettree=bool(ln.ecriture_let), ref=reference(piece), citees=references(ln.line_label, titre, piece),
        ))
    return lignes


class Budget:
    """Limite le nombre de combinaisons essayées : au-delà, l'analyse dit qu'elle est partielle."""

    def __init__(self, essais: int = 400_000):
        self.reste = essais

    @property
    def epuise(self) -> bool:
        return self.reste <= 0


def sommes_exactes(candidats: Sequence[Ligne], cible: int, taille_max: int, budget: Budget) -> List[tuple]:
    """Au plus deux façons d'atteindre la cible avec 2 lignes ou plus : deux suffisent pour savoir qu'il y a un doute."""
    trouvees: List[tuple] = []
    for taille in range(2, min(taille_max, len(candidats)) + 1):
        for groupe in combinations(candidats, taille):
            budget.reste -= 1
            if budget.epuise:
                return trouvees
            if sum(l.montant for l in groupe) == cible:
                trouvees.append(groupe)
                if len(trouvees) == 2:
                    return trouvees
    return trouvees


def total(lignes: Iterable[Ligne]) -> int:
    return sum(l.montant for l in lignes)
