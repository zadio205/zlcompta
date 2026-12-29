"""
Lecture d'une facture d'achat (PDF ou photo) pour préremplir sa saisie. Tout se passe sur le poste : rien n'est envoyé.

Une information absente ou douteuse vaut None, jamais une valeur par défaut : l'utilisateur la complète.
"""
import io
import re
from calendar import monthrange
from datetime import date, timedelta
from typing import Iterator, List, Optional, Tuple

from PIL import Image, ImageOps

from .cii import CiiInvoice, InvalidInvoice, parse_cii
from .edi.validator import is_valid_luhn
from .ocr_engine import (
    _FRENCH_MONTHS, AMOUNT, _extract_issuer_and_buyer, _infer_pcg_account, _parse_amount_fr, extract_invoice_number_from_text, extract_raw_text_hybrid,
    matches_active_company, reading_warnings,
)
from .pdf_engine import extract_facturx_from_pdf

LEGAL_RATES = (20.0, 10.0, 8.5, 5.5, 2.1, 13.0, 1.75, 1.05, 0.9)
FIELDS = ("name", "siren", "number", "issue_date", "due_date", "amount_ht", "tva_rate", "amount_tva")
CREDIT_NOTE = "Ce document est un avoir : cet écran ne les gère pas encore, transmettez-le à votre comptable."
OWN_INVOICE = "Cette facture semble émise par votre entreprise : une vente se saisit dans « Devis et factures »."


def read_purchase_invoice(content: bytes, kind: str, company_name: str, company_siren: str) -> dict:
    """Champs lus (voir FIELDS), `purpose` : ce qui dit l'objet de la dépense, `lines` : le texte, `warnings` : ce qu'il faut vérifier."""
    if kind == "application/pdf":
        electronic = _electronic(content)
        if electronic is not None:
            return _from_cii(electronic, company_name, company_siren)
        name = "facture.pdf"
    else:
        name, content = ("facture.png" if kind == "image/png" else "facture.jpg"), _upright(content)
    text, _confidence, engine = extract_raw_text_hybrid(content, name)
    read = _from_text(text, company_name, company_siren)
    read["warnings"] += reading_warnings(engine)
    return read


def _result(warnings: Optional[List[str]] = None, lines: Optional[List[str]] = None, purpose: Tuple[str, ...] = (), **fields) -> dict:
    return {**dict.fromkeys(FIELDS), "purpose": purpose, "lines": lines or [], "warnings": warnings or [], **{k: v for k, v in fields.items() if v not in ("", None)}}


# --- Facture électronique : les valeurs exactes ---
def _electronic(content: bytes) -> Optional[CiiInvoice]:
    try:
        return parse_cii(extract_facturx_from_pdf(content)[1])
    except Exception:  # pas de fichier joint, ou illisible : on lit la page
        return None


def _from_cii(inv: CiiInvoice, company_name: str, company_siren: str) -> dict:
    if inv.is_credit_note:
        return _result([CREDIT_NOTE])
    if inv.seller.siren == company_siren or not inv.seller.siren and matches_active_company(inv.seller.name, "", company_name, ""):
        return _result([OWN_INVOICE])
    ht, ttc = (None if v is None else float(v) for v in (inv.amount_ht, inv.amount_ttc))
    amounts = {} if ht is None or ttc is None or not 0 < ht <= ttc else _split(ht, round(ttc - ht, 2))
    warnings = [f"Facture en {inv.currency} : saisissez les montants en euros."] if inv.currency not in ("", "EUR") else []
    return _result(
        warnings, purpose=(inv.seller.name,), name=inv.seller.name, siren=inv.seller.siren, number=inv.number, issue_date=inv.issue_date, due_date=inv.due_date,
        **({} if warnings else amounts),
    )


# --- Page imprimée ou photographiée ---
def _upright(content: bytes) -> bytes:
    """Un téléphone note la rotation de la photo à côté de l'image : on l'applique avant de lire."""
    try:
        picture = Image.open(io.BytesIO(content))
        if picture.getexif().get(0x0112, 1) == 1:
            return content
        out = io.BytesIO()
        ImageOps.exif_transpose(picture).save(out, picture.format)
        return out.getvalue()
    except Exception:
        return content


def _from_text(text: str, company_name: str, company_siren: str) -> dict:
    for dotted, plain in ((r"H\.\s?T\.?", "HT"), (r"T\.\s?T\.\s?C\.?", "TTC"), (r"T\.\s?V\.\s?A\.?", "TVA"), (r"toutes\s+taxes\s+comprises", "TTC"), (r"hors[ -]taxes?", "HT")):
        text = re.sub(rf"(?<![A-Za-z]){dotted}(?![A-Za-z])", plain, text, flags=re.IGNORECASE)
    amounts, warnings = _amounts(text)
    if amounts is None or re.search(r"(?im)^\s*(?:facture\s+d['’]\s*)?avoir(?:\s+n|\s*[:#]|\s*$)|\bnote\s+de\s+cr[ée]dit\b|\bcredit\s+note\b", text):
        return _result([CREDIT_NOTE])
    issuer, buyer, body = _extract_issuer_and_buyer(text, "")
    # Une seconde colonne peut suivre le nom sur la même ligne
    name = "" if issuer["name"] in ("Fournisseur", "Tiers OCR") else re.split(r"(?i)\s+(?:facture|invoice|n°|date|siren|siret|page)\b|\s+n°", issuer["name"])[0].strip(" -–|:")
    own = matches_active_company(name, "", company_name, "")
    issued, due = _dates(text)
    detail = re.split(r"(?i)\b(?:TOTAL|MONTANT)\s+(?:HT|TTC)\s*[:€\d]", body)[0]
    return _result(
        [OWN_INVOICE] * own + warnings, text.splitlines(), () if own else (name, detail), name="" if own else name,
        siren="" if own else _siren(text, issuer["siren"], buyer["siren"], company_siren), number=_number(text), issue_date=issued, due_date=due, **amounts,
    )


def _siren(text: str, issuer: str, buyer: str, company_siren: str) -> str:
    """Seul un numéro dont la clé est juste est retenu, et jamais celui de l'entreprise qui reçoit la facture."""
    if issuer != company_siren and is_valid_luhn(issuer):
        return issuer
    written = re.findall(r"(?i)(?:\b(?:SIREN|SIRET|RCS)\b[^\d\n]{0,40}|\bFR ?[0-9A-Z]{2} ?)((?:\d[ .]?){9})", text)
    written += re.findall(r"(?i)(?<!\d)(\d{3}[ .]?\d{3}[ .]?\d{3})\s*(?:RCS|R\.C\.S)\b", text)
    others = {s for s in (re.sub(r"\D", "", w) for w in written) if s not in (company_siren, buyer) and is_valid_luhn(s)}
    return others.pop() if len(others) == 1 else ""


def _number(text: str) -> str:
    found = extract_invoice_number_from_text(text)
    if found and next(_written_dates(found), None) is None:
        return found
    code = r"((?=[A-Z0-9\-/_]*\d)[A-Z0-9][A-Z0-9\-/_]{1,28})"
    for label in (r"\bfacture[ \t]+", r"\binvoice[ \t]+(?:number|no\.?)[ \t]*:?[ \t]*", r"(?:^|\s)(?:n°|num[ée]ro)[ \t]*:?[ \t]*"):
        for m in re.finditer(rf"(?im){label}{code}", text):
            if next(_written_dates(m.group(1)), None) is None:
                return m.group(1)
    return ""


# --- Dates ---
_MONTH = "|".join(sorted(_FRENCH_MONTHS, key=len, reverse=True))
_DATE = re.compile(
    rf"(?<!\d)(?<!\d[/.\-])(?:(?P<y>20\d\d)-(?P<m>\d\d)-(?P<d>\d\d)|(?P<d2>\d{{1,2}})[/.\-](?P<m2>\d{{1,2}})[/.\-](?P<y2>20\d\d|\d\d)"
    rf"|(?P<d3>\d{{1,2}})(?:er)?\s+(?P<m3>{_MONTH})\.?\s+(?P<y3>20\d\d))(?!\d|[/.\-]\d)", re.IGNORECASE)
_ISSUED = r"\bdate\s+de\s+(?:la\s+)?factur(?:e|ation)|\bdate\s+d['’ ]?\s*[ée]mission|\b[ée]mise?\s+le|\b(?:facture|ticket)\b[^\n]{0,40}?\bdu\b|\bdate\b(?!\s+(?:d|limite))"
_DUE = (r"[ée]ch[ée]ance|\b[àa]\s+(?:payer|r[ée]gler)\s+(?:avant\s+)?le|\bdate\s+limite(?:\s+de\s+(?:paiement|r[èe]glement))?"
        r"|\bpr[ée]l(?:[èe]vement|ev[ée]e?)\s+(?:pr[ée]vu\s+)?le"
        r"|\b(?:payable|paiement|r[èe]glement)\s+(?:attendu\s+)?(?:au\s+plus\s+tard\s+|avant\s+)?le\b")


def _written_dates(text: str) -> Iterator[Tuple[int, int, date]]:
    for m in _DATE.finditer(text):
        g = {k: v for k, v in m.groupdict().items() if v}
        year, month, day = (next(v for k, v in g.items() if k[0] == part) for part in "ymd")
        try:
            yield m.start(), m.end(), date(int(year) + (2000 if len(year) == 2 else 0), int(_FRENCH_MONTHS.get(month.lower(), month)), int(day))
        except ValueError:
            continue


def _dates(text: str) -> Tuple[Optional[date], Optional[date]]:
    known = list(_written_dates(text))

    def labelled(pattern: str, skip: Optional[int] = None):
        for label in re.finditer(pattern, text, re.IGNORECASE):
            after = [d for d in known if label.end() <= d[0] <= label.end() + 40]
            if after and after[0][0] == skip:  # deux titres côte à côte, puis les deux dates : la seconde est l'échéance
                after = [d for d in after[1:] if d[0] - after[0][1] <= 15]
            if after:
                return after[0]
        return None

    today = date.today()
    issued = labelled(_ISSUED)
    due = labelled(_DUE, issued[0] if issued else None)
    if issued is None:
        issued = next((d for d in known if d != due and d[2] <= today), None)
    issue_date = issued[2] if issued and issued[2] <= today else None
    due_date = due[2] if due else _after_delay(text, issue_date)
    if issue_date and due_date and due_date < issue_date:
        due_date = None
    return issue_date, due_date


def _after_delay(text: str, issued: Optional[date]) -> Optional[date]:
    """« Règlement à 30 jours », avec ou sans « fin de mois », ou « à réception »."""
    if issued is None:
        return None
    for line in text.splitlines():
        terms = re.search(r"(?i)\b(?:paiement|r[èe]glement|[ée]ch[ée]ance|payable)\b(.*)", line)
        if not terms or re.search(r"(?i)retard|escompte|p[ée]nalit", line):
            continue
        delay = re.search(r"(?i)(?<!\d)(\d{1,3})\s*jours?(\s+fin\s+de\s+mois)?", terms.group(1))
        if delay and 0 < int(delay.group(1)) <= 120:
            due = issued + timedelta(days=int(delay.group(1)))
            return due.replace(day=monthrange(due.year, due.month)[1]) if delay.group(2) else due
        if re.search(r"(?i)\br[ée]ception\b|\bcomptant\b", terms.group(1)):
            return issued
    return None


# --- Montants ---
def _split(ht: float, tva: float) -> dict:
    rate = next((r for r in LEGAL_RATES if abs(ht * r / 100 - tva) <= 0.05), round(tva / ht * 100, 2)) if tva else 0.0
    return {"amount_ht": ht, "tva_rate": min(rate, 20.0), "amount_tva": tva}


def _legal(ht: float, tva: float) -> bool:
    return any(abs(ht * r / 100 - tva) <= max(0.02, ht * 0.0001) for r in LEGAL_RATES)


def _amounts(text: str) -> Tuple[Optional[dict], List[str]]:
    """HT, taux et TVA, avec ce qui a dû être supposé. None pour un total négatif : c'est un avoir."""
    if re.search(r"\b(?:USD|GBP|CHF)\b|[$£]", text) and not re.search(r"€|\bEUR", text):
        return {}, ["Facture en devise étrangère : saisissez les montants en euros."]

    def written(label: str, gap: str = r"[ \t\u00a0]*") -> List[float]:
        unit = rf"(?:{gap}\((?:EUR|€|euros?)\)|{gap}en\s+euros?)?{gap}[:=]?{gap}(?:€|EUR)?{gap}"
        found = re.findall(rf"(?i)(?:{label}){unit}{AMOUNT}", text)
        return [(-1 if raw.startswith("-") else 1) * (_parse_amount_fr(raw) or 0.0) for raw in found]

    total = r"\b(?:TOTAL|MONTANT)\s+(?:\w+\s+)?"
    # Le total de la facture d'abord : « net à payer » peut être diminué d'un acompte
    ttc = next((found[-1] for found in (written(total + "TTC"), written(r"\bNET\s+[ÀA]\s+PAYER(?:\s+TTC)?|\bTOTAL\s+[ÀA]\s+PAYER"), written(r"\bTTC")) if found), None)
    if ttc is not None and ttc < 0:
        return None, []
    bases = [b for b in written(total + r"HT|\bBASE\s+HT|\bNET\s+HT") if b > 0]
    vat_lines = written(total + "TVA") or written(r"\bTVA(?:[ \t]*\(?\d{1,2}(?:[.,]\d{1,2})?[ \t]*%\)?)?")
    vat = vat_lines[-1] if len(vat_lines) == 1 else None

    fitting = [(b, round(ttc - b, 2)) for b in bases if ttc and -0.005 <= ttc - b <= b * 0.2 + 0.05]
    if fitting:
        return _split(*max(fitting, key=lambda pair: (_legal(*pair) or pair[1] == 0, pair[0]))), []
    if ttc and vat and vat <= ttc / 6 + 0.05:
        return _split(round(ttc - vat, 2), vat), []
    if not ttc and bases and vat is not None and vat <= max(bases) * 0.2 + 0.05:
        return _split(max(bases), vat), []
    alone = ttc or (max(bases) if bases else None)
    if alone and re.search(r"(?i)TVA\s+non\s+applicable|293\s*B|exon[ée]r|autoliquidation|franchise\s+en\s+base", text):
        return _split(alone, 0.0), []
    # Libellés et montants séparés par la mise en page : trois montants qui se vérifient entre eux suffisent
    values = sorted({a for raw in re.findall(AMOUNT, text) if (a := _parse_amount_fr(raw))}, reverse=True)[:60]
    for whole in values:
        if ttc and whole != ttc:
            continue
        for base in values:
            tax = round(whole - base, 2)
            if base < whole and tax in values and _legal(base, tax) and (not bases or base in bases):
                return _split(base, tax), []
    ttc = ttc or next(iter(written(total + r"TTC|\bNET\s+[ÀA]\s+PAYER", r"\s*")), None)
    if ttc and ttc > 0:
        ht = round(ttc / 1.2, 2)
        return _split(ht, round(ttc - ht, 2)), ["Seul le total TTC a été lu : le HT et la TVA sont calculés à 20 %."]
    if bases:
        return _split(max(bases), round(max(bases) * 0.2, 2)), ["Seul le montant HT a été lu : la TVA est calculée à 20 %."]
    return {}, []


# --- Nature ---
_NATURES = {
    "626": "TELECOM", "651": "LOCATION", "6061": "ENERGIE", "613": "LOYER", "616": "ASSURANCE", "622": "HONORAIRES", "625": "DEPLACEMENT", "623": "PUBLICITE",
    "615": "ENTRETIEN", "6064": "FOURNITURES",
}


def likely_nature(purpose: Tuple[str, ...]) -> Optional[str]:
    """D'après le nom du fournisseur, puis les lignes facturées. 607000 est la réponse par défaut du moteur, pas une lecture."""
    for text in purpose:
        account = _infer_pcg_account(text)
        nature = next((n for prefix, n in _NATURES.items() if account.startswith(prefix)), None)
        if nature:
            return nature
    return None
