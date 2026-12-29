"""
Outils MCP de la version entreprise : une TPE ou PME fait lire et tenir ses ventes et ses achats par son assistant IA.

Mêmes garde-fous que les outils du cabinet (voir tools.py). En plus, aucun outil ne supprime, n'envoie, ni n'émet de facture :
une facture est numérotée, scellée et comptabilisée d'un coup, c'est l'affaire d'une personne.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, ValidationError
from sqlalchemy.orm import Session

from ..actor import set_current_actor
from ..models import CommercialDoc, CrmPipelineStage, CrmTask, ThirdParty
from ..routers.crm_entreprise import ClientIn, ContactIn, DealEditIn, DealIn, ItemIn, PaymentIn, PurchaseIn, QuoteIn
from ..schemas import ApiModel
from ..services import achats
from ..services import crm_entreprise as crm
from ..services import crm_suivi as suivi
from ..services.cii import InvalidInvoice
from ..services.crm_mzc import move_opportunity_stage
from ..services.invoice_lines import read_lines, totals, vat_breakdown
from .security import SCOPE_LECTURE, SCOPE_REVISION, SCOPE_SAISIE, Principal
from .tools import ACTOR_ROLE, READ, WRITE, WRITE_IDEMPOTENT, _audit, _lim, _run

INSTRUCTIONS = """Serveur MCP de ZLCompta, version entreprise : une TPE ou PME y gère elle-même ses clients, ses affaires, ses devis, ses factures et ses achats.
Commencez par lister_dossiers : il n'y a qu'une entreprise, son company_id est demandé par tous les outils ; fiscal_year_id sert aux chiffres comptables.
Montants en euros, dates au format AAAA-MM-JJ.
Règles : avant toute modification, dites à l'utilisateur ce que vous allez enregistrer et attendez son accord ; pour un devis ou un achat, essayez d'abord avec simulation=true.
Rien ne part de ZLCompta : une relance est un texte que l'utilisateur envoie lui-même, et noter un paiement ne paie rien.
Vous n'émettez pas de facture et ne supprimez rien : l'utilisateur le fait dans ZLCompta. Toute action est tracée dans la piste d'audit."""

# Outils du cabinet utiles aussi à une entreprise : ses chiffres, sa TVA, sa trésorerie, et le suivi de ses clients
KEPT_TOOLS = {
    "lister_dossiers", "fiche_dossier", "rechercher_ecritures", "detail_ecriture", "balance_generale", "grand_livre", "etats_financiers", "tva_a_payer",
    "echeances_fiscales", "prevision_tresorerie", "evolution_resultat", "creer_tache_crm", "noter_echange_crm",
}


class LigneDevis(ApiModel):
    description: str = Field(min_length=1, max_length=500, description="Désignation précise du bien ou du service")
    quantite: float = 1.0
    prix_unitaire_ht: float = Field(description="Prix unitaire hors taxes ; négatif pour une remise")
    taux_tva: float = Field(default=20.0, ge=0, lt=100)


def _call(tool: str, scope: str, args: dict, fn: Callable[[Session, Principal], Any]) -> Any:
    """Comme `_run`, avec l'assistant pour auteur de ce que les services inscrivent (historique d'une affaire, relances…)."""

    def signed(db: Session, p: Principal):
        set_current_actor(p.actor_name, ACTOR_ROLE)
        return fn(db, p)

    return _run(tool, scope, args["company_id"], args, signed)


def _read(tool: str, args: dict, fn: Callable[[Session], Any]) -> Any:
    return _call(tool, SCOPE_LECTURE, args, lambda db, _p: fn(db))


def _valid(model, **values):
    """Mêmes contrôles que les écrans. Les valeurs absentes prennent la valeur habituelle du champ."""
    try:
        return model(**_given(**values))
    except ValidationError as exc:
        raise ToolError("Valeur refusée. " + " ; ".join(f"{'.'.join(map(str, e['loc'])) or 'saisie'} : {e['msg']}" for e in exc.errors())) from None


def _checked(model, **values) -> dict:
    return _valid(model, **values).model_dump()


def _given(**values) -> dict:
    return {k: v for k, v in values.items() if v is not None}


class KeptTools:
    """Passe au serveur, parmi les outils du cabinet, les seuls qui servent aussi à une entreprise."""

    def __init__(self, mcp: MCPServer):
        self._mcp = mcp

    def tool(self, **options):
        def register(fn):
            return self._mcp.tool(**options)(fn) if fn.__name__ in KEPT_TOOLS else fn

        return register


def register_business_tools(mcp: MCPServer) -> None:  # noqa: C901 — liste d'outils déclarative

    # ============================ LECTURE ============================

    @mcp.tool(title="Tableau de bord", annotations=READ)
    def tableau_de_bord(company_id: int) -> dict:
        """Où en est l'entreprise : ventes du mois et de l'année, devis en attente, factures à encaisser et en retard, achats à payer et en
        retard, affaires en cours, ventes probables à venir, tâches du jour, meilleurs clients."""
        return _read("tableau_de_bord", locals(), lambda db: suivi.dashboard(db, company_id))

    @mcp.tool(title="Lister les clients", annotations=READ)
    def lister_clients(company_id: int, recherche: str = "") -> dict:
        """Clients de l'entreprise, avec leur client_id. La recherche porte sur le nom, la ville, le SIREN et l'e-mail."""
        return _read("lister_clients", locals(), lambda db: {"clients": crm.list_clients(db, company_id, recherche)})

    @mcp.tool(title="Fiche d'un client", annotations=READ)
    def fiche_client(company_id: int, client_id: int) -> dict:
        """Tout ce qui concerne un client : coordonnées, contacts, affaires, devis et factures, impayés, tâches, demandes, échanges."""
        return _read("fiche_client", locals(), lambda db: suivi.client_file(db, company_id, client_id))

    @mcp.tool(title="Lister le catalogue", annotations=READ)
    def lister_catalogue(company_id: int, seulement_en_vente: bool = True) -> dict:
        """Produits et prestations vendus, avec leur prix hors taxes et leur taux de TVA. À consulter avant d'écrire un devis."""
        return _read("lister_catalogue", locals(), lambda db: {"articles": crm.list_items(db, company_id, seulement_en_vente)})

    @mcp.tool(title="Lister les affaires", annotations=READ)
    def lister_affaires(company_id: int) -> dict:
        """Affaires par étape, avec leurs montants, leur probabilité, leurs devis, et la liste des étapes (stages)."""
        return _read("lister_affaires", locals(), lambda db: crm.deal_board(db, company_id))

    @mcp.tool(title="Lister les devis et factures de vente", annotations=READ)
    def lister_devis_factures(
        company_id: int, type_document: Optional[Literal["DEVIS", "FACTURE", "AVOIR"]] = None, client_id: Optional[int] = None,
        seulement_impayees: bool = False, limite: int = 50,
    ) -> dict:
        """Devis, factures et avoirs remis aux clients, du plus récent au plus ancien. seulement_impayees : factures ni réglées ni annulées."""
        args = locals()

        def fn(db: Session):
            if seulement_impayees:
                docs = [d for d in suivi.unpaid(db, company_id, client_id) if type_document in (None, "FACTURE")]
            else:
                rows = db.query(CommercialDoc).filter(CommercialDoc.company_id == company_id)
                rows = rows.filter(CommercialDoc.doc_type == type_document) if type_document else rows
                rows = rows.filter(CommercialDoc.third_party_id == client_id) if client_id else rows
                docs = rows.order_by(CommercialDoc.issue_date.desc(), CommercialDoc.id.desc()).all()
            names = dict(db.query(ThirdParty.id, ThirdParty.name).filter(ThirdParty.company_id == company_id))
            return {
                "nombre": len(docs),
                "documents": [
                    {
                        "id": d.id, "type": d.doc_type, "numero": d.doc_number, "client_id": d.third_party_id, "client": names.get(d.third_party_id, ""),
                        "date": str(d.issue_date), "echeance": str(d.due_date), "montant_ht": d.amount_ht, "montant_ttc": d.amount_ttc, "statut": d.status,
                        "objet": d.description or "",
                    }
                    for d in docs[: _lim(limite)]
                ],
            }

        return _read("lister_devis_factures", args, fn)

    @mcp.tool(title="Factures à relancer", annotations=READ)
    def factures_a_relancer(company_id: int) -> dict:
        """Factures de vente dont l'échéance est passée, avec le retard et un message de relance déjà rédigé, que l'utilisateur envoie lui-même."""
        return _read("factures_a_relancer", locals(), lambda db: {"factures": suivi.list_reminders(db, company_id)})

    @mcp.tool(title="Agenda", annotations=READ)
    def agenda(company_id: int, debut: date, fin: date) -> dict:
        """Tâches, rendez-vous, fins de validité des devis, factures à encaisser et achats à payer sur une période d'un an au plus."""
        args = locals()

        def fn(db: Session):
            if not debut <= fin <= debut + timedelta(days=366):
                raise ToolError("Choisissez une période d'un an au plus.")
            return {"evenements": suivi.agenda(db, company_id, debut, fin)}

        return _read("agenda", args, fn)

    @mcp.tool(title="Lister les factures d'achat", annotations=READ)
    def lister_achats(company_id: int, statut: Optional[Literal["A_PAYER", "EN_RETARD", "PAYEE"]] = None, recherche: str = "") -> dict:
        """Factures des fournisseurs, avec les totaux à payer, en retard et payés dans l'année. A_PAYER comprend les retards."""
        return _read("lister_achats", locals(), lambda db: achats.list_purchases(db, company_id, statut or "", recherche))

    @mcp.tool(title="Lister les fournisseurs", annotations=READ)
    def lister_fournisseurs(company_id: int) -> dict:
        """Fournisseurs, leur fournisseur_id (id), leur délai de paiement et ce qui leur reste dû."""
        return _read("lister_fournisseurs", locals(), lambda db: {"fournisseurs": achats.list_suppliers(db, company_id)})

    # ============================ SUIVI ============================

    @mcp.tool(title="Noter une relance", annotations=WRITE)
    def noter_relance(company_id: int, facture_id: int, message: str) -> dict:
        """Note que l'utilisateur a relancé son client pour une facture en retard, avec le texte envoyé. N'envoie rien."""
        args = locals()

        def fn(db: Session, p: Principal):
            if not message.strip():
                raise ToolError("Le message de la relance est vide.")
            done = suivi.note_reminder(db, company_id, facture_id, message.strip()[:5000])
            return {**done, "audit_hash": _audit(db, p, company_id, "MCP_RELANCE", f"facture-{facture_id}", done)}

        return _call("noter_relance", SCOPE_REVISION, args, fn)

    @mcp.tool(title="Terminer une tâche", annotations=WRITE_IDEMPOTENT)
    def terminer_tache(company_id: int, tache_id: int) -> dict:
        """Marque une tâche de l'agenda comme faite."""
        args = locals()

        def fn(db: Session, p: Principal):
            task = db.query(CrmTask).filter(CrmTask.id == tache_id, CrmTask.company_id == company_id).first()
            if task is None:
                raise ToolError(f"Tâche {tache_id} introuvable.")
            task.fait = True
            return {"tache_id": task.id, "titre": task.titre, "fait": True, "audit_hash": _audit(db, p, company_id, "MCP_TACHE_FAITE", f"tache-{task.id}", {"titre": task.titre})}

        return _call("terminer_tache", SCOPE_REVISION, args, fn)

    # ============================ VENTES ============================

    @mcp.tool(title="Créer ou corriger un client", annotations=WRITE)
    def enregistrer_client(
        company_id: int, client_id: Optional[int] = None, nom: Optional[str] = None, siren: Optional[str] = None, adresse: Optional[str] = None,
        code_postal: Optional[str] = None, ville: Optional[str] = None, email: Optional[str] = None, telephone: Optional[str] = None,
        delai_paiement_jours: Optional[int] = None, notes: Optional[str] = None,
    ) -> dict:
        """Sans client_id, crée un client (nom obligatoire ; cherchez-le d'abord avec lister_clients). Avec client_id, change seulement les
        champs donnés. Le SIREN et l'adresse complète sont nécessaires pour facturer un professionnel."""
        args = locals()

        def fn(db: Session, p: Principal):
            given = _given(
                name=nom, siren=siren, address=adresse, postal_code=code_postal, city=ville, email=email, phone=telephone,
                payment_terms_days=delai_paiement_jours, notes=notes,
            )
            if client_id is None:
                party = crm.create_client(db, company_id, _checked(ClientIn, **given))
            else:
                known = crm.client_out(crm.find_client(db, company_id, client_id))
                party = crm.update_client(db, company_id, client_id, _checked(ClientIn, **{**{k: known[k] for k in crm.CLIENT_FIELDS}, **given}))
            out = crm.client_out(party)
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_CLIENT", party.code_aux, {"client_id": party.id, "champs": sorted(given)})}

        return _call("enregistrer_client", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Ajouter un contact chez un client", annotations=WRITE)
    def enregistrer_contact(company_id: int, client_id: int, nom: str, fonction: str = "", email: str = "", telephone: str = "", principal: bool = False) -> dict:
        """Ajoute un interlocuteur chez un client. principal=true en fait le contact principal, à la place du précédent."""
        args = locals()

        def fn(db: Session, p: Principal):
            out = crm.save_contact(db, company_id, client_id, _checked(ContactIn, name=nom, role=fonction, email=email, phone=telephone, main=principal))
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_CONTACT", f"client-{client_id}", {"contact_id": out["id"]})}

        return _call("enregistrer_contact", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Créer ou corriger un article du catalogue", annotations=WRITE)
    def enregistrer_article(
        company_id: int, article_id: Optional[int] = None, designation: Optional[str] = None, prix_ht: Optional[float] = None, taux_tva: Optional[float] = None,
        reference: Optional[str] = None, unite: Optional[str] = None, en_vente: Optional[bool] = None,
    ) -> dict:
        """Sans article_id, ajoute un produit ou une prestation (désignation et prix obligatoires). Avec article_id, change seulement les
        champs donnés. Les devis et factures déjà faits gardent leur prix."""
        args = locals()

        def fn(db: Session, p: Principal):
            given = _given(designation=designation, price_ht=prix_ht, tva_rate=taux_tva, reference=reference, unit=unite, active=en_vente)
            known = {} if article_id is None else next((i for i in crm.list_items(db, company_id) if i["id"] == article_id), None)
            if known is None:
                raise ToolError(f"Article {article_id} introuvable.")
            out = crm.save_item(db, company_id, _checked(ItemIn, **{k: v for k, v in {**known, **given}.items() if k != "id"}), article_id)
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_ARTICLE", f"article-{out['id']}", {"champs": given})}

        return _call("enregistrer_article", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Créer une affaire", annotations=WRITE)
    def creer_affaire(
        company_id: int, titre: str, client_id: Optional[int] = None, nouveau_client: Optional[str] = None, contact: Optional[str] = None,
        email: Optional[str] = None, telephone: Optional[str] = None, montant_ht: float = 0, decision_attendue_le: Optional[date] = None,
    ) -> dict:
        """Ouvre une affaire pour un client existant (client_id) ou pour un nouveau contact (nouveau_client et ses coordonnées)."""
        args = locals()

        def fn(db: Session, p: Principal):
            prospect = _given(name=nouveau_client, contact=contact, email=email, phone=telephone) if nouveau_client else None
            fields = _checked(DealIn, title=titre, amount_ht=montant_ht, expected_on=decision_attendue_le, client_id=client_id, prospect=prospect)
            deal_id = crm.create_deal(db, company_id, **fields)
            return {"id": deal_id, "titre": fields["title"], "audit_hash": _audit(db, p, company_id, "MCP_AFFAIRE", f"affaire-{deal_id}", {"titre": fields["title"], "montant_ht": montant_ht})}

        return _call("creer_affaire", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Modifier une affaire", annotations=WRITE_IDEMPOTENT)
    def modifier_affaire(
        company_id: int, affaire_id: int, titre: Optional[str] = None, montant_ht: Optional[float] = None, decision_attendue_le: Optional[date] = None,
        etape_id: Optional[int] = None,
    ) -> dict:
        """Change les champs donnés d'une affaire en cours, ou son étape (etape_id vient de lister_affaires). Une affaire se gagne ou se perd par la
        réponse du client à son devis : repondre_devis."""
        args = locals()

        def fn(db: Session, p: Principal):
            board = crm.deal_board(db, company_id)
            here, deal = next(((c["stage"], d) for c in board["columns"] for d in c["deals"] if d["id"] == affaire_id), (None, None))
            if deal is None:
                raise ToolError(f"Affaire {affaire_id} introuvable.")
            stage = db.query(CrmPipelineStage).filter(CrmPipelineStage.id == etape_id, CrmPipelineStage.company_id == company_id).first() if etape_id else None
            if etape_id and stage is None:
                raise ToolError(f"Étape {etape_id} introuvable (voir lister_affaires).")
            if stage is not None and (stage.nature != "en_cours" or here["nature"] != "en_cours"):
                raise ToolError("Une affaire se gagne ou se perd par la réponse du client à son devis : utilisez repondre_devis.")
            merged = {**{k: deal[k] for k in ("title", "amount_ht", "expected_on")}, **_given(title=titre, amount_ht=montant_ht, expected_on=decision_attendue_le)}
            fields = _checked(DealEditIn, **merged)
            crm.update_deal(db, company_id, affaire_id, **fields)
            if stage is not None and stage.id != deal["stage_id"]:
                move_opportunity_stage(db, company_id, affaire_id, stage.id, actor=p.actor_name[:150])
            return {"id": affaire_id, "titre": fields["title"], "etape": stage.nom if stage else here["nom"],
                    "audit_hash": _audit(db, p, company_id, "MCP_AFFAIRE", f"affaire-{affaire_id}", {k: v for k, v in args.items() if v is not None})}

        return _call("modifier_affaire", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Créer un devis", annotations=WRITE)
    def creer_devis(
        company_id: int, affaire_id: int, lignes: list[LigneDevis], objet: str = "", validite_jours: int = 30, simulation: bool = False,
    ) -> dict:
        """Établit le devis d'une affaire et lui donne un numéro. simulation=true calcule les totaux sans rien enregistrer. L'utilisateur
        imprime et envoie le devis lui-même, depuis ZLCompta."""
        args = {**locals(), "lignes": [l.model_dump() for l in lignes]}

        def fn(db: Session, p: Principal):
            rows = [{"description": l.description, "quantity": l.quantite, "unit_price": l.prix_unitaire_ht, "tva_rate": l.taux_tva} for l in lignes]
            quote = _valid(QuoteIn, lines=rows, subject=objet, validity_days=validite_jours)
            if simulation:
                try:
                    ht, tva, ttc = totals(vat_breakdown(read_lines(quote.lines)))
                except InvalidInvoice as exc:
                    raise ToolError(str(exc)) from None
                return {"simulation": True, "montant_ht": ht, "montant_tva": tva, "montant_ttc": ttc, "message": "Rien n'est enregistré."}
            out = crm.quote_deal(db, company_id, affaire_id, lines=quote.lines, issue_date=None, validity_days=validite_jours, subject=objet)
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_DEVIS", out["doc_number"], {"affaire_id": affaire_id, "montant_ttc": out["amount_ttc"]})}

        return _call("creer_devis", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Noter la réponse à un devis", annotations=WRITE)
    def repondre_devis(company_id: int, devis_id: int, accepte: bool, motif: str = "") -> dict:
        """Note la réponse du client à un devis. Accepté, l'affaire est gagnée ; refusé, elle est perdue si aucun autre devis n'attend.
        N'émet pas la facture : l'utilisateur le fait dans ZLCompta."""
        args = locals()

        def fn(db: Session, p: Principal):
            out = crm.decide_quote(db, company_id, devis_id, accepte, motif.strip()[:250])
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_REPONSE_DEVIS", out["doc_number"], {"accepte": accepte, "motif": motif[:250]})}

        return _call("repondre_devis", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Noter une facture de vente comme réglée", annotations=WRITE)
    def noter_facture_payee(company_id: int, facture_id: int) -> dict:
        """Note qu'un client a réglé sa facture. Ne passe aucune écriture : le règlement se comptabilise avec le relevé bancaire."""
        args = locals()

        def fn(db: Session, p: Principal):
            out = suivi.mark_paid(db, company_id, facture_id)
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_FACTURE_REGLEE", out["doc_number"], {"facture_id": facture_id})}

        return _call("noter_facture_payee", SCOPE_SAISIE, args, fn)

    # ============================ ACHATS ============================

    @mcp.tool(title="Enregistrer une facture d'achat", annotations=WRITE)
    def enregistrer_achat(
        company_id: int, numero: str, date_facture: date, montant_ht: float, nature: Literal[tuple(achats.NATURES)],
        fournisseur_id: Optional[int] = None, nouveau_fournisseur: Optional[str] = None, siren_fournisseur: Optional[str] = None,
        echeance: Optional[date] = None, taux_tva: float = 20.0, montant_tva: Optional[float] = None, note: str = "", simulation: bool = False,
    ) -> dict:
        """Enregistre la facture d'un fournisseur, à payer, avec son écriture en brouillard que le comptable validera. Donnez fournisseur_id
        (lister_fournisseurs) ou nouveau_fournisseur. montant_tva : celle écrite sur la facture, si elle diffère du taux. Sans échéance, le délai du
        fournisseur s'applique. simulation=true contrôle tout sans rien enregistrer."""
        args = locals()

        def fn(db: Session, p: Principal):
            supplier = _given(name=nouveau_fournisseur, siren=siren_fournisseur) if nouveau_fournisseur else None
            fields = _checked(
                PurchaseIn, supplier_id=fournisseur_id, supplier=supplier, number=numero, issue_date=date_facture, due_date=echeance, amount_ht=montant_ht,
                tva_rate=taux_tva, amount_tva=montant_tva, nature=nature, description=note,
            )
            out = achats.create_purchase(db, company_id, fields, commit=not simulation)
            if simulation:
                db.rollback()
                return {**{k: v for k, v in out.items() if k not in ("id", "supplier_id")}, "simulation": True, "message": "Rien n'est enregistré."}
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_ACHAT", out["number"], {"achat_id": out["id"], "fournisseur": out["supplier"], "montant_ttc": out["amount_ttc"]})}

        return _call("enregistrer_achat", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Noter le paiement d'un achat", annotations=WRITE)
    def noter_paiement_achat(company_id: int, achat_id: int, date_paiement: date, moyen: Literal[achats.METHODS] = "VIREMENT") -> dict:
        """Note qu'une facture d'achat a été payée. Ne paie rien et ne passe aucune écriture : le règlement se comptabilise avec le relevé."""
        args = locals()

        def fn(db: Session, p: Principal):
            fields = _checked(PaymentIn, paid_on=date_paiement, method=moyen)
            out = achats.pay_purchase(db, company_id, achat_id, **fields)
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_PAIEMENT_ACHAT", out["number"], {"achat_id": achat_id, "le": str(date_paiement), "moyen": moyen})}

        return _call("noter_paiement_achat", SCOPE_SAISIE, args, fn)

    @mcp.tool(title="Annuler le paiement noté d'un achat", annotations=WRITE_IDEMPOTENT)
    def annuler_paiement_achat(company_id: int, achat_id: int) -> dict:
        """Remet une facture d'achat à payer, quand son paiement a été noté par erreur."""
        args = locals()

        def fn(db: Session, p: Principal):
            out = achats.undo_payment(db, company_id, achat_id)
            return {**out, "audit_hash": _audit(db, p, company_id, "MCP_PAIEMENT_ACHAT_ANNULE", out["number"], {"achat_id": achat_id})}

        return _call("annuler_paiement_achat", SCOPE_SAISIE, args, fn)


def register_business_prompts(mcp: MCPServer) -> None:
    @mcp.prompt(title="Faire le point de la semaine")
    def point_de_la_semaine(company_id: int) -> str:
        """Ce qui rentre, ce qui sort et ce qu'il faut relancer."""
        return (
            f"Fais le point de la semaine de mon entreprise (company_id {company_id}) dans ZLCompta.\n"
            "1. Lis tableau_de_bord, factures_a_relancer, lister_achats (A_PAYER) et agenda pour les sept prochains jours.\n"
            "2. Dis-moi en quelques lignes ce que je dois encaisser, ce que je dois payer, et ce qui est en retard.\n"
            "3. Propose au plus trois actions, par ordre d'importance. N'enregistre rien sans mon accord."
        )
