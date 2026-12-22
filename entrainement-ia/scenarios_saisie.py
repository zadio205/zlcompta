"""
Moteur de scénarios comptables (PCG 2025, comptes à 6 chiffres du plan ZLCompta).

Chaque scénario produit un document ou une demande en français, l'écriture attendue (toujours
équilibrée, vérifiée par `assert`) et une courte justification des règles appliquées.
Les règles retenues sont volontairement celles dont l'application est certaine ; les cas
d'interprétation (prorata de déduction, régimes particuliers) sont laissés de côté.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Optional


def d2(x) -> float:
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def eur(x: float) -> str:
    """1234.5 -> '1 234,50 €' (format français)."""
    s = f"{abs(x):,.2f}".replace(",", " ").replace(".", ",")
    return f"-{s} €" if x < 0 else f"{s} €"


def num_fr(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def taux_fr(t: float) -> str:
    return (f"{t:g}".replace(".", ",")) + " %"


@dataclass
class Ligne:
    account_num: str
    line_label: str
    debit: float = 0.0
    credit: float = 0.0

    def as_dict(self) -> dict:
        return {"account_num": self.account_num, "line_label": self.line_label, "debit": d2(self.debit), "credit": d2(self.credit)}


@dataclass
class Scenario:
    kind: str
    doc: str  # texte du document / de la demande
    journal: str
    date: str
    piece: str
    label: str
    lignes: List[Ligne]
    explications: List[str] = field(default_factory=list)
    refus: Optional[str] = None  # si renseigné : aucune écriture, réponse de refus / question
    question: Optional[str] = None

    def lines(self) -> List[dict]:
        return [l.as_dict() for l in self.lignes]

    def check(self) -> "Scenario":
        if self.refus or self.question:
            return self
        td = d2(sum(l.debit for l in self.lignes))
        tc = d2(sum(l.credit for l in self.lignes))
        assert abs(td - tc) < 0.005, (self.kind, td, tc, self.doc)
        for l in self.lignes:
            assert (l.debit > 0) != (l.credit > 0), (self.kind, l)
            assert len(l.account_num) == 6 and l.account_num.isdigit(), l.account_num
        return self


# ------------------------------------------------------------------------------
# Référentiels
# ------------------------------------------------------------------------------

PREFIXES = ["SARL", "SAS", "EURL", "SASU", "SA", "SCOP", "SNC"]
NOMS = [
    "Bureau Plus", "Récif Fournitures", "Atelier du Lagon", "Vanille Conseil", "Horizon Transports", "Papeterie Centrale",
    "Batisud", "Électro Sud", "Ozone Digital", "Pixel & Co", "Les Jardins de Marie", "Imprimerie Moderne", "Garage du Port",
    "Ti Kaz Rénov", "Alpes Matériaux", "Nord Logistique", "Cabinet Duval Avocats", "Cyclone Informatique", "Boulangerie Lemoine",
    "Mobilier Pro", "Saveurs Créoles", "Littoral Assurances", "Véga Télécom", "Clean Services", "Graphik Studio", "Sécuri Alarme",
    "Hôtel des Flamboyants", "Restaurant Le Galion", "Métal Concept", "Agence Azur Pub", "Domaine des Tilleuls", "Fibre Plus",
    "Open Cloud Services", "Énergie Verte Distribution", "Transports Maillot", "Comptoir de l'Outillage", "Brasserie du Marché",
    "Formation Expertise", "Archi Lumière", "Pharmacie du Centre", "Studio Kréol", "Boucherie Martin", "Menuiserie Hoarau",
]
CLIENTS = [
    "SAS Frangipane Santé", "SARL Tamarin Studio", "Mairie de Saint-Paul", "SAS Bleu Océan", "EURL Kaz Design", "SA Grands Travaux",
    "SARL Les Délices", "Association Sport Pour Tous", "SAS Medicare", "M. Jean Payet", "Mme Sophie Lebon", "SARL Volcan Tours",
    "SAS Nova Industrie", "SCI Les Palmiers", "SARL Boutik Péi", "SAS Datalyse", "EURL Coiffure Élégance", "SAS Agro Réunion",
]
VILLES_METRO = ["Lyon", "Paris", "Marseille", "Toulouse", "Nantes", "Bordeaux", "Lille", "Grenoble", "Rennes", "Montpellier"]
VILLES_DOM = ["Saint-Denis (La Réunion)", "Saint-Pierre (La Réunion)", "Fort-de-France (Martinique)", "Pointe-à-Pitre (Guadeloupe)"]

# (libellé document, compte, libellé compte, taux métropole, taux DOM, nature)
CHARGES = [
    ("fournitures de bureau", "606400", "Fournitures administratives", 20.0, 8.5, "bien"),
    ("ramettes de papier et cartouches d'encre", "606400", "Fournitures administratives", 20.0, 8.5, "bien"),
    ("petit outillage", "606300", "Fournitures d'entretien et de petit équipement", 20.0, 8.5, "bien"),
    ("produits d'entretien", "606300", "Fournitures d'entretien et de petit équipement", 20.0, 8.5, "bien"),
    ("consommation d'électricité", "606100", "Fournitures non stockables (énergie)", 20.0, 8.5, "bien"),
    ("honoraires d'expertise comptable", "622600", "Honoraires", 20.0, 8.5, "service"),
    ("honoraires d'avocat", "622600", "Honoraires", 20.0, 8.5, "service"),
    ("campagne publicitaire", "623000", "Publicité, publications, relations publiques", 20.0, 8.5, "service"),
    ("impression de flyers", "623000", "Publicité, publications, relations publiques", 20.0, 8.5, "service"),
    ("frais de transport sur achats", "624100", "Transports sur achats", 20.0, 8.5, "service"),
    ("abonnement internet et téléphonie", "626000", "Frais postaux et de télécommunications", 20.0, 8.5, "service"),
    ("abonnement logiciel en ligne", "626000", "Frais postaux, télécommunications & Cloud SaaS", 20.0, 8.5, "service"),
    ("loyer des locaux professionnels (TVA sur option)", "613200", "Locations immobilières", 20.0, 8.5, "service"),
    ("location de matériel", "613500", "Locations mobilières", 20.0, 8.5, "service"),
    ("contrat de maintenance informatique", "615600", "Maintenance", 20.0, 8.5, "service"),
    ("entretien et réparation des locaux", "615200", "Entretien et réparations sur biens immobiliers", 20.0, 8.5, "service"),
    ("achat de marchandises destinées à la revente", "607000", "Achats de marchandises", 20.0, 8.5, "bien"),
    ("achat de matières premières", "601000", "Achats stockés - Matières premières", 20.0, 8.5, "bien"),
    ("sous-traitance de prestations", "611000", "Sous-traitance générale", 20.0, 8.5, "service"),
    ("formation professionnelle du personnel", "618500", "Frais de colloques, séminaires, conférences", 20.0, 8.5, "service"),
    ("nettoyage des bureaux", "628100", "Prestations diverses", 20.0, 8.5, "service"),
    ("repas d'affaires avec des clients au restaurant", "625700", "Réceptions", 10.0, 8.5, "service"),
]
IMMOS = [
    ("ordinateur portable", "218300", "Matériel de bureau et matériel informatique", 3),
    ("serveur informatique", "218300", "Matériel de bureau et matériel informatique", 4),
    ("imprimante multifonction professionnelle", "218300", "Matériel de bureau et matériel informatique", 3),
    ("mobilier de bureau", "218400", "Mobilier", 10),
    ("machine-outil", "215400", "Matériel industriel", 8),
    ("logiciel de gestion (licence perpétuelle)", "205000", "Concessions, brevets, licences, logiciels", 3),
    ("véhicule utilitaire", "218200", "Matériel de transport", 5),
]
PRODUITS = [
    ("prestation de conseil", "706000", "Prestations de services", 20.0, 8.5),
    ("maintenance informatique mensuelle", "706000", "Prestations de services", 20.0, 8.5),
    ("développement d'un site internet", "706000", "Prestations de services", 20.0, 8.5),
    ("formation", "706000", "Prestations de services", 20.0, 8.5),
    ("vente de marchandises", "707000", "Ventes de marchandises", 20.0, 8.5),
    ("vente de produits finis", "701000", "Ventes de produits finis", 20.0, 8.5),
    ("travaux de rénovation énergétique dans un logement de plus de 2 ans", "706000", "Prestations de services", 5.5, 2.1),
    ("travaux d'amélioration dans un logement de plus de 2 ans", "706000", "Prestations de services", 10.0, 2.1),
    ("vente de livres", "707000", "Ventes de marchandises", 5.5, 2.1),
]


class Generateur:
    def __init__(self, seed: int, annee: int = 2026, debut: Optional[date] = None, fin: Optional[date] = None, dom: Optional[bool] = None):
        self.r = random.Random(seed)
        self.dom_mode = dom  # None : tirage aléatoire ; True/False : dossier situé (ou non) dans un DOM
        self.annee = annee
        self.debut = debut or date(annee, 1, 1)
        self.fin = fin or date(annee, 12, 31)
        self._num = self.r.randint(100, 9000)

    # --- utilitaires --------------------------------------------------------
    def date(self) -> date:
        span = (self.fin - self.debut).days
        return self.debut + timedelta(days=self.r.randint(0, max(span, 0)))

    def montant(self, lo: float, hi: float) -> float:
        # répartition log-uniforme : beaucoup de petites factures, quelques grosses
        import math

        v = math.exp(self.r.uniform(math.log(lo), math.log(hi)))
        if self.r.random() < 0.25:
            v = round(v / 10) * 10
        return d2(v)

    def fournisseur(self) -> str:
        return f"{self.r.choice(PREFIXES)} {self.r.choice(NOMS)}"

    def client(self) -> str:
        return self.r.choice(CLIENTS)

    def num_piece(self, prefix: str) -> str:
        self._num += self.r.randint(1, 37)
        style = self.r.random()
        if style < 0.4:
            return f"{prefix}-{self.annee}-{self._num:04d}"
        if style < 0.7:
            return f"{prefix}{self._num:05d}"
        return f"{self._num}"

    def dom(self) -> bool:
        if self.dom_mode is not None:
            return self.dom_mode
        return self.r.random() < 0.18

    def tva(self, ht: float, taux: float) -> float:
        return d2(ht * taux / 100.0)

    def date_fr(self, d: date) -> str:
        if self.r.random() < 0.5:
            return d.isoformat()
        return d.strftime("%d/%m/%Y")

    # --- présentation des documents -----------------------------------------
    def doc_facture_achat(self, fourn: str, ville: str, num: str, dt: date, lignes_doc: List[tuple], echeance: Optional[date] = None) -> str:
        """lignes_doc : [(désignation, ht, taux)]"""
        tot_ht = d2(sum(l[1] for l in lignes_doc))
        tot_tva = d2(sum(self.tva(l[1], l[2]) for l in lignes_doc))
        ttc = d2(tot_ht + tot_tva)
        style = self.r.random()
        if style < 0.45:
            parts = [f"Facture fournisseur {num} du {self.date_fr(dt)} de {fourn} ({ville}) :"]
            for des, ht, t in lignes_doc:
                parts.append(f"{des} {num_fr(ht)} € HT (TVA {taux_fr(t)})")
            txt = " ".join(parts[:1]) + " " + " ; ".join(parts[1:]) + f". Total HT {num_fr(tot_ht)} €, TVA {num_fr(tot_tva)} €, TTC {num_fr(ttc)} €."
        elif style < 0.8:
            rows = "\n".join(f"{des} | {num_fr(ht)} | {taux_fr(t)} | {num_fr(self.tva(ht, t))}" for des, ht, t in lignes_doc)
            txt = (
                f"{fourn.upper()}\n{ville}\nFACTURE N° {num}\nDate : {self.date_fr(dt)}"
                + (f"\nÉchéance : {self.date_fr(echeance)}" if echeance else "")
                + f"\nDésignation | Montant HT | Taux TVA | TVA\n{rows}\nTotal HT : {num_fr(tot_ht)} €\nTotal TVA : {num_fr(tot_tva)} €\nNet à payer TTC : {num_fr(ttc)} €"
            )
        else:
            des = ", ".join(l[0] for l in lignes_doc)
            txt = f"Reçu la facture {num} de {fourn} datée du {self.date_fr(dt)} pour {des} : {num_fr(tot_ht)} € HT + {num_fr(tot_tva)} € de TVA = {num_fr(ttc)} € TTC."
        return txt

    # ------------------------------------------------------------------------
    # Scénarios
    # ------------------------------------------------------------------------
    def achat_charge(self) -> Scenario:
        dom = self.dom()
        ville = self.r.choice(VILLES_DOM if dom else VILLES_METRO)
        fourn, dt, num = self.fournisseur(), self.date(), self.num_piece(self.r.choice(["F", "FA", "FAC", "INV"]))
        n = 1 if self.r.random() < 0.7 else self.r.randint(2, 3)
        choix = self.r.sample(CHARGES, n)
        lignes_doc, lignes = [], []
        for des, acc, acc_lab, t_m, t_d, _nat in choix:
            t = t_d if dom else t_m
            ht = self.montant(15, 4800)
            lignes_doc.append((des, ht, t))
        # regroupe par compte et par taux
        tva_tot = 0.0
        for (des, acc, acc_lab, *_r), (_d, ht, t) in zip(choix, lignes_doc):
            lignes.append(Ligne(acc, f"{fourn} - {des}", debit=ht))
            tva_tot += self.tva(ht, t)
        tva_tot = d2(tva_tot)
        ttc = d2(sum(l[1] for l in lignes_doc) + tva_tot)
        lignes.append(Ligne("445660", "TVA déductible", debit=tva_tot))
        lignes.append(Ligne("401000", f"Fournisseur {fourn}", credit=ttc))
        expl = ["Charges au débit pour leur montant HT, TVA déductible en 445660, dette fournisseur TTC en 401000."]
        if dom:
            expl.append("Taux de TVA des DOM (La Réunion, Martinique, Guadeloupe) : 8,5 % normal, 2,1 % réduit.")
        if any(c[1] == "625700" for c in choix):
            expl.append("Repas d'affaires engagés dans l'intérêt de l'entreprise : TVA à 10 % déductible.")
        return Scenario(
            "achat_charge", self.doc_facture_achat(fourn, ville, num, dt, lignes_doc, dt + timedelta(days=30)),
            "AC", dt.isoformat(), num, f"Facture {num} {fourn}", lignes, expl,
        ).check()

    def achat_sans_tva(self) -> Scenario:
        dt, num = self.date(), self.num_piece("AV")
        cas = self.r.choice([
            ("prime d'assurance multirisque professionnelle", "616000", "Primes d'assurances", "Les primes d'assurance sont exonérées de TVA : charge pour le montant total."),
            ("cotisation annuelle à l'ordre professionnel", "628100", "Cotisations", "Cotisation non soumise à TVA : charge pour le montant total."),
            ("frais de tenue de compte et commissions bancaires", "627000", "Services bancaires et assimilés", "Services bancaires exonérés de TVA : charge pour le montant total."),
        ])
        fourn = self.r.choice(["Littoral Assurances", "Mutuelle des Pros", "Ordre régional", "Banque Régionale"])
        mt = self.montant(25, 3200)
        doc = f"Avis d'échéance {num} du {self.date_fr(dt)} de {fourn} : {cas[0]}, montant {num_fr(mt)} € (non soumis à TVA)."
        lignes = [Ligne(cas[1], f"{fourn} - {cas[0]}", debit=mt), Ligne("401000", f"Fournisseur {fourn}", credit=mt)]
        return Scenario("achat_sans_tva", doc, "AC", dt.isoformat(), num, f"{cas[0].capitalize()} {fourn}", lignes, [cas[3]]).check()

    def achat_tva_non_recuperable(self) -> Scenario:
        dt, num = self.date(), self.num_piece("F")
        cas = self.r.choice(["hotel", "transport", "cadeau_plus", "cadeau_moins", "carburant_vp", "carburant_vu"])
        if cas == "hotel":
            fourn, des, acc, t = self.r.choice(["Hôtel des Flamboyants", "Hôtel Le Central"]), "nuitées d'hôtel d'un salarié en déplacement", "625600", 10.0
            ht = self.montant(70, 900)
            tva = self.tva(ht, t)
            ttc = d2(ht + tva)
            lignes = [Ligne(acc, f"{fourn} - hébergement salarié", debit=ttc), Ligne("401000", f"Fournisseur {fourn}", credit=ttc)]
            expl = ["La TVA sur le logement des dirigeants et salariés n'est pas déductible (CGI, ann. II, art. 206) : charge pour le montant TTC."]
        elif cas == "transport":
            fourn, des, acc, t = self.r.choice(["SNCF Voyageurs", "Air Austral", "Compagnie Aérienne Sud"]), "billets de transport pour un déplacement professionnel", "625100", 10.0
            ht = self.montant(40, 1500)
            tva = self.tva(ht, t)
            ttc = d2(ht + tva)
            lignes = [Ligne(acc, f"{fourn} - transport de personnes", debit=ttc), Ligne("401000", f"Fournisseur {fourn}", credit=ttc)]
            expl = ["La TVA sur le transport de personnes n'est pas déductible : charge pour le montant TTC."]
        elif cas in ("cadeau_plus", "cadeau_moins"):
            fourn, acc, t = self.r.choice(["Saveurs Créoles", "Domaine des Tilleuls", "Comptoir Gourmand"]), "623400", 20.0
            nb = self.r.randint(5, 40)
            unit_ttc = d2(self.r.uniform(25, 68) if cas == "cadeau_moins" else self.r.uniform(80, 180))
            unit_ht = d2(unit_ttc / 1.2)
            ht = d2(unit_ht * nb)
            tva = self.tva(ht, t)
            ttc = d2(ht + tva)
            des = f"{nb} coffrets cadeaux pour des clients ({num_fr(d2(unit_ht * 1.2))} € TTC l'unité, un coffret par client)"
            if cas == "cadeau_moins":
                lignes = [Ligne(acc, f"{fourn} - cadeaux clientèle", debit=ht), Ligne("445660", "TVA déductible", debit=tva), Ligne("401000", f"Fournisseur {fourn}", credit=ttc)]
                expl = ["Cadeaux de faible valeur (≤ 73 € TTC par bénéficiaire et par an) : TVA déductible."]
            else:
                lignes = [Ligne(acc, f"{fourn} - cadeaux clientèle", debit=ttc), Ligne("401000", f"Fournisseur {fourn}", credit=ttc)]
                expl = ["Cadeaux d'une valeur supérieure à 73 € TTC par bénéficiaire et par an : TVA non déductible, charge TTC."]
            doc = self.doc_facture_achat(fourn, self.r.choice(VILLES_METRO), num, dt, [(des, ht, t)])
            return Scenario("achat_tva_nr", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn} cadeaux", lignes, expl).check()
        else:
            fourn, acc, t = self.r.choice(["Station Total Énergie", "Carburants du Port", "Station Sud Carburants"]), "606100", 20.0
            ht = self.montant(40, 400)
            tva = self.tva(ht, t)
            ttc = d2(ht + tva)
            if cas == "carburant_vp":
                ded = d2(tva * 0.8)
                des = "gazole pour le véhicule de tourisme de l'entreprise"
                lignes = [Ligne(acc, f"{fourn} - carburant VP", debit=d2(ttc - ded)), Ligne("445660", "TVA déductible (80 %)", debit=ded), Ligne("401000", f"Fournisseur {fourn}", credit=ttc)]
                expl = ["Carburant (gazole ou essence) d'un véhicule de tourisme : TVA déductible à 80 %, les 20 % restants alourdissent la charge."]
            else:
                des = "gazole pour le véhicule utilitaire de l'entreprise"
                lignes = [Ligne(acc, f"{fourn} - carburant VU", debit=ht), Ligne("445660", "TVA déductible", debit=tva), Ligne("401000", f"Fournisseur {fourn}", credit=ttc)]
                expl = ["Carburant d'un véhicule utilitaire : TVA déductible à 100 %."]
            doc = self.doc_facture_achat(fourn, self.r.choice(VILLES_METRO), num, dt, [(des, ht, t)])
            return Scenario("achat_tva_nr", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn} carburant", lignes, expl).check()
        doc = self.doc_facture_achat(fourn, self.r.choice(VILLES_METRO), num, dt, [(des, ht, t)])
        return Scenario("achat_tva_nr", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn}", lignes, expl).check()

    def achat_immobilisation(self) -> Scenario:
        dom = self.dom()
        dt, num, fourn = self.date(), self.num_piece("F"), self.fournisseur()
        cas = self.r.random()
        if cas < 0.15:  # véhicule de tourisme : TVA non récupérable
            ht = self.montant(14000, 42000)
            t = 8.5 if dom else 20.0
            tva = self.tva(ht, t)
            ttc = d2(ht + tva)
            doc = self.doc_facture_achat(fourn, self.r.choice(VILLES_DOM if dom else VILLES_METRO), num, dt, [("véhicule de tourisme (voiture particulière)", ht, t)])
            lignes = [Ligne("218200", "Véhicule de tourisme", debit=ttc), Ligne("404000", f"Fournisseur d'immobilisations {fourn}", credit=ttc)]
            expl = ["Véhicule de tourisme : TVA non déductible, immobilisé pour son coût TTC en 218200.", "Dette envers un fournisseur d'immobilisations : compte 404000."]
            return Scenario("immo_vp", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn} véhicule de tourisme", lignes, expl).check()
        if cas < 0.27:  # petit matériel < 500 € HT : charge (tolérance)
            ht = d2(self.r.uniform(25, 480))
            t = 8.5 if dom else 20.0
            tva = self.tva(ht, t)
            item = self.r.choice(["souris et clavier sans fil", "écran d'ordinateur", "petit mobilier de rangement", "perceuse sans fil", "disque dur externe"])
            doc = self.doc_facture_achat(fourn, self.r.choice(VILLES_DOM if dom else VILLES_METRO), num, dt, [(item, ht, t)])
            lignes = [Ligne("606300", f"{fourn} - {item}", debit=ht), Ligne("445660", "TVA déductible", debit=tva), Ligne("401000", f"Fournisseur {fourn}", credit=d2(ht + tva))]
            expl = ["Matériel de faible valeur (moins de 500 € HT) : tolérance de comptabilisation en charge (606300) au lieu d'une immobilisation."]
            return Scenario("petit_materiel", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn}", lignes, expl).check()
        item, acc, acc_lab, duree = self.r.choice(IMMOS)
        ht = self.montant(600, 25000)
        t = 8.5 if dom else 20.0
        tva = self.tva(ht, t)
        ttc = d2(ht + tva)
        doc = self.doc_facture_achat(fourn, self.r.choice(VILLES_DOM if dom else VILLES_METRO), num, dt, [(item, ht, t)])
        lignes = [Ligne(acc, f"{item.capitalize()}", debit=ht), Ligne("445620", "TVA déductible sur immobilisations", debit=tva), Ligne("404000", f"Fournisseur d'immobilisations {fourn}", credit=ttc)]
        expl = [
            f"Bien durable de plus de 500 € HT : immobilisation en {acc} ({acc_lab}) pour son coût HT.",
            "TVA sur immobilisations en 445620 ; dette en 404000 (fournisseurs d'immobilisations).",
            f"Durée d'usage indicative : {duree} ans — pensez à créer la fiche dans le module Immobilisations.",
        ]
        return Scenario("immo", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn} - {item}", lignes, expl).check()

    def vente(self) -> Scenario:
        dom = self.dom()
        dt, num, cli = self.date(), self.num_piece(self.r.choice(["FA", "FV", "F"])), self.client()
        cas = self.r.random()
        if cas < 0.12:  # export hors UE / livraison intracom : exonération
            regime = self.r.choice(["export", "intracom"])
            ht = self.montant(500, 30000)
            cli = self.r.choice(["Ocean Trading Ltd (Maurice)", "Pacific Imports Inc. (Canada)"]) if regime == "export" else self.r.choice(["Müller GmbH (Allemagne)", "Rossi Srl (Italie)"])
            mention = "exonération de TVA, article 262 I du CGI (exportation)" if regime == "export" else "exonération de TVA, article 262 ter I du CGI (livraison intracommunautaire)"
            doc = f"Émission le {self.date_fr(dt)} de la facture {num} à {cli} : vente de marchandises {num_fr(ht)} € HT, {mention}. Total à payer {num_fr(ht)} €."
            lignes = [Ligne("411000", f"Client {cli}", debit=ht), Ligne("707000", f"Ventes de marchandises - {cli}", credit=ht)]
            expl = ["Opération exonérée (mention portée sur la facture) : aucune TVA collectée, produit pour le montant facturé."]
            return Scenario("vente_exo", doc, "VE", dt.isoformat(), num, f"Facture {num} {cli}", lignes, expl).check()
        n = 1 if self.r.random() < 0.7 else 2
        prods = self.r.sample(PRODUITS, n)
        lignes_doc = []
        for des, acc, acc_lab, t_m, t_d in prods:
            lignes_doc.append((des, self.montant(80, 18000), t_d if dom else t_m))
        tot_ht = d2(sum(l[1] for l in lignes_doc))
        tot_tva = d2(sum(self.tva(l[1], l[2]) for l in lignes_doc))
        ttc = d2(tot_ht + tot_tva)
        details = " ; ".join(f"{des} : {num_fr(ht)} € HT (TVA {taux_fr(t)})" for des, ht, t in lignes_doc)
        style = self.r.random()
        if style < 0.6:
            doc = f"Émission le {self.date_fr(dt)} de la facture client {num} à {cli} : {details}. Total HT {num_fr(tot_ht)} €, TVA {num_fr(tot_tva)} €, total TTC {num_fr(ttc)} €."
        else:
            rows = "\n".join(f"{des} | {num_fr(ht)} | {taux_fr(t)}" for des, ht, t in lignes_doc)
            doc = f"FACTURE {num}\nDate : {self.date_fr(dt)}\nClient : {cli}\nDésignation | HT | TVA\n{rows}\nTotal HT {num_fr(tot_ht)} € — TVA {num_fr(tot_tva)} € — TTC {num_fr(ttc)} €"
        lignes = [Ligne("411000", f"Client {cli}", debit=ttc)]
        par_compte = {}
        for (des, acc, acc_lab, *_), (_d, ht, _t) in zip(prods, lignes_doc):
            par_compte.setdefault(acc, [acc_lab, 0.0])
            par_compte[acc][1] = d2(par_compte[acc][1] + ht)
        for acc, (lab, ht) in par_compte.items():
            lignes.append(Ligne(acc, f"{lab} - {cli}", credit=ht))
        lignes.append(Ligne("445710", "TVA collectée", credit=tot_tva))
        expl = ["Créance client TTC en 411000, produits HT en classe 7, TVA collectée en 445710."]
        if any(p[3] in (5.5, 10.0) and "logement" in p[0] for p in prods) and not dom:
            expl.append("Travaux dans des logements de plus de 2 ans : taux réduit de 10 % (amélioration) ou 5,5 % (rénovation énergétique), sous réserve de l'attestation du client.")
        if dom:
            expl.append("Taux de TVA des DOM : 8,5 % (normal) et 2,1 % (réduit).")
        return Scenario("vente", doc, "VE", dt.isoformat(), num, f"Facture {num} {cli}", lignes, expl).check()

    def vente_franchise(self) -> Scenario:
        dt, num, cli = self.date(), self.num_piece("F"), self.client()
        ht = self.montant(60, 3500)
        des = self.r.choice(["prestation de coaching", "cours particuliers", "création graphique", "réparation informatique"])
        doc = f"Facture {num} du {self.date_fr(dt)} émise à {cli} : {des} {num_fr(ht)} €. Mention : « TVA non applicable, art. 293 B du CGI »."
        lignes = [Ligne("411000", f"Client {cli}", debit=ht), Ligne("706000", f"Prestations de services - {cli}", credit=ht)]
        expl = ["Franchise en base de TVA (art. 293 B du CGI) : aucune TVA collectée, produit pour le montant facturé."]
        return Scenario("vente_franchise", doc, "VE", dt.isoformat(), num, f"Facture {num} {cli}", lignes, expl).check()

    def achat_intracom_service(self) -> Scenario:
        dt, num = self.date(), self.num_piece("INV")
        fourn = self.r.choice(["Cloud Services Ltd (Irlande)", "Ads Platform Ireland Ltd", "Software BV (Pays-Bas)", "Hosting SARL (Luxembourg)"])
        des, acc = self.r.choice([("hébergement de serveurs", "626000"), ("campagne de publicité en ligne", "623000"), ("licences logicielles SaaS", "626000")])
        ht = self.montant(30, 6000)
        tva = self.tva(ht, 20.0)
        doc = f"Facture {num} du {self.date_fr(dt)} de {fourn}, prestataire établi dans l'Union européenne : {des} {num_fr(ht)} € HT, « reverse charge – autoliquidation par le preneur », aucune TVA facturée."
        lignes = [
            Ligne(acc, f"{fourn} - {des}", debit=ht),
            Ligne("445662", "TVA déductible intracommunautaire", debit=tva),
            Ligne("445200", "TVA due intracommunautaire", credit=tva),
            Ligne("401000", f"Fournisseur {fourn}", credit=ht),
        ]
        expl = [
            "Service acheté à un prestataire de l'UE : autoliquidation de la TVA par le preneur français (20 %).",
            "TVA due en 445200 et déductible en 445662 pour le même montant : effet nul sur la trésorerie, à reporter sur la CA3.",
        ]
        return Scenario("intracom", doc, "AC", dt.isoformat(), num, f"Facture {num} {fourn} (autoliquidation)", lignes, expl).check()

    def avoir(self) -> Scenario:
        dt = self.date()
        if self.r.random() < 0.5:
            fourn, num = self.fournisseur(), self.num_piece("AV")
            des, acc, *_ = self.r.choice(CHARGES[:12])
            ht = self.montant(20, 1500)
            tva = self.tva(ht, 20.0)
            doc = f"Avoir {num} du {self.date_fr(dt)} reçu de {fourn} (retour de {des}) : {num_fr(ht)} € HT, TVA 20 % {num_fr(tva)} €, total {num_fr(d2(ht + tva))} €."
            lignes = [Ligne("401000", f"Fournisseur {fourn}", debit=d2(ht + tva)), Ligne(acc, f"Avoir {fourn} - {des}", credit=ht), Ligne("445660", "Régularisation TVA déductible", credit=tva)]
            expl = ["Avoir fournisseur : écriture inverse de la facture (diminution de la dette, de la charge et de la TVA déductible)."]
            return Scenario("avoir_fournisseur", doc, "AC", dt.isoformat(), num, f"Avoir {num} {fourn}", lignes, expl).check()
        cli, num = self.client(), self.num_piece("AV")
        ht = self.montant(30, 2500)
        tva = self.tva(ht, 20.0)
        doc = f"Émission le {self.date_fr(dt)} de l'avoir {num} à {cli} (remise commerciale accordée sur une prestation) : {num_fr(ht)} € HT, TVA 20 % {num_fr(tva)} €, total {num_fr(d2(ht + tva))} €."
        lignes = [Ligne("709000", f"Rabais, remises et ristournes accordés - {cli}", debit=ht), Ligne("445710", "Régularisation TVA collectée", debit=tva), Ligne("411000", f"Client {cli}", credit=d2(ht + tva))]
        expl = ["Avoir client (remise accordée) : RRR accordés en 709000, régularisation de la TVA collectée, diminution de la créance client."]
        return Scenario("avoir_client", doc, "VE", dt.isoformat(), num, f"Avoir {num} {cli}", lignes, expl).check()

    def banque(self) -> Scenario:
        dt = self.date()
        cas = self.r.choice(["reglement_fournisseur", "encaissement_client", "urssaf", "tva", "emprunt", "apport_cca", "frais"])
        num = f"RB-{dt.strftime('%Y%m')}"
        if cas == "reglement_fournisseur":
            fourn, mt, ref = self.fournisseur(), self.montant(50, 12000), self.num_piece("F")
            doc = f"Relevé bancaire du {self.date_fr(dt)} : virement émis {num_fr(mt)} € à {fourn}, règlement de la facture {ref}."
            lignes = [Ligne("401000", f"Règlement {fourn} - {ref}", debit=mt), Ligne("512000", f"Virement {fourn}", credit=mt)]
            expl = ["Règlement d'une facture déjà comptabilisée : solde de la dette fournisseur (401000) par la banque (512000)."]
            lab = f"Règlement {fourn}"
        elif cas == "encaissement_client":
            cli, mt, ref = self.client(), self.montant(50, 15000), self.num_piece("FA")
            doc = f"Relevé bancaire du {self.date_fr(dt)} : virement reçu de {cli} {num_fr(mt)} €, paiement de la facture {ref}."
            lignes = [Ligne("512000", f"Encaissement {cli}", debit=mt), Ligne("411000", f"Règlement {cli} - {ref}", credit=mt)]
            expl = ["Encaissement d'une facture client : la banque (512000) est débitée, la créance client (411000) soldée."]
            lab = f"Encaissement {cli}"
        elif cas == "urssaf":
            mt = self.montant(300, 9000)
            doc = f"Prélèvement URSSAF du {self.date_fr(dt)} de {num_fr(mt)} € (cotisations sociales du mois précédent)."
            lignes = [Ligne("431000", "URSSAF - cotisations", debit=mt), Ligne("512000", "Prélèvement URSSAF", credit=mt)]
            expl = ["Paiement de cotisations déjà constatées par l'OD de paie : solde du compte 431000."]
            lab = "Prélèvement URSSAF"
        elif cas == "tva":
            mt = self.montant(200, 20000)
            doc = f"Prélèvement DGFiP du {self.date_fr(dt)} de {num_fr(mt)} € : paiement de la TVA à décaisser (déclaration CA3)."
            lignes = [Ligne("445510", "TVA à décaisser", debit=mt), Ligne("512000", "Prélèvement DGFiP TVA", credit=mt)]
            expl = ["Paiement de la TVA à décaisser constatée lors de la liquidation de la CA3 (445510)."]
            lab = "Paiement TVA"
        elif cas == "emprunt":
            capital, interets = self.montant(200, 3000), self.montant(10, 600)
            assur = d2(self.r.choice([0, self.r.uniform(5, 60)]))
            tot = d2(capital + interets + assur)
            doc = f"Échéance d'emprunt prélevée le {self.date_fr(dt)} : {num_fr(tot)} € dont capital {num_fr(capital)} €, intérêts {num_fr(interets)} €" + (f", assurance emprunteur {num_fr(assur)} €." if assur else ".")
            lignes = [Ligne("164000", "Remboursement capital emprunt", debit=capital), Ligne("661100", "Intérêts des emprunts", debit=interets)]
            if assur:
                lignes.append(Ligne("616000", "Assurance emprunteur", debit=assur))
            lignes.append(Ligne("512000", "Prélèvement échéance emprunt", credit=tot))
            expl = ["Le capital remboursé diminue la dette (164000) ; seuls les intérêts (661100) et l'assurance (616000) sont des charges."]
            lab = "Échéance emprunt"
        elif cas == "apport_cca":
            mt = self.montant(1000, 30000)
            assoc = self.r.choice(["M. Hoarau", "Mme Grondin", "M. Dupont", "Mme Payet"])
            doc = f"Relevé du {self.date_fr(dt)} : virement de {num_fr(mt)} € reçu de {assoc}, associé, au titre d'un apport en compte courant."
            lignes = [Ligne("512000", f"Apport en compte courant {assoc}", debit=mt), Ligne("455000", f"Associé {assoc} - compte courant", credit=mt)]
            expl = ["Apport en compte courant d'associé : dette de la société envers l'associé en 455000."]
            lab = f"Apport compte courant {assoc}"
        else:
            mt = self.montant(5, 180)
            doc = f"Relevé bancaire du {self.date_fr(dt)} : frais de tenue de compte et commissions {num_fr(mt)} €."
            lignes = [Ligne("627000", "Frais bancaires", debit=mt), Ligne("512000", "Frais bancaires", credit=mt)]
            expl = ["Frais bancaires exonérés de TVA : charge en 627000 pour le montant prélevé."]
            lab = "Frais bancaires"
        return Scenario(f"banque_{cas}", doc, "BQ", dt.isoformat(), num, lab, lignes, expl).check()

    def paie(self) -> Scenario:
        dt = self.date()
        mois = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"][dt.month - 1]
        nb = self.r.randint(1, 12)
        brut = self.montant(1900 * nb, 4200 * nb)
        sal_urssaf = d2(brut * self.r.uniform(0.10, 0.13))
        sal_retraite = d2(brut * self.r.uniform(0.07, 0.09))
        net_imposable = d2(brut - sal_urssaf - sal_retraite)
        pas = d2(net_imposable * self.r.choice([0.0, 0.02, 0.045, 0.075]))
        net = d2(brut - sal_urssaf - sal_retraite - pas)
        pat_urssaf = d2(brut * self.r.uniform(0.18, 0.27))
        pat_retraite = d2(brut * self.r.uniform(0.09, 0.12))
        doc = (
            f"Journal de paie de {mois} {dt.year} ({nb} salarié{'s' if nb > 1 else ''}) : salaires bruts {num_fr(brut)} €, "
            f"cotisations salariales URSSAF {num_fr(sal_urssaf)} €, cotisations salariales retraite complémentaire {num_fr(sal_retraite)} €, "
            f"prélèvement à la source {num_fr(pas)} €, net à payer {num_fr(net)} €, "
            f"charges patronales URSSAF {num_fr(pat_urssaf)} €, charges patronales retraite {num_fr(pat_retraite)} €."
        )
        fin_mois = (date(dt.year + (dt.month == 12), dt.month % 12 + 1, 1) - timedelta(days=1))
        lignes = [
            Ligne("641000", f"Salaires bruts {mois}", debit=brut),
            Ligne("645000", f"Charges patronales {mois}", debit=d2(pat_urssaf + pat_retraite)),
            Ligne("431000", "URSSAF (parts salariale et patronale)", credit=d2(sal_urssaf + pat_urssaf)),
            Ligne("437000", "Retraite complémentaire (parts salariale et patronale)", credit=d2(sal_retraite + pat_retraite)),
        ]
        if pas:
            lignes.append(Ligne("442100", "Prélèvement à la source", credit=pas))
        lignes.append(Ligne("421000", "Rémunérations dues au personnel", credit=net))
        expl = [
            "Salaires bruts en 641000 et charges patronales en 645000 ; dettes envers l'URSSAF (431000), les caisses de retraite (437000) et l'administration fiscale pour le PAS (442100).",
            "Le net à payer est porté en 421000 jusqu'au virement des salaires.",
        ]
        return Scenario("paie", doc, "OD", fin_mois.isoformat(), f"PAIE-{dt.strftime('%Y%m')}", f"Paie {mois} {dt.year}", [l for l in lignes if l.debit or l.credit], expl).check()

    def liquidation_tva(self) -> Scenario:
        dt = self.date()
        coll = self.montant(800, 40000)
        ded_abs = self.montant(200, coll * 1.3)
        ded_immo = d2(self.r.choice([0.0, self.montant(100, 4000)]))
        ded = d2(ded_abs + ded_immo)
        mois = dt.strftime("%m/%Y")
        lignes = [Ligne("445710", "TVA collectée", debit=coll), Ligne("445660", "TVA déductible sur biens et services", credit=ded_abs)]
        if ded_immo:
            lignes.append(Ligne("445620", "TVA déductible sur immobilisations", credit=ded_immo))
        diff = d2(coll - ded)
        if diff > 0:
            lignes.append(Ligne("445510", "TVA à décaisser", credit=diff))
            res = f"TVA nette à décaisser : {eur(diff)} (445510)."
        else:
            lignes.append(Ligne("445670", "Crédit de TVA à reporter", debit=-diff))
            res = f"Crédit de TVA : {eur(-diff)} (445670), reportable ou remboursable."
        doc = f"Déclaration CA3 de {mois} : TVA collectée {num_fr(coll)} €, TVA déductible sur biens et services {num_fr(ded_abs)} €" + (f", TVA déductible sur immobilisations {num_fr(ded_immo)} €." if ded_immo else ".")
        expl = ["Solde des comptes de TVA collectée et déductible à la date de la déclaration.", res]
        return Scenario("liquidation_tva", doc, "OD", dt.isoformat(), f"CA3-{dt.strftime('%Y%m')}", f"Liquidation TVA {mois}", lignes, expl).check()

    def dotation_amortissement(self) -> Scenario:
        item, acc, acc_lab, duree = self.r.choice(IMMOS)
        valeur = self.montant(800, 30000)
        mois_util = self.r.randint(1, 12)
        dot = d2(valeur / duree * mois_util / 12)
        amort_acc = "28" + acc[1:5]  # 218300 -> 281830 ; 205000 -> 280500
        doc = f"Calcule et passe la dotation aux amortissements de l'exercice pour l’immobilisation « {item} » acquise {num_fr(valeur)} € HT, amorti en linéaire sur {duree} ans, utilisé {mois_util} mois sur l'exercice."
        dt = self.fin
        lignes = [Ligne("681100", f"Dotation amortissement {item}", debit=dot), Ligne(amort_acc, f"Amortissement {item}", credit=dot)]
        expl = [f"Linéaire prorata temporis : {num_fr(valeur)} € / {duree} ans × {mois_util}/12 = {eur(dot)}.", f"Dotation en 681100, amortissements cumulés en {amort_acc}."]
        return Scenario("dotation", doc, "OD", dt.isoformat(), f"AMORT-{self.annee}", f"Dotation amortissement {item}", lignes, expl).check()

    def refus_devis(self) -> Scenario:
        dt, num, fourn = self.date(), self.num_piece(self.r.choice(["DEV", "D", "PF"])), self.fournisseur()
        nature = self.r.choice(["devis", "facture pro forma", "bon de commande"])
        ht = self.montant(100, 9000)
        doc = f"{nature.upper()} {num} du {self.date_fr(dt)} de {fourn} : {self.r.choice(CHARGES)[0]} {num_fr(ht)} € HT, TVA 20 %, valable 30 jours."
        refus = (
            f"Ce document est un **{nature}** : il ne constate ni livraison ni dette exigible, il ne donne donc **lieu à aucune écriture comptable**. "
            "Je l'enregistrerai dès réception de la facture définitive (numéro de facture, date, montants HT/TVA/TTC)."
        )
        return Scenario("refus", doc, "", dt.isoformat(), num, "", [], refus=refus)

    def info_manquante(self) -> Scenario:
        dt, num, fourn = self.date(), self.num_piece("F"), self.fournisseur()
        cas = self.r.choice(["taux", "taux", "taux", "montant", "nature"])
        if cas == "taux":
            ttc = self.montant(50, 5000)
            doc = f"Facture {num} de {fourn} du {self.date_fr(dt)} : {self.r.choice(CHARGES[:12])[0]}, total {num_fr(ttc)} €."
            q = f"Le document indique un total de **{eur(ttc)}** sans préciser s'il s'agit d'un montant HT ou TTC, ni le taux de TVA. Pouvez-vous me donner le montant HT et le taux de TVA (ou le montant de TVA) figurant sur la facture ? Je n'enregistre rien tant que ces éléments ne sont pas confirmés."
        elif cas == "montant":
            doc = f"Facture {num} de {fourn} du {self.date_fr(dt)} : {self.r.choice(CHARGES[:12])[0]}, montant illisible sur le scan, TVA 20 %."
            q = "Le montant de la facture est illisible : je ne peux pas l'inventer. Pouvez-vous me transmettre le montant HT (ou TTC) indiqué sur l'original ?"
        else:
            mt = self.montant(100, 3000)
            doc = f"Paiement de {num_fr(mt)} € à {fourn} le {self.date_fr(dt)}."
            q = f"Pour comptabiliser ce paiement de **{eur(mt)}** à {fourn}, j'ai besoin de savoir s'il règle une facture déjà enregistrée (débit 401000) ou s'il s'agit d'une dépense sans facture préalable — dans ce cas, quelle est sa nature et le montant de TVA éventuel ?"
        return Scenario("question", doc, "", dt.isoformat(), num, "", [], question=q)

    # ------------------------------------------------------------------------
    def tirage(self) -> Scenario:
        """Un scénario de saisie au hasard, pondéré selon la fréquence réelle en cabinet."""
        table = [
            (self.achat_charge, 26), (self.vente, 16), (self.banque, 14), (self.achat_immobilisation, 8),
            (self.achat_tva_non_recuperable, 8), (self.achat_sans_tva, 4), (self.achat_intracom_service, 4),
            (self.avoir, 4), (self.paie, 5), (self.liquidation_tva, 7), (self.dotation_amortissement, 5),
            (self.vente_franchise, 2), (self.refus_devis, 4), (self.info_manquante, 10),
        ]
        fns, poids = zip(*table)
        return self.r.choices(fns, weights=poids, k=1)[0]()
