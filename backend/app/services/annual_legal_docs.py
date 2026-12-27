"""
Documents du juridique annuel : convocation, feuille de présence, rapport de gestion, procès-verbal, extrait et déclaration
de confidentialité. Un même contenu est rendu en PDF ou en Word, pour que le cabinet puisse l'adapter aux statuts.
"""
import io
import zipfile
from datetime import date
from typing import Callable, Dict, List, Optional

from fastapi import HTTPException
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from .annual_legal import (
    ABSENT,
    BLOCKING,
    CIVIL_FORMS,
    FORM_NAMES,
    REPRESENTED,
    SA_FORMS,
    SARL_FORMS,
    SAS_FORMS,
    LegalCase,
    filing_checks,
    resolution_titles,
)
from .pdf_engine import _embed_fonts

BLANK = "[à compléter]"
MAX_FILING_PDF = 10 * 1024 * 1024  # limite du guichet unique, par pièce

# Blocs : (type, contenu). « title », « head », « text », « item », « note », « table » (en-têtes, lignes), « sign » (libellés), « break »
Blocks = List[tuple]


def _day(value: Optional[date]) -> str:
    if value is None:
        return BLANK
    months = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
    return f"{'1er' if value.day == 1 else value.day} {months[value.month - 1]} {value.year}"


def _eur(value: Optional[float]) -> str:
    if value is None:
        return BLANK
    return f"{value:,.2f}".replace(",", "\u00a0").replace(".", ",") + "\u00a0€"


def _count(value: int) -> str:
    return f"{value:,}".replace(",", "\u00a0")


def _shares_word(case: LegalCase) -> str:
    return "parts" if case.form in SARL_FORMS | CIVIL_FORMS | {"SNC"} else "actions"


def _management(case: LegalCase) -> str:
    """Organe de direction, sans supposer le genre de la personne."""
    if case.form in SAS_FORMS:
        return "la présidence"
    if case.form == "SA":
        return "le conseil d'administration"
    return "la gérance"


def _header(case: LegalCase) -> Blocks:
    c = case.company
    seat = " ".join(p for p in (c.address, c.postal_code, c.city) if p) or BLANK
    capital = f" au capital de {_eur(c.capital_social)}" if c.capital_social else f" au capital de {BLANK}"
    out = [
        ("company", c.name),
        ("center", f"{FORM_NAMES[case.form].capitalize()}{capital}"),
        ("center", f"Siège social : {seat}"),
        ("center", f"{c.siren} RCS {c.rcs_city or BLANK}"),
    ]
    if not case.approved:
        out.insert(0, ("draft", "PROJET : la décision n'est pas encore enregistrée"))
    return out


def _decision_name(case: LegalCase) -> str:
    return "décisions de l'associé unique" if case.sole else "assemblée générale ordinaire annuelle"


def _result_words(case: LegalCase) -> str:
    result = case.figures["resultat_net"]
    if abs(result) < 0.01:
        return "un résultat nul"
    return f"{'un bénéfice' if result > 0 else 'une perte'} de {_eur(abs(result))}"


# --- Résolutions ---
def resolutions(case: LegalCase) -> List[dict]:
    """Texte de chaque résolution : le même dans la convocation, le procès-verbal et l'extrait déposé au greffe."""
    who = "L'associé unique" if case.sole else "L'assemblée générale"
    end = _day(case.fy.end_date)
    file = case.file
    texts: Dict[str, Blocks] = {}

    reports = []
    if _has_report(case):
        reports.append("du rapport de gestion")
    if file.auditor_name.strip():
        reports.append("du rapport du commissaire aux comptes")
    known = f", après avoir pris connaissance {' et '.join(reports)}," if reports else ""
    accounts = [("text", (
        f"{who}{known} approuve les comptes annuels de l'exercice clos le {end}, tels qu'ils ont été présentés, faisant ressortir "
        f"{_result_words(case)}, ainsi que les opérations traduites dans ces comptes{'' if not reports else ' ou résumées dans ce rapport' if len(reports) == 1 else ' ou résumées dans ces rapports'}."
    ))]
    if case.is_tax:
        if file.non_deductible_expenses:
            accounts.append(("text", (
                f"En application de l'article 223 quater du code général des impôts, {who[0].lower()}{who[1:]} approuve les dépenses et charges "
                f"visées au 4 de l'article 39 de ce code, d'un montant de {_eur(file.non_deductible_expenses)}, et l'impôt correspondant, "
                f"soit {_eur(file.non_deductible_tax)}."
            )))
        else:
            none = "constate que l'exercice ne comporte aucune dépense ni charge visée au 4 de l'article 39 de ce code"
            accounts.append(("text", (
                f"En application de l'article 223 quater du code général des impôts, {who[0].lower()}{who[1:]} "
                f"{none if file.non_deductible_expenses == 0 else 'constate, pour les dépenses visées au 4 de l’article 39 de ce code : ' + BLANK}."
            )))
    texts["COMPTES"] = accounts
    texts["QUITUS"] = [("text", f"{who} donne quitus {_to_management(case)} de l'exécution de son mandat pour l'exercice clos le {end}.")]
    texts["AFFECTATION"] = _allocation_text(case, who, end)
    if file.agreements_status == "EXISTE":
        article = "L. 223-19" if case.form in SARL_FORMS else "L. 227-10" if case.form in SAS_FORMS else "L. 225-38"
        register = "prend acte des conventions suivantes, mentionnées au registre des décisions" if case.sole else (
            f"statuant sur les conventions visées à l'article {article} du code de commerce, approuve les conventions suivantes"
            + (", l'associé intéressé ne prenant pas part au vote" if case.form in SARL_FORMS | SA_FORMS else "")
        )
        texts["CONVENTIONS"] = [("text", f"{who}{' ' if case.sole else ', '}{register} :"), *(("item", l.strip()) for l in (file.agreements_text or BLANK).splitlines() if l.strip())]
    else:
        known = "" if file.agreements_status == "NEANT" else f" {BLANK}"
        texts["CONVENTIONS"] = [("text", f"{who} prend acte qu'aucune convention entre la société et ses dirigeants ou associés, autre que courante et conclue à des conditions normales, n'est intervenue au cours de l'exercice.{known}")]
    texts["POUVOIRS"] = [("text", f"{who} donne tous pouvoirs au porteur d'un original, d'une copie ou d'un extrait du présent procès-verbal pour accomplir les formalités de dépôt et de publicité.")]
    return [{"code": code, "title": title, "blocks": texts[code]} for code, title in resolution_titles(case)]


def _to_management(case: LegalCase) -> str:
    text = _management(case)
    return f"au {text[3:]}" if text.startswith("le ") else f"à {text}"


def _allocation_text(case: LegalCase, who: str, end: str) -> Blocks:
    result, plan = case.figures["resultat_net"], case.plan
    if abs(result) < 0.01:
        out: Blocks = [("text", f"{who} constate que le résultat de l'exercice clos le {end} est nul et qu'il n'y a pas lieu à affectation.")]
    elif plan is None:
        out = [("text", f"{who} décide d'affecter le résultat de l'exercice clos le {end}, soit {_result_words(case)}, comme suit : {BLANK}")]
    elif result < 0:
        out = [("text", f"{who} décide d'affecter la perte de l'exercice clos le {end}, soit {_eur(-result)}, en totalité au compte « Report à nouveau » débiteur.")]
    else:
        carried = plan["amounts"].get("110000", 0.0)
        rows = [["Bénéfice de l'exercice", _eur(result)]]
        for label, amount in (
            ("Imputation sur les pertes antérieures", plan["pertes_imputees"]),
            ("Dotation à la réserve légale", plan["reserve_legale"]),
            ("Dotation aux autres réserves", plan["autres_reserves"]),
            ("Distribution de dividendes", plan["dividendes"]),
            ("Report à nouveau", max(0.0, carried)),
        ):
            if amount >= 0.01:
                rows.append([label, _eur(amount)])
        if carried <= -0.01:
            rows.insert(1, ["Prélèvement sur le report à nouveau antérieur", _eur(-carried)])
        out = [("text", f"{who} décide d'affecter le bénéfice de l'exercice clos le {end} comme suit :"), ("table", ["Affectation", "Montant"], rows)]
        if plan["dividendes"] >= 0.01:
            total = sum(case.shares)
            unit = f", soit {_eur(plan['dividendes'] / total)} par {_shares_word(case)[:-1]}" if total and abs(round(plan["dividendes"] / total, 2) * total - plan["dividendes"]) < 0.005 else ""
            out.append(("text", f"Le dividende global s'élève à {_eur(plan['dividendes'])}{unit}. Il sera mis en paiement au plus tard neuf mois après la clôture de l'exercice."))
            if case.is_tax:
                out.append(("text", "Pour les associés personnes physiques domiciliés en France, il est éligible à l'abattement de 40 % prévu au 2° du 3 de l'article 158 du code général des impôts, en cas d'option pour le barème progressif."))
    if case.dividend_years:
        known = {y: case.prior_dividends.get(y) for y in case.dividend_years}
        if all(v == 0 for v in known.values()):
            out.append(("text", "Conformément à l'article 243 bis du code général des impôts, il est rappelé qu'aucun dividende n'a été distribué au titre des trois exercices précédents." if len(known) == 3 else "Conformément à l'article 243 bis du code général des impôts, il est rappelé qu'aucun dividende n'a été distribué depuis la création de la société."))
        else:
            out.append(("text", "Conformément à l'article 243 bis du code général des impôts, il est rappelé que les dividendes suivants ont été distribués au titre des exercices précédents, éligibles à l'abattement de 40 % pour les associés personnes physiques :"))
            out.append(("table", ["Exercice", "Dividendes"], [[y, _eur(v)] for y, v in known.items()]))
    return out


def _has_report(case: LegalCase) -> bool:
    """Le rapport est cité s'il est obligatoire, ou si le cabinet l'a rédigé."""
    file = case.file
    return bool(case.report_required) or any(t.strip() for t in (file.report_activity, file.report_events, file.report_outlook, file.report_research))


# --- Documents ---
def _convocation(case: LegalCase) -> Blocks:
    file, c = case.file, case.company
    joined = ["le texte des résolutions proposées", f"les comptes annuels de l'exercice clos le {_day(case.fy.end_date)}"]
    if _has_report(case):
        joined.append("le rapport de gestion")
    if file.auditor_name.strip():
        joined.append("le rapport du commissaire aux comptes")
    out: Blocks = []
    for i, associate in enumerate(case.associates or [{"name": BLANK}]):
        if i:
            out.append(("break", ""))
        out += _header(case)
        out += [
            ("right", str(associate["name"])),
            ("right", f"Le {_day(file.convocation_date)}"),
            ("text", "Lettre recommandée avec demande d'avis de réception" if case.form not in SAS_FORMS | SA_FORMS else "Envoi selon les formes prévues par les statuts"),
            ("head", "Convocation à l'assemblée générale ordinaire annuelle"),
            ("text", f"Vous êtes prié(e) d'assister à l'assemblée générale ordinaire annuelle de la société {c.name}, qui se tiendra le {_day(file.meeting_date)}{f' à {file.meeting_time}' if file.meeting_time else ''}, à l'adresse suivante : {case.place or BLANK}."),
            ("text", "Elle délibérera sur l'ordre du jour suivant :"),
            *(("item", title) for _code, title in resolution_titles(case)),
            ("text", "Sont joints à cette lettre :"),
            *(("item", j) for j in joined),
            ("text", "L'inventaire est tenu à votre disposition au siège social. Si vous ne pouvez pas être présent(e), vous pouvez vous faire représenter dans les conditions prévues par la loi et les statuts, à l'aide du pouvoir ci-dessous."),
            ("sign", [f"Pour {_management(case)}\n{case.director or BLANK}"]),
            ("head", "Pouvoir"),
            ("text", f"Je soussigné(e) {associate['name']}, propriétaire de {_count(case.shares[i]) if case.shares and case.shares[i] else BLANK} {_shares_word(case)}, donne pouvoir à ........................................ pour me représenter à l'assemblée du {_day(file.meeting_date)} et y voter en mon nom."),
            ("sign", ["Date et signature, précédée de la mention « Bon pour pouvoir »"]),
        ]
    out.append(("break", ""))
    out += _header(case)
    out.append(("title", "Texte des résolutions proposées"))
    out += _resolution_blocks(case, with_votes=False)
    return out


def _resolution_blocks(case: LegalCase, with_votes: bool) -> Blocks:
    ordinals = ("Première", "Deuxième", "Troisième", "Quatrième", "Cinquième")
    kind = "décision" if case.sole else "résolution"
    out: Blocks = []
    for ordinal, r in zip(ordinals, resolutions(case)):
        out.append(("head", f"{ordinal} {kind} : {r['title'][0].lower()}{r['title'][1:]}"))
        out += r["blocks"]
        if with_votes and not case.sole:
            out.append(("vote", _vote_words(case, r["code"])))
    return out


def _vote_words(case: LegalCase, code: str) -> str:
    vote = case.vote(code)
    if not case.approved:
        return f"Vote : {BLANK}"
    verdict = "adoptée" if vote["adopted"] else "rejetée"
    if vote["against"] == vote["abstain"] == 0:
        return f"Cette résolution est {verdict} à l'unanimité des voix exprimées."
    return f"Cette résolution est {verdict} : {_count(vote['in_favour'])} voix pour, {_count(vote['against'])} contre, {_count(vote['abstain'])} abstention(s)."


def _attendance_rows(case: LegalCase) -> List[list]:
    rows = []
    for i, associate in enumerate(case.associates):
        seen = case.attendance_of(i)
        state = {ABSENT: "Absent(e)", REPRESENTED: f"Représenté(e) par {seen['proxy'] or BLANK}"}.get(seen["status"], "Présent(e)")
        rows.append([str(associate["name"]), _count(case.shares[i]), state])
    return rows


def _attendance_sheet(case: LegalCase) -> Blocks:
    rows = [[name, shares, (state if case.approved else ""), ""] for name, shares, state in _attendance_rows(case)]
    rows.append(["Total", _count(sum(case.shares)), "", ""])
    return [
        *_header(case),
        ("title", "Feuille de présence"),
        ("center", f"Assemblée générale ordinaire annuelle du {_day(case.file.meeting_date)}"),
        ("table", ["Associé", _shares_word(case).capitalize(), "Présence", "Signature"], rows),
        ("text", "Feuille de présence certifiée exacte."),
        ("sign", [f"Présidence de séance\n{case.chair or BLANK}"] + (["Scrutateurs", "Secrétaire"] if case.form in SA_FORMS else [])),
    ]


def _report(case: LegalCase) -> Blocks:
    f, p, file = case.figures, case.previous_figures, case.file
    labels = (("Chiffre d'affaires", "chiffre_affaires"), ("Résultat d'exploitation", "resultat_exploitation"), ("Résultat net", "resultat_net"), ("Total du bilan", "total_bilan"), ("Capitaux propres", "capitaux_propres"))
    if p:
        headers, rows = ["", "Exercice", "Exercice précédent"], [[label, _eur(f[k]), _eur(p[k])] for label, k in labels]
    else:
        headers, rows = ["", "Exercice"], [[label, _eur(f[k])] for label, k in labels]
    by_code = {r["code"]: r["blocks"] for r in resolutions(case)}
    out: Blocks = [
        *_header(case),
        ("title", "Rapport de gestion"),
        ("center", f"Exercice du {_day(case.fy.start_date)} au {_day(case.fy.end_date)}"),
        ("head", "Situation de la société et activité de l'exercice"),
        *_free(file.report_activity),
        ("table", headers, rows),
        ("head", "Événements importants depuis la clôture"),
        *_free(file.report_events),
        ("head", "Évolution prévisible et perspectives"),
        *_free(file.report_outlook),
        ("head", "Recherche et développement"),
        *_free(file.report_research),
        ("head", "Proposition d'affectation du résultat"),
        ("text", "Il est proposé d'adopter la décision suivante :"),
        *by_code["AFFECTATION"],
    ]
    if case.is_tax:
        amount = file.non_deductible_expenses
        out += [("head", "Dépenses non déductibles"), ("text", "L'exercice ne comporte aucune dépense visée au 4 de l'article 39 du code général des impôts." if amount == 0 else f"Les dépenses visées au 4 de l'article 39 du code général des impôts s'élèvent à {_eur(amount)}.")]
    return [*out, ("sign", [f"Pour {_management(case)}\n{case.director or BLANK}"])]


def _free(text: str) -> Blocks:
    return [("text", line.strip()) for line in text.splitlines() if line.strip()] or [("text", BLANK)]


def _minutes(case: LegalCase) -> Blocks:
    file, end = case.file, _day(case.fy.end_date)
    when = f"Le {_day(file.meeting_date)}{f', à {file.meeting_time}' if file.meeting_time else ''}"
    title = f"Procès-verbal des décisions de l'associé unique du {_day(file.meeting_date)}" if case.sole else f"Procès-verbal de l'assemblée générale ordinaire annuelle du {_day(file.meeting_date)}"
    out: Blocks = [*_header(case), ("title", title)]
    documents = ["les comptes annuels et l'inventaire"]
    if not case.sole:
        documents.append("le texte des résolutions proposées")
    if _has_report(case):
        documents.append("le rapport de gestion")
    if file.auditor_name.strip():
        documents.append(f"le rapport du commissaire aux comptes, {file.auditor_name.strip()}")
    if case.sole:
        owner = case.associates[0]["name"] if case.associates else BLANK
        out += [
            ("text", f"{when}, à {case.place or BLANK}, {owner}, associé unique de la société {case.company.name}, propriétaire de la totalité des {_shares_word(case)} composant le capital social, a pris les décisions suivantes, relatives à l'exercice clos le {end}, au vu des documents ci-dessous :"),
            *(("item", d) for d in documents),
        ]
        out += _resolution_blocks(case, with_votes=False)
        out.append(("text", "Le présent procès-verbal est signé et porté au registre des décisions de l'associé unique."))
        signatures = [f"L'associé unique\n{owner}"]
        if not case.sole_is_manager:
            signatures.append(f"Pour {_management(case)}\n{case.director or BLANK}")
        return [*out, ("sign", signatures)]

    present = sum(s for i, s in enumerate(case.shares) if case.attendance_of(i)["status"] != ABSENT)
    total, word = sum(case.shares), _shares_word(case)
    how = "" if not file.convocation_date else f", sur convocation du {_day(file.convocation_date)}"
    second = ", réunis sur seconde consultation," if file.second_consultation else ""
    out += [
        ("text", f"{when}, les associés de la société {case.company.name}{second} se sont réunis en assemblée générale ordinaire annuelle à {case.place or BLANK}{how}."),
        ("text", f"La séance est présidée par {case.chair or BLANK}." + (" Le bureau est complété par deux scrutateurs et un secrétaire, qui signent le présent procès-verbal." if case.form in SA_FORMS else "")),
        ("table", ["Associé", word.capitalize(), "Présence"], _attendance_rows(case)),
        ("text", f"Les associés présents ou représentés possèdent {_count(present)} {word} sur {_count(total)}."
                 + (" Le quorum étant atteint, l'assemblée peut valablement délibérer." if case.form in SA_FORMS and case.quorum_reached else "")),
        ("text", "L'ordre du jour est le suivant :"),
        *(("item", t) for _c, t in resolution_titles(case)),
        ("text", "Sont déposés sur le bureau :"),
        *(("item", d) for d in documents),
        ("text", "Il est donné lecture des documents présentés, puis la discussion est ouverte. Résumé des débats :"),
        *_free(file.debates),
        ("text", "Plus personne ne demandant la parole, les résolutions suivantes sont mises aux voix."),
        *_resolution_blocks(case, with_votes=True),
        ("text", "L'ordre du jour étant épuisé, la séance est levée. Le présent procès-verbal est signé après lecture."),
    ]
    signatures = [f"Présidence de séance\n{case.chair or BLANK}"]
    if case.form in SA_FORMS:
        signatures += ["Scrutateurs", "Secrétaire"]
    elif case.director and case.chair != case.director:
        signatures.append(f"Pour {_management(case)}\n{case.director}")
    return [*out, ("sign", signatures)]


def _extract(case: LegalCase) -> Blocks:
    """Affectation proposée et votée : la seule partie du procès-verbal que le greffe demande."""
    source = "des décisions de l'associé unique" if case.sole else "du procès-verbal de l'assemblée générale ordinaire annuelle"
    allocation = next(r for r in resolutions(case) if r["code"] == "AFFECTATION")
    out: Blocks = [
        *_header(case),
        ("title", "Affectation du résultat"),
        ("center", f"Extrait {source} du {_day(case.file.meeting_date)}"),
        ("head", "Proposition d'affectation"),
        ("text", f"Il a été proposé d'affecter le résultat de l'exercice clos le {_day(case.fy.end_date)} selon les termes de la décision ci-dessous, adoptée sans modification."),
        ("head", "Décision"),
        *allocation["blocks"],
    ]
    if not case.sole:
        out.append(("vote", _vote_words(case, "AFFECTATION")))
    return [*out, ("text", "Extrait certifié conforme."), ("sign", [f"Représentant légal\n{case.director or BLANK}"])]


def _confidentiality(case: LegalCase) -> Blocks:
    """Rubriques des modèles réglementaires (annexes 1-5, 1-5-1 et 1-5-2 de la partie Arrêtés du code de commerce)."""
    c, end, kind = case.company, _day(case.fy.end_date), case.file.publication
    titles = {
        "CONFIDENTIEL": "Déclaration de confidentialité des comptes annuels",
        "RESULTAT": "Déclaration de confidentialité du compte de résultat",
        "SIMPLIFIEE": "Déclaration de publication simplifiée des comptes annuels",
    }
    subject = {
        "CONFIDENTIEL": f"déclare que les comptes annuels de l'exercice clos le {end} et qui sont déposés en annexe au registre du commerce et des sociétés ne seront pas rendus publics en application de l'article L. 232-25 du code de commerce et du premier alinéa de l'article L. 524-6-6 du code rural et de la pêche maritime",
        "RESULTAT": f"demande que le compte de résultat de l'exercice clos le {end}, déposé en annexe au registre du commerce et des sociétés, ne sera pas rendu public, en application du deuxième alinéa de l'article L. 232-25 du code de commerce",
        "SIMPLIFIEE": f"demande que ne sera rendue publique qu'une présentation simplifiée du bilan et de l'annexe de l'exercice clos le {end}, en application du troisième alinéa de l'article L. 232-25 du code de commerce",
    }
    pledge = {
        "CONFIDENTIEL": "la société répond à la définition des micro-entreprises au sens de l'article L. 123-16-1 du code de commerce, n'est pas mentionnée à l'article L. 123-16-2 du même code et n'a pas pour activité la gestion des titres de participations et de valeurs mobilières",
        "RESULTAT": "la société répond à la définition des petites entreprises au sens de l'article L. 123-16 du code de commerce, n'est pas mentionnée à l'article L. 123-16-2 du même code et n'appartient pas à un groupe au sens de l'article L. 233-16 du même code",
        "SIMPLIFIEE": "la société répond à la définition des moyennes entreprises au sens de l'article L. 123-16 du code de commerce, n'est pas mentionnée à l'article L. 123-16-2 du même code et n'appartient pas à un groupe au sens de l'article L. 233-16 du même code",
    }
    return [
        ("title", titles[kind]),
        ("head", "1. Déclarant"),
        ("text", f"Dénomination : {c.name}"),
        ("text", f"Immatriculation au registre du commerce et des sociétés : {c.siren} RCS {c.rcs_city or BLANK}"),
        ("text", f"Représentant légal signataire (nom, prénom, qualité) : {case.director or BLANK}, {BLANK if not case.director else 'représentant légal'}"),
        ("head", "2. Objet de la déclaration"),
        ("text", f"Le déclarant {subject[kind]}."),
        ("head", "3. Engagement"),
        ("text", f"Le soussigné atteste sur l'honneur l'exactitude des renseignements portés sur la présente déclaration et que {pledge[kind]}."),
        ("text", "Toute fausse déclaration de confidentialité des comptes annuels constitue un faux et un usage de faux passible des peines d'amende et d'emprisonnement prévues aux articles 441-1 et suivants du code pénal."),
        ("sign", ["Fait à ........................................, le ....................\nSignature du représentant légal"]),
    ]


_DOCUMENTS: Dict[str, tuple] = {
    "convocation": ("Convocation, pouvoir et projet de résolutions", _convocation),
    "presence": ("Feuille de présence", _attendance_sheet),
    "rapport": ("Rapport de gestion", _report),
    "pv": ("Procès-verbal", _minutes),
    "extrait": ("Extrait pour le greffe : affectation du résultat", _extract),
    "confidentialite": ("Déclaration pour le greffe", _confidentiality),
}


def available_documents(case: LegalCase) -> List[dict]:
    out = []
    for code, (label, _build) in _DOCUMENTS.items():
        note = ""
        if case.sole and code in ("convocation", "presence"):
            continue
        if code == "extrait" and case.files_accounts is False:
            continue
        if code == "confidentialite" and (case.file.publication == "PUBLIC" or case.files_accounts is False):
            continue
        if code == "rapport":
            note = {True: "Obligatoire", False: "Facultatif pour cette taille d'entreprise", None: "Obligation à déterminer selon l'effectif"}[case.report_required]
        if code == "pv" and case.sole:
            label = "Décisions de l'associé unique"
        out.append({"code": code, "label": label, "note": note})
    return out


def build_document(db: Session, company_id: int, fiscal_year_id: int, code: str, file_format: str) -> tuple[bytes, str]:
    case = LegalCase(db, company_id, fiscal_year_id)
    if code not in {d["code"] for d in available_documents(case)}:
        raise HTTPException(status_code=404, detail="Ce document n'existe pas pour cette société.")
    label, build = _DOCUMENTS[code]
    render: Callable[[str, Blocks], bytes] = _to_docx if file_format == "docx" else _to_pdf
    return render(f"{label} - {case.company.name}", build(case)), f"{code}-{case.company.siren}-{case.fy.end_date.year}.{file_format}"


def build_filing_package(db: Session, company_id: int, fiscal_year_id: int) -> tuple[bytes, str]:
    """Une pièce par fichier PDF, comme le guichet unique les demande."""
    from .plaquette_cerfa import build_cerfa_plaquette_pdf, get_plaquette_catalog_for_company

    case = LegalCase(db, company_id, fiscal_year_id)
    if case.files_accounts is False:
        raise HTTPException(status_code=400, detail="Cette société ne dépose pas ses comptes au greffe.")
    blocking = [c["text"] for c in filing_checks(case) if c["level"] == BLOCKING]
    if blocking:
        raise HTTPException(status_code=400, detail=" ".join(blocking))

    offered = [f["code"] for f in get_plaquette_catalog_for_company(db, company_id, fiscal_year_id)["forms"]]
    wanted = ["2033-A-SD", "2033-B-SD"] if "2033-A-SD" in offered else ["2050-SD", "2051-SD", "2052-SD", "2053-SD"]
    if case.size != "MICRO" or case.file.relief_excluded:  # L123-16-1 : une micro-entreprise n'établit pas d'annexe
        wanted.append("PLAQUETTE-ANNEXE")
    missing = [code for code in wanted if code not in offered]
    if missing:
        raise HTTPException(status_code=400, detail=f"Le régime fiscal du dossier ne donne pas {', '.join(missing)} : vérifiez la fiche client.")
    cover = _to_pdf("Comptes annuels", [
        *_header(case),
        ("title", "Comptes annuels"),
        ("center", f"Exercice du {_day(case.fy.start_date)} au {_day(case.fy.end_date)}"),
        ("text", "Bilan, compte de résultat" + (" et annexe." if "PLAQUETTE-ANNEXE" in wanted else ". La société, micro-entreprise, est dispensée d'établir une annexe.")),
        ("text", "Comptes annuels certifiés conformes à ceux qui ont été approuvés le " + _day(case.file.meeting_date) + "."),
        ("sign", [f"Représentant légal\n{case.director}"]),
    ])
    writer = PdfWriter()
    for part in (cover, build_cerfa_plaquette_pdf(db, company_id, fiscal_year_id, wanted)):
        for page in PdfReader(io.BytesIO(part)).pages:
            writer.add_page(page)
    accounts = io.BytesIO()
    writer.write(accounts)

    pieces = [("1-comptes-annuels.pdf", accounts.getvalue()), ("2-affectation-du-resultat.pdf", _to_pdf("Affectation du résultat", _extract(case)))]
    if case.file.publication != "PUBLIC":
        pieces.append(("3-declaration.pdf", _to_pdf("Déclaration", _confidentiality(case))))
    if any(len(content) > MAX_FILING_PDF for _name, content in pieces):
        raise HTTPException(status_code=400, detail="Une pièce dépasse 10 Mo, la limite du guichet unique.")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in pieces:
            zf.writestr(name, content)
    return out.getvalue(), f"depot-comptes-{case.company.siren}-{case.fy.end_date.year}.zip"


# --- Mise en page ---
_ALIGN = {"company": 1, "center": 1, "title": 1, "draft": 1, "right": 2}


def _to_pdf(title: str, blocks: Blocks) -> bytes:
    from xml.sax.saxutils import escape

    regular, bold = _embed_fonts()
    base = ParagraphStyle("text", fontName=regular, fontSize=9.5, leading=14, spaceAfter=6)
    style = {
        "text": base,
        "center": ParagraphStyle("center", parent=base, alignment=1, spaceAfter=1),
        "right": ParagraphStyle("right", parent=base, alignment=2),
        "company": ParagraphStyle("company", parent=base, fontName=bold, fontSize=13, leading=17, alignment=1, spaceAfter=2),
        "title": ParagraphStyle("title", parent=base, fontName=bold, fontSize=12.5, leading=17, alignment=1, spaceBefore=16, spaceAfter=10),
        "head": ParagraphStyle("head", parent=base, fontName=bold, fontSize=10, spaceBefore=10, spaceAfter=4, keepWithNext=1),
        "item": ParagraphStyle("item", parent=base, leftIndent=14, bulletIndent=4, spaceAfter=2),
        "vote": ParagraphStyle("vote", parent=base, leftIndent=14, textColor=colors.HexColor("#374151")),
        "draft": ParagraphStyle("draft", parent=base, fontName=bold, fontSize=8.5, alignment=1, textColor=colors.HexColor("#b45309"), spaceAfter=8),
    }
    cell = ParagraphStyle("cell", parent=base, fontSize=8.5, leading=11, spaceAfter=0)
    width = 170 * mm
    story = []
    for kind, *content in blocks:
        if kind == "break":
            story.append(PageBreak())
        elif kind == "item":
            story.append(Paragraph(escape(content[0]), style["item"], bulletText="–"))
        elif kind == "table":
            headers, rows = content
            numeric = _numeric_columns(headers, rows)
            cells = [
                [Paragraph(escape(str(v)), ParagraphStyle("c", parent=cell, fontName=bold if r == 0 else regular, alignment=2 if i in numeric else 0)) for i, v in enumerate(row)]
                for r, row in enumerate([headers, *rows])
            ]
            first = width * 0.4
            table = Table(cells, colWidths=[first] + [(width - first) / (len(headers) - 1)] * (len(headers) - 1), repeatRows=1)
            table.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5c0")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5ec")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story += [Spacer(1, 4), table, Spacer(1, 9)]
        elif kind == "sign":
            row = [Paragraph(escape(label).replace("\n", "<br/>"), cell) for label in content[0]]
            row = [""] * (2 - len(row)) + row  # une seule signature se place à droite
            signatures = Table([row], colWidths=[width / len(row)] * len(row), rowHeights=[26 * mm])
            signatures.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(KeepTogether([Spacer(1, 12), signatures]))
        else:
            story.append(Paragraph(escape(content[0]), style[kind]))

    def footer(canvas, doc) -> None:
        canvas.setFont(regular, 7.5)
        canvas.setFillColor(colors.HexColor("#6b7280"))
        canvas.drawCentredString(A4[0] / 2, 10 * mm, f"Page {doc.page}")

    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=20 * mm, title=title, author="ZLCompta").build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def _numeric_columns(headers: list, rows: List[list]) -> set:
    def numeric(value: str) -> bool:
        return value == BLANK or value.replace("\u00a0", "").replace(",", "").replace("€", "").replace("-", "").isdigit()

    return {i for i in range(1, len(headers)) if rows and all(numeric(str(r[i])) for r in rows)}


def _to_docx(title: str, blocks: Blocks) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    doc.core_properties.title, doc.core_properties.author = title, "ZLCompta"
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Cm(2)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    align = {1: WD_ALIGN_PARAGRAPH.CENTER, 2: WD_ALIGN_PARAGRAPH.RIGHT}
    sizes = {"company": 15, "title": 14, "head": 11.5, "draft": 9.5}

    for kind, *content in blocks:
        if kind == "break":
            doc.add_page_break()
        elif kind == "item":
            doc.add_paragraph(content[0], style="List Bullet")
        elif kind == "table":
            headers, rows = content
            numeric = _numeric_columns(headers, rows)
            table = doc.add_table(rows=0, cols=len(headers), style="Table Grid")
            for r, values in enumerate([headers, *rows]):
                for i, (target, value) in enumerate(zip(table.add_row().cells, values)):
                    paragraph = target.paragraphs[0]
                    paragraph.add_run(str(value)).bold = r == 0
                    if i in numeric:
                        paragraph.alignment = align[2]
            doc.add_paragraph()
        elif kind == "sign":
            labels = [""] * (2 - len(content[0])) + content[0]
            table = doc.add_table(rows=1, cols=len(labels))
            for target, value in zip(table.rows[0].cells, labels):
                target.text = value + "\n\n\n"
        else:
            paragraph = doc.add_paragraph()
            run = paragraph.add_run(content[0])
            run.bold = kind in sizes
            if kind in sizes:
                run.font.size = Pt(sizes[kind])
            if kind == "draft":
                run.font.color.rgb = RGBColor(0xB4, 0x53, 0x09)
            if kind == "center":
                paragraph.paragraph_format.space_after = Pt(0)
            if kind in ("title", "head"):
                paragraph.paragraph_format.space_before = Pt(14 if kind == "title" else 10)
                paragraph.paragraph_format.keep_with_next = True
            paragraph.alignment = align.get(_ALIGN.get(kind))
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
