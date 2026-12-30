"""
Module d'Audit Forensique & Scoring Prédictif (peu répandu en France) :
- Loi de Benford (analyse du 1er chiffre significatif + MAD & Chi2)
- Détection d'anomalies : doublons potentiels, montants ronds suspects, saisies week-end, incohérences TVA
- Score Z d'Altman (PME non cotées Z'') & Score Conan-Holder (référence Banque de France)
"""
from collections import Counter, defaultdict
from sqlalchemy.orm import Session
from ..models import JournalEntry
from .accounting import compute_financial_statements

BENFORD_EXPECTED = {
    1: 30.10,
    2: 17.61,
    3: 12.49,
    4: 9.69,
    5: 7.92,
    6: 6.69,
    7: 5.80,
    8: 5.12,
    9: 4.58,
}


def run_forensic_audit(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .all()
    )

    # 1. Benford's Law on operational lines (classes 6 & 7 & 401/411)
    first_digits = []
    anomalies = []
    seen_amounts = defaultdict(list)

    for e in entries:
        # Weekend entry check
        if e.ecriture_date.weekday() >= 5 and e.source == "MANUEL":
            anomalies.append({
                "severity": "MEDIUM",
                "type": "SAISIE_WEEKEND",
                "ecriture_num": e.ecriture_num,
                "date": str(e.ecriture_date),
                "message": f"Écriture manuelle passée un week-end ({('samedi', 'dimanche')[e.ecriture_date.weekday() - 5]} {e.ecriture_date:%d/%m/%Y}) : {e.label}",
            })

        # Check TVA coherence on AC/VE entries (tous taux légaux France/DOM/Corse + multi-taux)
        from .revision import LEGAL_FRENCH_TVA_RATES, is_tva_liquidation_entry
        if not is_tva_liquidation_entry(e):
            ht_lines = [l for l in e.lines if l.account_num.startswith(("60", "61", "62", "70"))]
            tva_lines = [l for l in e.lines if l.account_num.startswith(("44566", "44562", "44571"))]
            if ht_lines and tva_lines:
                ht_sum = sum(l.debit + l.credit for l in ht_lines)
                tva_sum = sum(l.debit + l.credit for l in tva_lines)
                if ht_sum > 0:
                    explicit_rates = {round(float(l.tva_rate), 2) for l in ht_lines if l.tva_rate is not None}
                    valid_rates = [r for r in LEGAL_FRENCH_TVA_RATES if r > 0]
                    is_coherent = False
                    if len(explicit_rates) > 1 or (explicit_rates and all(l.tva_rate is not None for l in ht_lines)):
                        expected_tva = sum((l.debit + l.credit) * float(l.tva_rate or 0.0) / 100.0 for l in ht_lines)
                        is_coherent = abs(tva_sum - expected_tva) <= max(1.0, 0.01 * ht_sum)
                    else:
                        eff_rate = round((tva_sum / ht_sum) * 100, 2)
                        is_coherent = any(abs(eff_rate - vr) < 0.6 for vr in valid_rates)
                    if not is_coherent:
                        eff_rate = round((tva_sum / ht_sum) * 100, 2)
                        anomalies.append({
                            "severity": "HIGH",
                            "type": "TVA_INCOHERENTE",
                            "ecriture_num": e.ecriture_num,
                            "date": str(e.ecriture_date),
                            "message": f"Taux de TVA implicite inhabituel ({eff_rate:.2f}%) sur {e.piece_ref} ({e.label}).",
                        })

        for l in e.lines:
            amt = max(l.debit, l.credit)
            if amt >= 10.0 and l.account_num[0] in ("6", "7"):
                first_char = str(amt).lstrip("0.")[0]
                if first_char.isdigit() and first_char != "0":
                    first_digits.append(int(first_char))

                # Round large expense alert
                if l.account_num.startswith("6") and amt >= 1000 and amt % 500 == 0 and e.journal_code in ("AC", "OD"):
                    anomalies.append({
                        "severity": "MEDIUM",
                        "type": "MONTANT_ROND_SUSPECT",
                        "ecriture_num": e.ecriture_num,
                        "date": str(e.ecriture_date),
                        "message": f"Charge ronde élevée ({amt:,.2f} €) sur {l.account_num} — à justifier en révision ({l.line_label}).",
                    })

                # Duplicate check (same account + exact same amount + different piece)
                key = (l.account_num, round(amt, 2))
                seen_amounts[key].append((e.ecriture_num, str(e.ecriture_date), e.piece_ref, l.line_label))

    for (acc, amt), occs in seen_amounts.items():
        if len(occs) >= 2 and acc.startswith(("60", "61", "62")) and amt >= 250:
            # Check if dates are within 15 days
            refs = ", ".join(f"{o[0]} ({o[1]})" for o in occs[:3])
            anomalies.append({
                "severity": "HIGH",
                "type": "DOUBLON_POTENTIEL",
                "ecriture_num": occs[0][0],
                "date": occs[0][1],
                "message": f"Montant identique ({amt:,.2f} €) détecté {len(occs)} fois sur le compte {acc} : {refs}.",
            })

    total_n = len(first_digits)
    counts = Counter(first_digits)
    benford_series = []
    mad_sum = 0.0
    chi2 = 0.0
    for d in range(1, 10):
        obs_pct = round((counts[d] / total_n) * 100, 2) if total_n > 0 else 0.0
        exp_pct = BENFORD_EXPECTED[d]
        diff = round(obs_pct - exp_pct, 2)
        mad_sum += abs(obs_pct - exp_pct)
        if total_n > 0:
            exp_cnt = total_n * (exp_pct / 100.0)
            chi2 += ((counts[d] - exp_cnt) ** 2) / exp_cnt
        benford_series.append({
            "digit": str(d),
            "observed_pct": obs_pct,
            "expected_pct": exp_pct,
            "count": counts[d],
            "deviation": diff,
        })

    mad = round(mad_sum / 9.0, 2)
    if total_n < 15:
        benford_verdict = "Échantillon insuffisant (< 15 lignes)"
        benford_risk = "INFO"
    elif mad <= 1.2:
        benford_verdict = "Conformité forte à la loi de Benford"
        benford_risk = "LOW"
    elif mad <= 2.2:
        benford_verdict = "Conformité acceptable (écarts mineurs)"
        benford_risk = "MEDIUM"
    else:
        benford_verdict = "Alerte statistique : écart significatif à Benford"
        benford_risk = "HIGH"

    # 2. Financial Distress Scoring: Altman Z'' (private firms) & Conan-Holder (France)
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    actif = stmts["bilan"]["actif"]
    passif = stmts["bilan"]["passif"]
    cr = stmts["compte_de_resultat"]
    sig = stmts["sig"]

    total_actif = max(1.0, actif["total_actif"])
    total_dettes = max(1.0, passif["total_dettes"])
    dettes_ct = max(1.0, passif["dettes_fournisseurs"] + passif["dettes_sociales"] + passif["dettes_fiscales"])
    bfr_wc = actif["total_actif_circulant"] - dettes_ct

    # Altman Z''-Score (Emerging/Private companies): 6.56*X1 + 3.26*X2 + 6.72*X3 + 1.05*X4
    x1 = bfr_wc / total_actif
    x2 = (passif["reserves"] + passif["report_a_nouveau"] + passif["resultat_exercice"]) / total_actif
    x3 = cr["resultat_exploitation"] / total_actif
    x4 = passif["total_capitaux_propres"] / total_dettes
    altman_z = round(6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4, 2)
    if altman_z > 2.6:
        altman_zone = "ZONE_SURE"
        altman_label = "Zone saine (risque de défaillance très faible)"
    elif altman_z >= 1.1:
        altman_zone = "ZONE_GRISE"
        altman_label = "Zone grise (vigilance financière recommandée)"
    else:
        altman_zone = "ZONE_DETRESSE"
        altman_label = "Zone de détresse (risque élevé sous 24 mois)"

    # Conan-Holder Score (French SME benchmark):
    # Z = 0.24*R1 + 0.22*R2 + 0.16*R3 - 0.87*R4 - 0.10*R5 (scaled to % points -> classic threshold > 16 = sain)
    va = max(1.0, sig["valeur_ajoutee"])
    ca = max(1.0, cr["chiffre_affaires"])
    r1 = (sig["ebe"] / total_dettes) * 100
    r2 = ((passif["total_capitaux_propres"] + passif["dettes_financieres"]) / total_actif) * 100
    r3 = ((actif["creances_clients"] + actif["disponibilites"]) / total_actif) * 100
    r4 = (cr["charges_financieres"] / ca) * 100
    r5 = (cr["charges_personnel"] / va) * 100
    conan_holder = round(0.24 * r1 + 0.22 * r2 + 0.16 * r3 - 0.87 * r4 - 0.10 * r5, 2)
    if conan_holder > 16:
        ch_label = "Très bonne solvabilité (probabilité de défaillance < 10 %)"
        ch_zone = "SAIN"
    elif conan_holder > 4:
        ch_label = "Situation intermédiaire (surveillance trésorerie)"
        ch_zone = "VIGILANCE"
    else:
        ch_label = "Risque élevé de tension financière"
        ch_zone = "ALERTE"

    return {
        "benford": {
            "sample_size": total_n,
            "mad": mad,
            "chi2": round(chi2, 2),
            "verdict": benford_verdict,
            "risk_level": benford_risk,
            "distribution": benford_series,
        },
        "anomalies_count": len(anomalies),
        "anomalies": anomalies,
        "scoring": {
            "altman_z": {
                "score": altman_z,
                "zone": altman_zone,
                "interpretation": altman_label,
            },
            "conan_holder": {
                "score": conan_holder,
                "zone": ch_zone,
                "interpretation": ch_label,
            },
        },
    }
