"""
Factures d'achat d'une TPE ou PME : à payer, en retard ou payées.

Chaque facture passe une écriture en brouillard, que le comptable valide. Noter un paiement n'en passe aucune et n'envoie
rien à la banque : le règlement se comptabilise avec le relevé bancaire, comme pour les virements fournisseurs.
"""
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..database import take_write_lock
from ..models import Company, FacturXInvoice, FiscalYear, GedDocument, JournalEntry, PurchaseInvoice, ThirdParty
from ..schemas import JournalEntryCreate
from .accounting import _ensure_acc_exists, create_journal_entry, delete_open_entry, update_open_entry, vat_amount
from .company_rules import check_siren
from .crm_mzc import _norm
from .crm_entreprise import next_party_code, open_year
from .ged_ocr import delete_ged_document, save_ged_document
from .purchase_reading import likely_nature, read_purchase_invoice
from .tva import vat_regime

# Nature proposée à l'utilisateur, qui n'a pas à connaître le plan comptable : libellé et compte
NATURES: Dict[str, tuple] = {
    "MARCHANDISES": ("Marchandises à revendre", "607000"),
    "MATIERES": ("Matières premières", "601000"),
    "FOURNITURES": ("Fournitures de bureau", "606400"),
    "PETIT_EQUIPEMENT": ("Petit équipement et outillage", "606300"),
    "ENERGIE": ("Eau, énergie et carburant", "606100"),
    "SOUS_TRAITANCE": ("Sous-traitance", "611000"),
    "LOYER": ("Loyer des locaux", "613200"),
    "LOCATION": ("Location de matériel et abonnements", "613500"),
    "ENTRETIEN": ("Entretien et réparations", "615000"),
    "ASSURANCE": ("Assurances", "616000"),
    "HONORAIRES": ("Honoraires", "622600"),
    "PUBLICITE": ("Publicité et communication", "623000"),
    "TRANSPORT": ("Transport et livraison", "624000"),
    "DEPLACEMENT": ("Déplacements et repas", "625100"),
    "TELECOM": ("Téléphone, internet et courrier", "626000"),
    "BANQUE": ("Frais bancaires", "627000"),
    "MATERIEL": ("Matériel durable, de plus de 500 € HT", "218000"),
    "AUTRE": ("Autre dépense", "628000"),
}
METHODS = ("VIREMENT", "PRELEVEMENT", "CB", "CHEQUE", "ESPECES", "AUTRE")
_FILE_KINDS = ((b"%PDF-", "application/pdf"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))
MAX_FILE_BYTES = 25 * 1024 * 1024
# Une fois l'écriture validée, ces informations ne changent plus : elles y figurent
_BOOKED = ("third_party_id", "number", "issue_date", "amount_ht", "amount_tva", "nature")


# --- Fournisseurs ---
def _suppliers(db: Session, company_id: int) -> List[ThirdParty]:
    return db.query(ThirdParty).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "FOURNISSEUR").all()


def _supplier(db: Session, company_id: int, supplier_id: Optional[int], new: Optional[dict]) -> ThirdParty:
    """Fournisseur désigné, ou fiche du même SIREN ou du même nom, ou nouvelle fiche."""
    known = _suppliers(db, company_id)
    if supplier_id is not None:
        party = next((p for p in known if p.id == supplier_id), None)
        if party is None:
            raise HTTPException(status_code=404, detail="Fournisseur introuvable.")
        return party
    siren = check_siren(new["siren"]) if new["siren"] else ""
    for party in known:
        if siren and party.siren == siren or _norm(party.name) == _norm(new["name"]) and not (siren and party.siren):
            party.siren = party.siren or siren
            return party
    party = ThirdParty(
        company_id=company_id, party_type="FOURNISSEUR", code_aux=next_party_code(db, company_id, new["name"], "F"), name=new["name"], siren=siren,
        email=new["email"], phone=new["phone"], payment_terms_days=new["payment_terms_days"],
    )
    db.add(party)
    db.flush()
    return party


def list_suppliers(db: Session, company_id: int) -> List[dict]:
    owed: Dict[int, float] = defaultdict(float)
    for p in unpaid(db, company_id):
        owed[p.third_party_id] += p.amount_ttc
    return [
        {
            "id": s.id, "name": s.name, "siren": s.siren or "", "email": s.email or "", "phone": s.phone or "",
            "payment_terms_days": 30 if s.payment_terms_days is None else s.payment_terms_days, "to_pay_ttc": round(owed[s.id], 2),
        }
        for s in sorted(_suppliers(db, company_id), key=lambda s: _norm(s.name))
    ]


# --- Lecture ---
def unpaid(db: Session, company_id: int) -> List[PurchaseInvoice]:
    return (
        db.query(PurchaseInvoice)
        .filter(PurchaseInvoice.company_id == company_id, PurchaseInvoice.paid_on.is_(None))
        .order_by(PurchaseInvoice.due_date, PurchaseInvoice.id)
        .all()
    )


def _days_late(purchase: PurchaseInvoice) -> int:
    return 0 if purchase.paid_on else max(0, (date.today() - purchase.due_date).days)


def _status(purchase: PurchaseInvoice) -> str:
    return "PAYEE" if purchase.paid_on else "EN_RETARD" if _days_late(purchase) else "A_PAYER"


def _amounts(purchases: List[PurchaseInvoice]) -> dict:
    return {"count": len(purchases), "ttc": round(sum(p.amount_ttc for p in purchases), 2)}


def summary(db: Session, company_id: int) -> dict:
    waiting = unpaid(db, company_id)
    late = _amounts([p for p in waiting if _days_late(p)])
    return {**_amounts(waiting), "late_count": late["count"], "late_ttc": late["ttc"]}


def _out(db: Session, purchases: List[PurchaseInvoice]) -> List[dict]:
    def by_id(model, ids) -> dict:
        return {row.id: row for row in db.query(model).filter(model.id.in_({i for i in ids if i}))}

    suppliers = by_id(ThirdParty, [p.third_party_id for p in purchases])
    entries = by_id(JournalEntry, [p.linked_entry_id for p in purchases])
    files = by_id(GedDocument, [p.ged_document_id for p in purchases])

    def one(p: PurchaseInvoice) -> dict:
        entry, file = entries.get(p.linked_entry_id), files.get(p.ged_document_id)
        return {
            "id": p.id, "supplier_id": p.third_party_id, "supplier": suppliers[p.third_party_id].name, "number": p.number,
            "issue_date": str(p.issue_date), "due_date": str(p.due_date), "amount_ht": p.amount_ht, "tva_rate": p.tva_rate, "amount_tva": p.amount_tva,
            "amount_ttc": p.amount_ttc, "nature": p.nature, "nature_label": NATURES[p.nature][0], "description": p.description,
            "status": _status(p), "days_late": _days_late(p), "paid_on": str(p.paid_on) if p.paid_on else None, "payment_method": p.payment_method,
            "entry_status": entry.status if entry else None, "document": {"id": file.id, "filename": file.filename} if file else None,
        }

    return [one(p) for p in purchases]


def list_purchases(db: Session, company_id: int, status: str = "", search: str = "") -> dict:
    """« A_PAYER » comprend les retards. À payer d'abord, par échéance, puis les factures payées, la dernière en tête."""
    everything = db.query(PurchaseInvoice).filter(PurchaseInvoice.company_id == company_id).all()
    waiting = sorted((p for p in everything if not p.paid_on), key=lambda p: (p.due_date, p.id))
    paid = sorted((p for p in everything if p.paid_on), key=lambda p: (p.paid_on, p.id), reverse=True)
    kept = [p for p in waiting + paid if not status or _status(p) == status or status == "A_PAYER" and not p.paid_on]
    items, wanted = _out(db, kept), _norm(search)
    return {
        "items": [i for i in items if wanted in _norm(f"{i['supplier']} {i['number']} {i['description']}")] if wanted else items,
        "totals": {
            "to_pay": _amounts(waiting), "late": _amounts([p for p in waiting if _days_late(p)]),
            "paid_this_year": _amounts([p for p in paid if p.paid_on.year == date.today().year]),
        },
        "natures": [{"code": code, "label": label} for code, (label, _account) in NATURES.items()],
    }


def _find(db: Session, company_id: int, purchase_id: int) -> PurchaseInvoice:
    """Le verrou est pris avant de lire l'état : un double clic ne paie pas deux fois."""
    take_write_lock(db, company_id)
    purchase = (
        db.query(PurchaseInvoice)
        .filter(PurchaseInvoice.id == purchase_id, PurchaseInvoice.company_id == company_id)
        .populate_existing()
        .first()
    )
    if purchase is None:
        raise HTTPException(status_code=404, detail="Facture d'achat introuvable.")
    return purchase


def purchase_out(db: Session, company_id: int, purchase_id: int) -> dict:
    return _out(db, [_find(db, company_id, purchase_id)])[0]


# --- Saisie ---
def _refuse_duplicate(db: Session, company_id: int, supplier: ThirdParty, number: str, purchase_id: int = 0) -> None:
    twins = db.query(PurchaseInvoice.number).filter(
        PurchaseInvoice.company_id == company_id, PurchaseInvoice.third_party_id == supplier.id, PurchaseInvoice.id != purchase_id
    )
    received = db.query(FacturXInvoice).filter(FacturXInvoice.company_id == company_id, FacturXInvoice.direction == "ENTRANTE")
    same_party = [f.invoice_number for f in received if _norm(f.counterparty_name) == _norm(supplier.name) or supplier.siren and (f.counterparty_siren or "")[:9] == supplier.siren]
    if number.casefold() in {n.casefold() for n in (*(n for (n,) in twins), *same_party)}:
        raise HTTPException(status_code=409, detail=f"La facture {number} de {supplier.name} est déjà enregistrée.")


def _checked(db: Session, company_id: int, fields: dict, purchase_id: int = 0) -> dict:
    """Valeurs à enregistrer, contrôlées ; crée au besoin la fiche du fournisseur."""
    issued = fields["issue_date"]
    if issued > date.today():
        raise HTTPException(status_code=400, detail="La date de la facture est à venir : vérifiez-la.")
    ht = round(fields["amount_ht"], 2)
    tva = vat_amount(ht, fields["tva_rate"]) if fields["amount_tva"] is None else round(fields["amount_tva"], 2)
    if tva > vat_amount(ht, 20) + 0.05:
        raise HTTPException(status_code=400, detail="La TVA dépasse 20 % du montant hors taxes : vérifiez les montants.")
    supplier = _supplier(db, company_id, fields["supplier_id"], fields["supplier"])
    _refuse_duplicate(db, company_id, supplier, fields["number"], purchase_id)
    due = fields["due_date"] or issued + timedelta(days=30 if supplier.payment_terms_days is None else supplier.payment_terms_days)
    if due < issued:
        raise HTTPException(status_code=400, detail="L'échéance précède la date de la facture.")
    return {
        "third_party_id": supplier.id, "number": fields["number"], "issue_date": issued, "due_date": due, "amount_ht": ht, "tva_rate": fields["tva_rate"],
        "amount_tva": tva, "amount_ttc": round(ht + tva, 2), "nature": fields["nature"], "description": fields["description"],
    }


def _entry(db: Session, purchase: PurchaseInvoice, year: FiscalYear) -> JournalEntryCreate:
    supplier = db.get(ThirdParty, purchase.third_party_id)
    label, account = NATURES[purchase.nature]
    asset = account.startswith("2")
    text = f"{supplier.name} — Facture {purchase.number}"[:200]
    # En franchise, la TVA payée ne se récupère pas : elle fait partie de la dépense
    recovered = 0.0 if vat_regime(db.get(Company, purchase.company_id), year).startswith("FRANCHISE") else purchase.amount_tva
    single_rate = abs(vat_amount(purchase.amount_ht, purchase.tva_rate) - purchase.amount_tva) <= 0.02
    rate = purchase.tva_rate if recovered and single_rate else None
    lines = [(account, label, round(purchase.amount_ttc - recovered, 2), 0.0, {"tva_rate": rate})]
    if recovered:
        lines.append(("445620" if asset else "445660", "TVA déductible sur immobilisations" if asset else "TVA déductible", recovered, 0.0, {"tva_rate": rate}))
    lines.append((
        "404000" if asset else "401000", "Fournisseurs d'immobilisations" if asset else "Fournisseurs", 0.0, purchase.amount_ttc,
        {"comp_aux_num": supplier.code_aux, "comp_aux_lib": supplier.name[:150]},
    ))
    for number, name, *_rest in lines:
        _ensure_acc_exists(db, purchase.company_id, number, name, "TIERS" if number.startswith("4") else "IMMO" if asset else "CHARGES")
    return JournalEntryCreate(
        fiscal_year_id=year.id, journal_code="AC", ecriture_date=purchase.issue_date, piece_ref=purchase.number, piece_date=purchase.issue_date, label=text,
        validate_immediately=False, source="ACHAT",
        lines=[{"account_num": n, "line_label": text, "debit": debit, "credit": credit, **extra} for n, _name, debit, credit, extra in lines],
    )


def create_purchase(db: Session, company_id: int, fields: dict, *, commit: bool = True) -> dict:
    """Avec `commit=False`, rien n'est gardé si l'appelant annule : c'est l'essai proposé à l'assistant IA."""
    take_write_lock(db, company_id)
    purchase = PurchaseInvoice(company_id=company_id, **_checked(db, company_id, fields))
    year = open_year(db, company_id, purchase.issue_date, "d'enregistrer cette facture")
    entry = create_journal_entry(db, company_id, _entry(db, purchase, year), commit=False)
    purchase.linked_entry_id = entry.id
    db.add(purchase)
    db.commit() if commit else db.flush()
    return _out(db, [purchase])[0]


def update_purchase(db: Session, company_id: int, purchase_id: int, fields: dict) -> dict:
    purchase = _find(db, company_id, purchase_id)
    values = _checked(db, company_id, fields, purchase_id)
    booked_change = any(getattr(purchase, key) != values[key] for key in _BOOKED)
    entry = db.get(JournalEntry, purchase.linked_entry_id) if purchase.linked_entry_id else None
    if booked_change and entry is not None and entry.status == "VALIDE":
        raise HTTPException(status_code=409, detail="L'écriture de cette facture est validée : seules l'échéance et la note peuvent changer. Voyez avec votre comptable.")
    if booked_change and entry is not None:
        year = open_year(db, company_id, values["issue_date"], "de corriger cette facture")
        if year.id != entry.fiscal_year_id:
            raise HTTPException(status_code=409, detail="La nouvelle date change d'exercice : supprimez cette facture, puis saisissez-la de nouveau.")
    for key, value in values.items():
        setattr(purchase, key, value)
    if booked_change and entry is not None:
        update_open_entry(db, company_id, entry.id, _entry(db, purchase, year))
    db.commit()
    return _out(db, [purchase])[0]


def delete_purchase(db: Session, company_id: int, purchase_id: int) -> None:
    purchase = _find(db, company_id, purchase_id)
    if purchase.paid_on:
        raise HTTPException(status_code=409, detail="Cette facture est notée payée : annulez d'abord son paiement.")
    entry = db.get(JournalEntry, purchase.linked_entry_id) if purchase.linked_entry_id else None
    if entry is not None and entry.status == "VALIDE":
        raise HTTPException(status_code=409, detail="L'écriture de cette facture est validée : elle ne se supprime plus. Voyez avec votre comptable.")
    file = db.get(GedDocument, purchase.ged_document_id) if purchase.ged_document_id else None
    db.delete(purchase)
    db.flush()
    delete_open_entry(db, company_id, entry.id) if entry is not None else db.commit()
    if file is not None:
        delete_ged_document(db, file)


# --- Paiement ---
def pay_purchase(db: Session, company_id: int, purchase_id: int, paid_on: date, method: str) -> dict:
    purchase = _find(db, company_id, purchase_id)
    if purchase.paid_on:
        raise HTTPException(status_code=409, detail=f"Cette facture est déjà notée payée le {purchase.paid_on:%d/%m/%Y}.")
    if paid_on > date.today():
        raise HTTPException(status_code=400, detail="La date du paiement est à venir : notez-le une fois fait.")
    purchase.paid_on, purchase.payment_method = paid_on, method
    db.commit()
    return _out(db, [purchase])[0]


def undo_payment(db: Session, company_id: int, purchase_id: int) -> dict:
    purchase = _find(db, company_id, purchase_id)
    purchase.paid_on, purchase.payment_method = None, ""
    db.commit()
    return _out(db, [purchase])[0]


# --- Pièce ---
def _file_kind(content: bytes) -> str:
    kind = next((mime for start, mime in _FILE_KINDS if content.startswith(start)), None)
    if kind is None:
        raise HTTPException(status_code=400, detail="Joignez la facture en PDF, en PNG ou en JPEG.")
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(status_code=400, detail="Ce fichier dépasse 25 Mo.")
    return kind


def read_file(db: Session, company_id: int, content: bytes) -> dict:
    """Ce qui a pu être lu sur la facture, pour préremplir la saisie. N'enregistre rien ; une valeur absente vaut None."""
    kind, company = _file_kind(content), db.get(Company, company_id)
    read = read_purchase_invoice(content, kind, company.name, company.siren or "")
    supplier = _recognised(_suppliers(db, company_id), read)
    nature = likely_nature(read["purpose"])
    if supplier is not None:
        last = db.query(PurchaseInvoice).filter(PurchaseInvoice.company_id == company_id, PurchaseInvoice.third_party_id == supplier.id)
        last = last.order_by(PurchaseInvoice.issue_date.desc(), PurchaseInvoice.id.desc()).first()
        nature = last.nature if last else nature
        try:
            _refuse_duplicate(db, company_id, supplier, read["number"] or "")
        except HTTPException as exc:
            read["warnings"].append(exc.detail)
    return {
        "supplier_id": supplier.id if supplier else None,
        "supplier": {"name": read["name"], "siren": read["siren"] or ""} if read["name"] and not supplier else None,
        **{key: read[key] for key in ("number", "issue_date", "due_date", "amount_ht", "tva_rate", "amount_tva", "warnings")}, "nature": nature,
    }


def _recognised(known: List[ThirdParty], read: dict) -> Optional[ThirdParty]:
    """Par SIREN, sinon par un nom écrit seul sur sa ligne, sauf si les deux SIREN se contredisent."""
    if read["siren"]:
        same = next((s for s in known if s.siren == read["siren"]), None)
        if same is not None:
            return same
    names = {_norm(line) for line in (read["name"] or "", *read["lines"])}
    return next((s for s in known if _norm(s.name) in names and not (s.siren and read["siren"])), None)


def link_file(db: Session, company_id: int, purchase_id: int, file: GedDocument) -> None:
    """Rattache à la facture une pièce déjà gardée avec celles du dossier. Sans commit."""
    purchase = _find(db, company_id, purchase_id)
    file.linked_entry_id = purchase.linked_entry_id
    file.status = "COMPTABILISE" if purchase.linked_entry_id else "A_TRAITER"
    purchase.ged_document_id = file.id


def attach_file(db: Session, company_id: int, purchase_id: int, filename: str, content: bytes) -> dict:
    """Garde la facture reçue avec les pièces du dossier, déjà rattachée à son écriture. Elle remplace la précédente."""
    kind = _file_kind(content)
    purchase = _find(db, company_id, purchase_id)
    former = db.get(GedDocument, purchase.ged_document_id) if purchase.ged_document_id else None
    entry = db.get(JournalEntry, purchase.linked_entry_id) if purchase.linked_entry_id else None
    if former is not None and entry is not None and entry.status == "VALIDE":
        raise HTTPException(status_code=409, detail="L'écriture de cette facture est validée : sa pièce ne se remplace plus.")
    year = db.query(FiscalYear).filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= purchase.issue_date, FiscalYear.end_date >= purchase.issue_date).first()
    file = save_ged_document(db, company_id, year.id if year else None, "ANNUEL", "ACHATS", filename, kind, content, run_ocr=False)
    link_file(db, company_id, purchase_id, file)
    db.commit()
    if former is not None:
        delete_ged_document(db, former)
    return _out(db, [purchase])[0]
