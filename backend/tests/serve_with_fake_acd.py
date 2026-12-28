"""Application complète reliée au faux serveur ACD, pour l'essai de l'interface (frontend/tests/liaison-acd.mjs)."""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]

DEMO_SIREN = "892451203"


def main() -> None:
    import server_entry
    from app.services.acd import client
    from fake_acd import FakeAcd

    acd = FakeAcd(DEMO_SIREN)
    acd.dossiers[0].update(Code="DEMO", Nom="DOSSIER DE DÉMONSTRATION")
    for code, name in (
        ("61320000", "Locations immobilières"), ("60610000", "Énergie"), ("62600000", "Télécommunications"), ("62260000", "Honoraires"),
        ("62510000", "Déplacements"), ("62410000", "Transports"), ("70600000", "Prestations de services"), ("44571000", "TVA collectée"),
        ("64100000", "Salaires"), ("64500000", "Charges sociales"), ("16400000", "Emprunts"), ("66100000", "Intérêts"),
    ):
        acd.general.append({"Code": code, "Lib": name})
    acd.parties["fournisseurs"] += [
        {"Code": "FBELLECO", "Lib": "SCI BELLECOUR", "CptCptCol": "40100000"},
        {"Code": "FEDF0000", "Lib": "EDF ENTREPRISES", "CptCptCol": "40100000"},
        {"Code": "FOVH0000", "Lib": "OVHCLOUD", "CptCptCol": "40100000"},
    ]
    acd.add("OD", "2025-12-31", [("62260000", 850), ("FBELLECO", -850)], piece="OD-CLOTURE", label="Honoraires à recevoir")
    acd.add("AC", "2025-12-15", [("62600000", 90), ("44566000", 18), ("FOVH0000", -108)], piece="OVH-1215", label="OVHcloud décembre")
    client.transport_for_tests = acd.transport
    server_entry.main()


if __name__ == "__main__":
    main()
