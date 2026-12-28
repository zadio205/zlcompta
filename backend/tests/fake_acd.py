"""Faux serveur ACD : ce que l'API d'i-Suite Expert répond, en mémoire. Aucun essai ne contacte un vrai serveur."""
import base64
import io
import json
import zipfile
from datetime import date

import httpx

HEADERS = (
    "JournalCode JournalLib EcritureNum EcritureDate CompteNum CompteLib CompAuxNum CompAuxLib PieceRef PieceDate EcritureLib Debit Credit "
    "EcritureLet DateLet ValidDate Montantdevise Idevise"
).split()


class FakeAcd:
    def __init__(self, siren: str = "123456782"):
        self.password, self.api_key = "secret-acd", "cle-acd"
        self.dossiers = [{"Code": "DUPONT", "Nom": "DUPONT SARL", "SIRET": siren + "00012"}, {"Code": "AUTRE", "Nom": "AUTRE", "SIRET": ""}]
        self.journals = [
            {"Code": "AC", "Libelle": "Achats", "Nature": "Achat", "TypeDeSaisie": "P", "NumeroFacture": True},
            {"Code": "VE", "Libelle": "Ventes", "Nature": "Vente", "TypeDeSaisie": "P"},
            {"Code": "BQ", "Libelle": "Banque", "Nature": "Tresorerie", "TypeDeSaisie": "B"},
            {"Code": "OD", "Libelle": "Opérations diverses", "Nature": "OperationDiverse", "TypeDeSaisie": "P"},
            {"Code": "AN", "Libelle": "À-nouveaux", "Nature": "ANouveau", "TypeDeSaisie": "P"},
        ]
        self.general = [
            {"Code": "40100000", "Lib": "Fournisseurs", "Coll": True},
            {"Code": "41100000", "Lib": "Clients", "Coll": True},
            {"Code": "10100000", "Lib": "Capital"},
            {"Code": "44566000", "Lib": "TVA déductible"},
            {"Code": "60640000", "Lib": "Fournitures"},
            {"Code": "51200000", "Lib": "Banque"},
            {"Code": "65800000", "Lib": "Charges diverses", "CptInterdit": True},
        ]
        self.parties = {
            "fournisseurs": [{"Code": "FMARTIN0", "Lib": "MARTIN SAS", "CptCptCol": "40100000"}],
            "clients": [{"Code": "CDURAND0", "Lib": "DURAND", "CptCptCol": "41100000"}],
        }
        self.entries: list[dict] = []  # corps reçus par la création d'écriture, et écritures ajoutées par le test
        self.documents: list[bytes] = []
        self.calls: list[tuple[str, str]] = []
        self.sessions: set[str] = set()
        self.opened = ""
        self.fec_format = "texte"
        self.next_entry = None  # réponse imposée à la prochaine création : exception, réponse, ou fonction du corps
        self.transport = httpx.MockTransport(self.handle)

    # --- Ce que le test regarde ou ajoute ----------------------------------------------
    def count(self, path: str) -> int:
        return sum(1 for _method, called in self.calls if called == path)

    def add(self, journal: str, day: str, lines: list, piece: str = "", label: str = "Saisie dans ACD") -> dict:
        """Écriture saisie directement dans ACD. Chaque ligne : (compte, montant signé)."""
        y, m, d = (int(x) for x in day.split("-"))
        body = {
            "Journal": journal, "Annee": y, "Mois": m, "num": len(self.entries) + 1,
            "LignesEcriture": [
                {"Jour": d, "Compte": a, "Debit": max(v, 0), "Credit": max(-v, 0), "Libelle": label, "NumeroPiece": piece} for a, v in lines
            ],
        }
        self.entries.append(body)
        return body

    def fec(self, start: str, end: str) -> str:
        labels = {r["Code"]: r["Lib"] for rows in (self.general, *self.parties.values()) for r in rows}
        rows = ["\t".join(HEADERS)]
        for e in self.entries:
            for line in e["LignesEcriture"]:
                day = date(e["Annee"], e["Mois"], line["Jour"])
                if not start <= day.isoformat() <= end:
                    continue
                values = [
                    e["Journal"], e["Journal"], str(e["num"]), f"{day:%Y%m%d}", line["Compte"], labels.get(line["Compte"], ""), "", "",
                    line.get("NumeroPiece", ""), f"{day:%Y%m%d}", line["Libelle"], f"{line['Debit']:.2f}".replace(".", ","),
                    f"{line['Credit']:.2f}".replace(".", ","), "", "", "", "", "",
                ]
                rows.append("\t".join(values))
        return "\r\n".join(rows) + "\r\n"

    # --- Le serveur ----------------------------------------------------------------------
    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith("/cnx/api/v1/"), request.url
        path = request.url.path.removeprefix("/cnx/api/v1/")
        self.calls.append((request.method, path))
        if path == "authentification":
            if json.loads(request.content) != {"Identifiant": "API", "MotDePasse": self.password}:
                return httpx.Response(401, json="Identifiants incorrects")
            self.sessions.add(f"session-{len(self.calls)}")
            return httpx.Response(200, json={"UUID": f"session-{len(self.calls)}"})
        if path == "authentification/cle-api":
            return httpx.Response(200 if json.loads(request.content) == {"CleAPI": self.api_key} else 401, json={})
        if request.headers.get("UUID") not in self.sessions and request.headers.get("X-API-KEY") != self.api_key:
            return httpx.Response(401, json="Session expirée")
        if path == "dossiers":
            return httpx.Response(200, json=self.dossiers)
        if path == "sessions/dossier":
            self.opened = json.loads(request.content)
            found = next((d for d in self.dossiers if d["Code"] == self.opened), None)
            return httpx.Response(200, json=found) if found else httpx.Response(404, json="Dossier inconnu")
        if path == "compta/journal":
            return httpx.Response(200, json=self.journals)
        if path == "compta/comptes/generaux":
            return httpx.Response(200, json=self.general)
        if path.removeprefix("compta/comptes/") in self.parties:
            return httpx.Response(200, json=self.parties[path.removeprefix("compta/comptes/")])
        if path in ("compta/comptes/client", "compta/comptes/fournisseur"):
            self.parties[path.removeprefix("compta/comptes/") + "s"].append(json.loads(request.content))
            return httpx.Response(200, json={"codeRetour": 0, "listeErreurs": []})
        if path == "compta/fec":
            return self._fec_answer(json.loads(request.content))
        if path.startswith("compta/planClassementEcriture/"):
            return httpx.Response(200, json=0 if path.endswith("/OD") else 7)
        if path == "ged/documents":
            self.documents.append(request.read())
            return httpx.Response(200, json={"Id": 900 + len(self.documents)})
        if path == "compta/ecriture":
            return self._create(request)
        return httpx.Response(404)

    def _fec_answer(self, body: dict) -> httpx.Response:
        raw = self.fec(body["DateDebut"][:10], body["DateFin"][:10]).encode("cp1252")
        if self.fec_format.startswith("zip"):
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, "w") as archive:
                archive.writestr("123456782FEC20251231.txt", raw)
            raw = packed.getvalue()
        if self.fec_format.endswith("base64"):
            return httpx.Response(200, json=base64.b64encode(raw).decode())
        return httpx.Response(200, content=raw)

    def _create(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.params["codeDossier"] == self.opened
        planned, self.next_entry = self.next_entry, None
        if callable(planned):
            planned = planned(body)
        if isinstance(planned, Exception):
            raise planned
        if planned is not None:
            return planned
        self.record(body)
        return httpx.Response(200, json={"codeRetour": 0, "description": "", "listeErreurs": [], "codeEcriture": body["num"]})

    def record(self, body: dict) -> None:
        body["num"] = len(self.entries) + 1
        self.entries.append(body)
