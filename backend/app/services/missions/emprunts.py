"""
Mission « Emprunts » : un compte 164 égal au tableau d'amortissement, des intérêts justes, des intérêts courus passés une fois.

Le tableau de la banque fait foi. Recalculé par ZLCompta, il peut différer de quelques euros : tout est alors à confirmer.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List

from sqlalchemy.orm import Session

from ...models import BankTransaction, Company, FiscalYear, JournalEntry
from ..loans_analytics import get_loans_overview, loan_maturities
from .actions import exercice_suivant
from .commun import centimes, euros, jour, lire_lignes, total
from .etude import A_CONFIRMER, CERTAIN, Etude, apercu, ligne_ecran, ligne_ecriture

_ECART_JOURS = timedelta(days=12)


def _date(r: dict) -> date:
    return date.fromisoformat(str(r["due_date"])[:10]) if r.get("due_date") else date(int(r["month"][:4]), int(r["month"][5:7]), 1)


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Emprunts, exercice {fy.millesime}")
    vue = get_loans_overview(db, company.id, fy.id)
    comptes = {l["account_loan"] for l in vue["loans"]}
    for r in vue["reconciliation_164"]["accounts_164_detail"]:
        if r["account_num"] not in comptes and centimes(r["solde"]):
            e.signaler("Emprunt sans contrat", f"Le {r['account_num']} porte {euros(centimes(r['solde']))}, sans contrat enregistré.",
                       "Ajoutez le contrat et le tableau de la banque dans l'écran Emprunts.", centimes(r["solde"]))
    if not vue["loans"]:
        e.resume = "aucun contrat d'emprunt enregistré."
        return e

    jusqu_au = min(fy.end_date, date.today())
    termine, suivant = fy.end_date <= date.today(), exercice_suivant(db, fy)
    # Écritures de l'exercice qui sortent d'une banque ou d'un compte d'emprunt : chacune ne sert qu'une fois
    ecritures = db.query(JournalEntry).filter(JournalEntry.company_id == company.id, JournalEntry.fiscal_year_id == fy.id).order_by(JournalEntry.ecriture_date, JournalEntry.id).all()
    ventilations = {x.piece_ref for x in ecritures if (x.piece_ref or "").startswith("VENT-EMP-")}
    mouvements: List[JournalEntry] = [
        x for x in ecritures
        if x.piece_ref not in ventilations and x.journal_code.upper() not in ("AN", "RAN") and any(l.account_num.startswith("512") and l.credit or l.account_num.startswith("16") and l.debit for l in x.lines)
    ]
    releve: Dict[int, list] = defaultdict(list)
    for t in db.query(BankTransaction).filter(BankTransaction.company_id == company.id, BankTransaction.reconciled.is_(False), BankTransaction.amount_cents < 0):
        releve[-t.amount_cents].append(t.booking_date)
    utilisees: set = set()

    def sur(x: JournalEntry, compte: str) -> int:
        return sum(centimes(l.debit) - centimes(l.credit) for l in x.lines if l.account_num == compte)

    for pret in vue["loans"]:
        nom, cap, inter, assur = pret["name"], pret["account_loan"], pret["account_interest"], pret["account_insurance"]
        fiable = pret["schedule_source"] == "IMPORTED"
        reserve = "" if fiable else " Le tableau est recalculé par ZLCompta : concorde-t-il avec celui de la banque ?"
        ecart = centimes(pret["solde_comptable_compte"]) - centimes(pret["crd_total_sur_compte"])
        echeances = [r for r in pret["schedule"] if fy.start_date <= _date(r) <= jusqu_au]
        for r in echeances:
            quand, total_ech = _date(r), centimes(r["total_payment"])
            capital, interets, assurance = (centimes(r[k]) for k in ("principal_part", "interest_part", "insurance_part"))
            if r["booked"]:
                continue
            proches = [x for x in mouvements if x.id not in utilisees and abs(x.ecriture_date - quand) <= _ECART_JOURS]
            juste = next((x for x in proches if capital and sur(x, cap) == capital), None)
            if juste:
                utilisees.add(juste.id)
                continue
            # Prélèvement comptabilisé, mais mal partagé entre capital, intérêts et assurance
            paye = next((x for x in proches if any(l.account_num.startswith("512") and centimes(l.credit) == total_ech for l in x.lines)
                         and any(l.account_num in (cap, inter, assur) or l.account_num.startswith("471") for l in x.lines)), None)
            corrigee = f"VENT-EMP-{pret['id']}-E{int(r['installment']):02d}" in ventilations
            if paye:
                utilisees.add(paye.id)
                if corrigee:
                    continue
                if any(l.account_num.startswith("471") for l in paye.lines):
                    e.signaler("Échéance en compte d'attente", f"{nom} : prélèvement de {euros(total_ech)} du {jour(paye.ecriture_date)} passé au 471.",
                               "Imputez-le entre capital, intérêts et assurance.", total_ech, lignes=[ligne_ecran(paye.id, paye.ecriture_date, paye.piece_ref, paye.label, total_ech)])
                    continue
                corrections: Dict[str, int] = defaultdict(int)
                for compte, montant in ((cap, capital), (inter, interets), (assur, assurance)):
                    corrections[compte] += montant
                for compte in list(corrections):
                    corrections[compte] -= sur(paye, compte)
                if sum(corrections.values()):
                    e.signaler("Échéance mal ventilée", f"{nom} : le prélèvement du {jour(paye.ecriture_date)} contient d'autres sommes.", "À corriger à la main.", total_ech)
                    continue
                detail = f"capital {euros(capital)}, intérêts {euros(interets)}, assurance {euros(assurance)}"
                lignes = [ligne_ecriture(c, f"Ventilation échéance {r['installment']}, {nom} : {detail}", m) for c, m in corrections.items() if m]
                e.groupe(f"v{pret['id']}-{r['installment']}", CERTAIN if fiable else A_CONFIRMER, nom,
                         f"Échéance {r['installment']} du {jour(quand)} mal ventilée. Tableau : {detail}.{reserve}", sum(m for m in corrections.values() if m > 0),
                         {"type": "ECRITURE", "journal": "OD", "date": paye.ecriture_date.isoformat(), "piece_ref": f"VENT-EMP-{pret['id']}-E{int(r['installment']):02d}",
                          "libelle": f"Ventilation de l'échéance {r['installment']}, {nom}", "lignes": lignes},
                         lignes=[ligne_ecran(paye.id, paye.ecriture_date, paye.piece_ref, paye.label, total_ech)], ecriture=apercu(lignes), compte=cap)
                continue
            if corrigee or abs(ecart) < 1:
                continue  # le 164 est juste : l'exercice a été passé en une ou quelques écritures globales
            banque = any(abs(d - quand) <= _ECART_JOURS for d in releve[total_ech])
            lignes = [ligne_ecriture(cap, "Capital", capital)] + [ligne_ecriture(c, n, m) for c, n, m in ((inter, "Intérêts", interets), (assur, "Assurance", assurance)) if m]
            lignes.append(ligne_ecriture(pret["account_bank"], "Prélèvement", -total_ech))
            preuve = "Le prélèvement figure sur le relevé importé." if banque else "Le prélèvement n'est pas sur un relevé importé : a-t-il bien eu lieu ?"
            e.groupe(f"e{pret['id']}-{r['installment']}", CERTAIN if banque and fiable else A_CONFIRMER, nom,
                     f"Échéance {r['installment']} du {jour(quand)} absente de la comptabilité. {preuve}{reserve}", total_ech,
                     {"type": "ECHEANCE", "emprunt_id": pret["id"], "numero": r["installment"], "montants": [capital, interets, assurance]}, ecriture=apercu(lignes), compte=cap)

        icne = centimes(pret["icne_estimated"])
        compte_icne = pret["account_icne"]
        deja = -sum(l.montant for l in lire_lignes(db, company.id, [compte_icne], fiscal_year_id=fy.id, du=fy.end_date, au=fy.end_date) if not l.a_nouveau)
        if icne and termine and deja < 1:
            lignes = [ligne_ecriture(inter, f"Intérêts courus, {nom}", icne), ligne_ecriture(compte_icne, f"Intérêts courus, {nom}", -icne)]
            suite = "L'extourne est passée au premier jour de l'exercice suivant." if suivant and not suivant.is_closed else "L'extourne sera à passer à l'ouverture de l'exercice suivant."
            e.groupe(f"icne{pret['id']}", CERTAIN if fiable else A_CONFIRMER, nom,
                     f"Intérêts courus au {jour(fy.end_date)} : part, au jour près, des intérêts de la prochaine échéance. {suite}{reserve}", icne,
                     {"type": "ICNE", "emprunt_id": pret["id"], "montant": icne, "extourne": bool(suivant and not suivant.is_closed)}, ecriture=apercu(lignes), compte=compte_icne)

        dus = loan_maturities(pret["schedule"], fy.end_date)
        e.montant(f"{nom} : capital restant dû", centimes(pret["crd_fin_exercice"]))
        e.montant(f"{nom} : dont à moins d'un an", centimes(dus["moins_1_an"]))
        e.montant(f"{nom} : dont à plus de cinq ans", centimes(dus["plus_5_ans"]))
        if not fiable:
            e.signaler("Tableau de la banque absent", f"{nom} : le tableau est calculé d'après le taux et la durée.", "Importez celui de la banque dans l'écran Emprunts.")

    for compte in sorted(comptes):
        solde = -total(lire_lignes(db, company.id, [compte], fiscal_year_id=fy.id))
        du = sum(centimes(p["crd_fin_exercice"]) for p in vue["loans"] if p["account_loan"] == compte)
        prevu = sum(g["action"]["montants"][0] for g in e.groupes if g["action"]["type"] == "ECHEANCE" and g["compte"] == compte)
        prevu += sum(centimes(l["debit"]) - centimes(l["credit"]) for g in e.groupes if g["action"]["type"] == "ECRITURE" for l in g["action"]["lignes"] if l["account_num"] == compte)
        e.montant(f"Solde du {compte}", solde)
        if termine and solde - prevu != du:
            e.signaler("Écart sur le capital", f"{compte} : {euros(solde)} en comptabilité, {euros(du)} au tableau. Les propositions ci-dessus en expliquent {euros(prevu)}.",
                       "Demandez le tableau d'amortissement de la banque. N'ajustez pas le compte pour qu'il tombe juste.", solde - prevu - du)
    e.resume = f"{len(vue['loans'])} emprunt(s), {len(e.groupes)} écriture(s) proposée(s)."
    return e
