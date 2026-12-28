"""
Correspondance entre les codes de ZLCompta et ceux d'ACD : journaux, comptes généraux, clients et fournisseurs.

Une évidence est appliquée sans rien demander : même code, même compte aux zéros de fin près, même nom. Dans le doute, rien n'est
choisi : le cabinet indique le code, et son choix est retenu pour le dossier.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session

from ...database import fold_text
from ...models import Account, AcdMapping, EntryLine, Journal, ThirdParty
from ..imports_mass import ALL_THIRD_PARTY_PCG_PREFIXES, COLLECTIVE_ROOT_MAP, DEFAULT_CLIENT_ROOTS, SUPPLIER_PCG_PREFIXES
from .client import AcdClient

KINDS = ("JOURNAL", "GENERAL", "FOURNISSEUR", "CLIENT")
_LEGAL_FORMS = {"sarl", "eurl", "sas", "sasu", "sa", "snc", "sci", "ei", "eirl", "ste", "societe"}
Need = Tuple[str, str, str]  # nature, code ZLCompta, libellé


def account_root(code: str) -> str:
    """606400 et 60640000 désignent le même compte."""
    code = (code or "").strip().upper()
    return code.rstrip("0") if code.isdigit() and code[:1] in "12345678" else code


def name_key(name: str) -> str:
    words = re.split(r"[^a-z0-9]+", fold_text(name))
    return "".join(w for w in words if w and w not in _LEGAL_FORMS)


def _nature(value: object) -> str:
    text = re.sub(r"[^a-z]", "", fold_text(value))
    for start, nature in (("ach", "ACHAT"), ("ven", "VENTE"), ("tres", "BANQUE"), ("ban", "BANQUE"), ("anou", "AN"), ("an", "AN"), ("od", "OD"), ("operationdiv", "OD")):
        if text.startswith(start):
            return nature
    return ""


def _unique(pairs: Iterable[Tuple[str, str]]) -> Dict[str, str]:
    """Clé vers code, sans les clés que plusieurs codes se partagent."""
    found = defaultdict(set)
    for key, code in pairs:
        if key:
            found[key].add(code)
    return {key: codes.pop() for key, codes in found.items() if len(codes) == 1}


def _code(row: dict) -> str:
    return str(row.get("Code") or "").strip()


class Matcher:
    def __init__(self, db: Session, company_id: int, acd: AcdClient):
        self.journals = {_code(j): j for j in acd.journals() if _code(j)}
        self.general = {_code(a): a for a in acd.general_accounts() if _code(a)}
        self.parties = {
            "FOURNISSEUR": {_code(a): a for a in acd.suppliers() if _code(a)},
            "CLIENT": {_code(a): a for a in acd.customers() if _code(a)},
        }
        self.saved = {(m.kind, m.zl_code): m.acd_code for m in db.query(AcdMapping).filter(AcdMapping.company_id == company_id)}
        self._reverse = _unique(((kind, code), zl) for (kind, zl), code in self.saved.items())

        self.zl_journals = {j.code: j for j in db.query(Journal).filter(Journal.company_id == company_id)}
        self.zl_accounts = {a.number: a.label for a in db.query(Account).filter(Account.company_id == company_id)}
        self.zl_parties: Dict[str, Dict[str, str]] = {"FOURNISSEUR": {}, "CLIENT": {}}
        for p in db.query(ThirdParty).filter(ThirdParty.company_id == company_id):
            self.zl_parties.setdefault(p.party_type, {})[p.code_aux] = p.name

        # Un journal n'est rapproché par sa nature que s'il est le seul de cette nature des deux côtés
        acd_natures = _unique((_nature(j.get("Nature")), c) for c, j in self.journals.items())
        zl_natures = _unique((_nature(j.journal_type), c) for c, j in self.zl_journals.items())
        self._journal_pairs = {zl_natures[n]: acd_natures[n] for n in zl_natures if n in acd_natures and n != "OD"}
        self._general_roots = _unique((account_root(c), c) for c in self.general)
        self._zl_roots = _unique((account_root(c), c) for c in self.zl_accounts)
        self._party_names = {k: _unique((name_key(str(a.get("Lib") or "")), c) for c, a in rows.items()) for k, rows in self.parties.items()}
        self._zl_party_names = {k: _unique((name_key(n), c) for c, n in rows.items()) for k, rows in self.zl_parties.items()}

    # --- De ZLCompta vers ACD --------------------------------------------------------
    def known_codes(self, kind: str) -> Dict[str, dict]:
        return self.journals if kind == "JOURNAL" else self.general if kind == "GENERAL" else self.parties[kind]

    def _chosen(self, kind: str, zl_code: str) -> Optional[str]:
        code = self.saved.get((kind, zl_code))
        return code if code in self.known_codes(kind) else None

    def journal(self, code: str) -> Optional[str]:
        chosen = self._chosen("JOURNAL", code)
        if chosen:
            return chosen
        if code.upper() in self.journals:
            return code.upper()
        return self._journal_pairs.get(code)

    def need_of(self, line: EntryLine) -> Need:
        """Ce qu'il faut trouver dans ACD pour cette ligne : un tiers dès qu'elle porte sur un client ou un fournisseur."""
        account, aux = line.account_num.strip(), (line.comp_aux_num or "").strip()
        if not account.startswith(ALL_THIRD_PARTY_PCG_PREFIXES):
            return "GENERAL", account, line.account_label
        kind = "FOURNISSEUR" if account.startswith(SUPPLIER_PCG_PREFIXES) else "CLIENT"
        return (kind, aux, line.comp_aux_lib or self.zl_parties[kind].get(aux, aux)) if aux else (kind, account, line.account_label)

    def find(self, need: Need) -> Optional[str]:
        kind, code, label = need
        chosen = self._chosen(kind, code)
        if chosen:
            return chosen
        if kind == "GENERAL":
            return code if code in self.general else self._general_roots.get(account_root(code))
        rows = self.parties[kind]
        for candidate in (code, ("F" if kind == "FOURNISSEUR" else "C") + code):
            if candidate in rows:
                return candidate
        return None if code in self.zl_accounts else self._party_names[kind].get(name_key(label))

    def forbidden(self, need: Need, code: str) -> str:
        """Raison pour laquelle ACD refusera ce compte, connue d'avance."""
        row = self.known_codes(need[0]).get(code) or {}
        if row.get("CptInterdit") is True:
            return f"Le compte {code} est interdit en saisie dans ACD."
        if need[0] == "GENERAL" and row.get("Coll") is True:
            return f"Le compte {code} est un compte collectif dans ACD : il faut un client ou un fournisseur."
        return ""

    # --- D'ACD vers ZLCompta ---------------------------------------------------------
    def party_token(self, account: str, aux: str) -> Optional[Tuple[str, str]]:
        """Client ou fournisseur d'une ligne du FEC : dans CompAuxNum, ou directement dans CompteNum selon les dossiers."""
        account, aux = account.strip(), aux.strip()
        root = account[:3]
        if root in ALL_THIRD_PARTY_PCG_PREFIXES or not aux:
            kinds = ("FOURNISSEUR",) if root in SUPPLIER_PCG_PREFIXES else ("CLIENT",) if root in ALL_THIRD_PARTY_PCG_PREFIXES else ("FOURNISSEUR", "CLIENT")
            token = aux or account
            for kind in kinds:
                for candidate in (token, ("F" if kind == "FOURNISSEUR" else "C") + token):
                    if candidate in self.parties[kind]:
                        return kind, candidate
            if aux:
                return kinds[0], aux
            if token[:1] not in "12345678":  # tiers absent des listes d'ACD : sa racine dit son genre
                return ("CLIENT" if token.upper().startswith(DEFAULT_CLIENT_ROOTS) else "FOURNISSEUR"), token
        return None

    def acd_account(self, account: str, aux: str) -> str:
        """Code comparable d'une ligne, le même pour une ligne envoyée et pour sa relecture dans le FEC."""
        party = self.party_token(account, aux)
        return party[1].upper() if party else account_root(account)

    def zl_journal(self, code: str) -> str:
        known = self._reverse.get(("JOURNAL", code))
        if known in self.zl_journals:
            return known
        if code in self.zl_journals:
            return code
        return next((zl for zl, acd in self._journal_pairs.items() if acd == code), code)

    def is_opening(self, code: str) -> bool:
        return code.upper() in ("AN", "RAN", "ANO") or _nature((self.journals.get(code) or {}).get("Nature")) == "AN"

    def zl_line(self, account: str, account_label: str, aux: str, aux_label: str) -> Tuple[str, str, str, str]:
        """Compte, libellé, code et nom du tiers à utiliser dans ZLCompta."""
        party = self.party_token(account, aux)
        if party:
            kind, token = party
            name = str(self.parties[kind].get(token, {}).get("Lib") or aux_label or account_label or token).strip()
            root = account[:3] if account[:3] in ALL_THIRD_PARTY_PCG_PREFIXES else "401" if kind == "FOURNISSEUR" else "411"
            collective, label = COLLECTIVE_ROOT_MAP[root]
            zl = self._reverse.get((kind, token))
            if zl in self.zl_accounts:  # tiers « divers » : le compte ZLCompta n'a pas d'auxiliaire
                return zl, self.zl_accounts[zl], "", ""
            if zl is None:
                zl = token if token in self.zl_parties[kind] else self._zl_party_names[kind].get(name_key(name), token)
            return collective, self.zl_accounts.get(collective, label), zl[:30], self.zl_parties[kind].get(zl, name)
        known = self._reverse.get(("GENERAL", account))
        if known is None:
            known = account if account in self.zl_accounts else self._zl_roots.get(account_root(account))
        if known is None:  # compte à créer, à la longueur habituelle de ZLCompta
            known = account_root(account).ljust(6, "0") if account.isdigit() else account
        return known, self.zl_accounts.get(known, account_label or f"Compte {known}"), "", ""

    # --- Choix proposés à l'écran ------------------------------------------------------
    def choices(self) -> dict:
        def listed(rows: Dict[str, dict], label: str) -> List[dict]:
            return [
                {"code": c, "label": str(r.get(label) or "")}
                for c, r in sorted(rows.items())
                if r.get("CptInterdit") is not True and r.get("Coll") is not True
            ]

        return {
            "JOURNAL": [{"code": c, "label": str(j.get("Libelle") or "")} for c, j in sorted(self.journals.items())],
            "GENERAL": listed(self.general, "Lib"),
            "FOURNISSEUR": listed(self.parties["FOURNISSEUR"], "Lib"),
            "CLIENT": listed(self.parties["CLIENT"], "Lib"),
        }

    def suggested_party_code(self, kind: str, name: str) -> str:
        """Code d'un nouveau tiers, sur le modèle de ceux du dossier ACD : même longueur, même première lettre."""
        codes = [c.upper() for c in self.parties[kind]]
        lengths = defaultdict(int)
        for c in codes:
            lengths[len(c)] += 1
        length = max(lengths, key=lengths.get) if lengths else 8
        prefix = "F" if kind == "FOURNISSEUR" else "C"
        stem = prefix + (name_key(name).upper() or "DIVERS")
        code, n = stem[:length], 2
        while code in codes:
            code, n = stem[: length - len(str(n))] + str(n), n + 1
        return code
