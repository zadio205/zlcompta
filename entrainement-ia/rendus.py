"""
Formulations utilisateur et rendus de réponses (Markdown) pour chaque outil de l'agent ZLCompta.

Règle d'or : une réponse ne contient QUE des chiffres présents dans le résultat de l'outil.
"""
from __future__ import annotations

import random
from typing import Any, Callable, Dict, List

from scenarios_saisie import eur, taux_fr


def e(v: Any) -> str:
    try:
        return eur(float(v or 0.0))
    except Exception:
        return str(v)


def table(headers: List[str], rows: List[List[str]], align_right: tuple = ()) -> str:
    sep = ["---:" if i in align_right else "---" for i in range(len(headers))]
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(sep) + " |"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


# ------------------------------------------------------------------------------
# Formulations des questions (variées, parfois familières ou avec fautes de frappe)
# ------------------------------------------------------------------------------

QUESTIONS: Dict[str, List[str]] = {
    "get_portfolio_summary": [
        "Donne-moi une vue d'ensemble du portefeuille du cabinet.", "Combien de dossiers on a au cabinet et leurs résultats ?",
        "Résume-moi tous les dossiers.", "Quels sont les dossiers du portefeuille avec leur CA ?", "portefeuille cabinet stp",
        "Fais le point sur l'ensemble des clients du cabinet.", "Liste les dossiers avec CA et résultat net.",
    ],
    "get_company_profile": [
        "Quelles sont les infos de la fiche du dossier ?", "Rappelle-moi le SIREN et le régime fiscal du dossier.",
        "Qui est le dirigeant de cette société ?", "Le dossier est à l'IS ou à l'IR ?", "Donne la fiche client complète.",
        "quel est le régime de TVA du dossier", "Quel est le capital social et l'adresse de la société ?",
    ],
    "get_financial_statements": [
        "Quel est le résultat net de l'exercice ?", "Donne-moi le bilan et le compte de résultat.", "Calcule les SIG du dossier.",
        "Où en est le chiffre d'affaires ?", "Quelle est la trésorerie au bilan ?", "C'est quoi l'EBE cette année ?",
        "Fais-moi une synthèse financière du dossier.", "Les capitaux propres sont à combien ?", "resultat de l'exo ?",
        "Quelles sont les charges de personnel et les dotations aux amortissements ?",
        "Quel est le résultat financier et le résultat courant ?",
        "Détaille le compte de résultat de l'exercice.",
    ],
    "get_trial_balance": [
        "Montre-moi la balance générale.", "Affiche la balance des comptes de classe {p}.", "Balance des comptes {p} stp.",
        "Quels sont les soldes des comptes {p} ?", "Sors la balance filtrée sur {p}.", "Je veux voir les comptes commençant par {p}.",
    ],
    "get_account_ledger": [
        "Montre-moi le grand livre du compte {a}.", "Quels sont les mouvements du {a} ?", "Détail du compte {a} stp.",
        "Affiche les écritures passées sur le {a}.", "Grand livre {a}", "Qu'est-ce qui a été passé sur le compte {a} ?",
    ],
    "get_anomalies": [
        "Y a-t-il des anomalies sur le dossier ?", "Lance le contrôle des anomalies.", "Qu'est-ce qui bloque la clôture ?",
        "Fais un audit rapide du dossier.", "Liste les points bloquants et les alertes.", "Le dossier est prêt pour la clôture ?",
        "quels contrôles sont en erreur", "Vérifie la cohérence du dossier avant la liasse.",
    ],
    "get_tva_cadrage": [
        "Fais le cadrage de TVA.", "La TVA collectée est-elle cohérente avec le CA ?", "Combien de TVA à payer sur la CA3 ?",
        "Contrôle la TVA du dossier.", "On a un crédit de TVA ?", "cadrage tva stp", "Quel est le solde de TVA à décaisser ?",
    ],
    "get_bank_status": [
        "Quelle est la situation bancaire ?", "Combien de mouvements bancaires restent à rapprocher ?", "Soldes des comptes bancaires ?",
        "Y a-t-il des suspens en banque ?", "Fais le point sur la banque.", "Quelles opérations ne sont pas rapprochées ?",
    ],
    "get_third_parties_and_invoices": [
        "Liste les clients et fournisseurs du dossier.", "Quelles factures sont impayées ?", "Montre les dernières factures émises.",
        "Combien de tiers dans le dossier ?", "Fais le point sur les factures commerciales.", "Qui sont nos fournisseurs ?",
    ],
    "get_assets_and_loans": [
        "Quelles immobilisations a le dossier ?", "Liste les emprunts en cours.", "Montre le registre des immobilisations.",
        "Fais le point sur les immos et les emprunts.", "Quel est le capital emprunté et à quel taux ?", "Quels biens sont amortis ?",
        "Quels sont les emprunts et crédits-bails du dossier ?", "Avons-nous des contrats de crédit-bail en cours ?",
    ],
    "get_ged_documents": [
        "Quelles pièces sont dans la GED ?", "Y a-t-il des factures en attente de validation dans la GED ?", "Liste les documents OCR.",
        "Quelles pièces restent à comptabiliser ?", "Fais le point sur les justificatifs.", "Montre les derniers documents scannés.",
    ],
    "get_tax_and_liasse_summary": [
        "Fais la synthèse fiscale et la liasse.", "Quels formulaires fiscaux sont à produire ?", "Quelles sont les réintégrations fiscales ?",
        "Résume la liasse fiscale du dossier.", "Où en est le calcul de l'IS ?", "Quels CERFA pour cet exercice ?",
        "Quel est le résultat fiscal ?", "Quel est le montant de l'IS à payer ?",
        "Calcule le résultat fiscal et l'impôt sur les sociétés.", "Quels sont nos crédits d'impôt (CIR, CII, mécénat) ?",
    ],
}

PAGES_NAVIGATION = {
    "portefeuille": ["Ouvre le portefeuille.", "Va sur la vue portefeuille cabinet."],
    "dashboard": ["Retourne au tableau de bord.", "Affiche le dashboard."],
    "fiche_client": ["Ouvre la fiche client.", "Montre-moi l'écran de la fiche du dossier."],
    "crm": ["Ouvre le CRM du cabinet.", "Va dans le CRM."],
    "tiers_facturation": ["Ouvre la facturation et les tiers.", "Je veux aller sur l'écran des tiers."],
    "saisie": ["Ouvre la saisie des écritures.", "Emmène-moi dans les journaux.", "Va sur l'écran de saisie."],
    "ged_ocr": ["Ouvre la GED.", "Va sur l'OCR des factures."],
    "banque": ["Ouvre le module banque.", "Je veux faire le rapprochement bancaire, ouvre la banque."],
    "comptes": ["Ouvre la balance et le grand livre.", "Va sur les comptes."],
    "immobilisations": ["Ouvre les immobilisations.", "Va sur le module immos."],
    "emprunts_ana": ["Ouvre les emprunts et l'analytique.", "Je veux voir le budget et l'analytique."],
    "revision": ["Ouvre la révision.", "Va sur le cut-off et la révision TVA."],
    "etats": ["Ouvre le bilan et le compte de résultat.", "Affiche les états financiers."],
    "fiscal_hub": ["Ouvre la liasse fiscale.", "Va sur la plaquette et l'EDI."],
    "facturx": ["Ouvre Factur-X.", "Je dois générer une facture électronique, ouvre le bon écran."],
    "gouvernance": ["Ouvre les notes de frais et IK.", "Va sur la consolidation."],
    "audit": ["Ouvre l'audit Benford.", "Va sur la piste d'audit fiable."],
    "continuous": ["Ouvre la clôture continue.", "Va sur le prévisionnel de trésorerie."],
    "carbon": ["Ouvre le bilan carbone.", "Va sur la méthode CARE."],
    "veille": ["Ouvre la veille réglementaire.", "Montre-moi l'écran des actualités fiscales et sociales."],
}

# ------------------------------------------------------------------------------
# Rendus des réponses
# ------------------------------------------------------------------------------


def r_portfolio(res: dict, r: random.Random, **_) -> str:
    dossiers = visibles(res["dossiers"], "siren", _.get("visible", ""))
    rows = [[d["name"], d["siren"], d["regime"], str(d.get("millesime") or "—"), e(d["ca_ht"]), e(d["resultat_net"])] for d in dossiers[:12]]
    txt = f"**Portefeuille du cabinet : {res['companies_count']} dossier(s).**\n\n" + table(["Dossier", "SIREN", "Régime", "Exercice", "CA HT", "Résultat net"], rows, (4, 5))
    if res["companies_count"] > len(rows):
        txt += f"\n\n_{res['companies_count'] - len(rows)} autre(s) dossier(s) non affiché(s)._"
    pos = [d for d in dossiers[:12] if d["resultat_net"] < 0]
    if pos:
        txt += f"\n\n⚠️ {len(pos)} dossier(s) affichent un résultat négatif, dont **{pos[0]['name']}** ({e(pos[0]['resultat_net'])})."
    return txt


def r_profile(res: dict, r: random.Random, **_) -> str:
    fy = res.get("active_fy") or {}
    return (
        f"**{res['name']}** ({res.get('legal_form') or '—'})\n\n"
        f"- SIREN : {res.get('siren') or '—'} · SIRET : {res.get('siret') or '—'}\n"
        f"- TVA intracommunautaire : {res.get('tva_intracom') or '—'}\n"
        f"- Régime : {res.get('tax_system')} / {res.get('tax_regime')} · TVA : {res.get('tva_regime')}\n"
        f"- Capital social : {e(res.get('capital_social'))}\n"
        f"- Dirigeant : {res.get('director_name') or '—'}\n"
        f"- Adresse : {res.get('address') or '—'}\n"
        f"- Exercice actif : {fy.get('millesime')} (du {fy.get('start_date')} au {fy.get('end_date')}){' — clôturé' if fy.get('is_closed') else ''}"
    )


def r_statements(res: dict, r: random.Random, **_) -> str:
    sig = res.get("sig") or {}
    txt = (
        "**Synthèse financière de l'exercice**\n\n"
        + table(
            ["Indicateur", "Montant"],
            [
                ["Chiffre d'affaires", e(res["chiffre_affaires"])],
                ["Valeur ajoutée", e(sig.get("valeur_ajoutee"))],
                ["EBE", e(sig.get("ebe"))],
                ["Résultat d'exploitation", e(res["resultat_exploitation"])],
                ["Résultat net", e(res["resultat_net"])],
                ["CAF", e(sig.get("caf"))],
            ],
            (1,),
        )
        + f"\n\n**Bilan** : total actif {e(res['total_actif'])}, capitaux propres {e(res['capitaux_propres'])}, trésorerie {e(res['tresorerie'])}, "
        f"créances clients {e(res['creances_clients'])}, dettes fournisseurs {e(res['dettes_fournisseurs'])}."
    )
    cr = res.get("compte_de_resultat") or {}
    if cr:
        txt += (
            f"\n\n**Détail compte de résultat** : charges de personnel {e(cr.get('charges_personnel'))}, "
            f"dotations aux amortissements {e(cr.get('dotations_amortissements'))}, "
            f"résultat financier {e(cr.get('resultat_financier'))}, "
            f"résultat courant avant impôts {e(cr.get('resultat_courant_avant_impots'))}."
        )
    if abs(float(res["total_actif"]) - float(res["total_passif"])) > 0.05:
        txt += f"\n\n⚠️ Le total actif ({e(res['total_actif'])}) diffère du total passif ({e(res['total_passif'])}) : le bilan n'est pas équilibré, vérifiez les écritures en attente ou le résultat."
    if float(res["resultat_net"]) < 0:
        txt += "\n\nL'exercice est **déficitaire** à ce stade."
    return txt


def r_trial_balance(res: dict, r: random.Random, prefix: str = "", visible: str = "", **_) -> str:
    vis_rows = [x for x in res["rows"] if not visible or f'"solde": {x["solde"]}' in visible and f'"account_num": "{x["account_num"]}"' in visible]
    rows = [[f"`{x['account_num']}`", x["account_label"], e(x["debit"]), e(x["credit"]), e(x["solde"])] for x in vis_rows[:20]]
    head = f"**Balance{' des comptes ' + prefix if prefix else ' générale'}** : {res['count']} compte(s)"
    if "total_debit" in res and "total_credit" in res:
        head += f" (débit {e(res['total_debit'])}, crédit {e(res['total_credit'])}, solde net {e(res.get('solde_net', 0.0))})"
    if res["count"] > len(rows):
        head += f" — les {len(rows)} premiers affichés"
    if not rows:
        return head + ".\n\nAucun compte mouvementé ne correspond à ce filtre."
    return head + ".\n\n" + table(["Compte", "Libellé", "Débit", "Crédit", "Solde"], rows, (2, 3, 4))


def visibles(items: List[dict], key: str, visible: str) -> List[dict]:
    """Éléments réellement visibles par le modèle (résultat d'outil tronqué à 6 000 caractères)."""
    if not visible:
        return items
    import json as _json

    return [it for it in items if _json.dumps(it.get(key), ensure_ascii=False) in visible]


def r_ledger(res: dict, r: random.Random, visible: str = "", **_) -> str:
    groups = res.get("movements") or []
    if not groups:
        return f"Aucun mouvement sur le compte `{res['account_prefix']}` pour cet exercice."
    out = [f"**Grand livre `{res['account_prefix']}`** : {res['count']} compte(s) mouvementé(s)."]
    shown_groups = 0
    for g in groups:
        if visible and f'"account_num": "{g["account_num"]}", "account_label"' not in visible:
            continue
        mvs = visibles(g.get("movements") or [], "line_id", visible)
        complet = '"solde_final": ' + str(g.get("solde_final")) in visible if visible else True
        titre = f"\n**`{g['account_num']}` {g.get('account_label', '')}**"
        if complet:
            titre += f" — débit {e(g.get('total_debit'))}, crédit {e(g.get('total_credit'))}, solde {e(g.get('solde_final'))}"
        out.append(titre)
        if mvs:
            rows = [[m.get("ecriture_date", ""), m.get("journal_code", ""), m.get("piece_ref", ""), str(m.get("line_label", ""))[:50], e(m.get("debit")), e(m.get("credit"))] for m in mvs[:10]]
            out.append(table(["Date", "Journal", "Pièce", "Libellé", "Débit", "Crédit"], rows, (4, 5)))
            if len(g.get("movements") or []) > len(rows):
                out.append(f"_{len(g['movements']) - len(rows)} autre(s) mouvement(s) non affiché(s) ; le détail complet est dans le module Comptes._")
        shown_groups += 1
        if shown_groups >= 4:
            break
    if res["count"] > shown_groups:
        out.append(f"\n_{res['count'] - shown_groups} autre(s) compte(s) : précisez un numéro de compte complet pour le détail._")
    return "\n".join(out)


def r_anomalies(res: dict, r: random.Random, **_) -> str:
    b, w = res["blocking_count"], res["warning_count"]
    if not res["items"]:
        return "✅ Aucune anomalie détectée : le dossier ne présente ni point bloquant ni alerte."
    lines = [f"**Contrôle du dossier : {b} anomalie(s) BLOQUANTE(S) et {w} ALERTE(S).**", ""]
    for it in res["items"][:10]:
        lines.append(f"- **[{it.get('severity')}]** {it.get('title')}" + (f" — {it.get('detail')}" if it.get("detail") else ""))
    if b:
        lines.append("\nLes points **BLOQUANTS** doivent être levés avant la clôture et la télétransmission de la liasse.")
    return "\n".join(lines)


def r_tva(res: dict, r: random.Random, **_) -> str:
    txt = "**Cadrage de TVA**\n\n" + table(
        ["Contrôle", "Montant"],
        [
            ["CA HT (classe 70)", e(res["ca_ht_70"])],
            ["TVA théorique", e(res["tva_theorique_total"])],
            ["TVA collectée (4457)", e(res["tva_collectee_total"])],
            ["Écart collectée / théorique", e(res["ecart_collectee"])],
            ["TVA déductible (4456)", e(res["tva_deductible_total"])],
            ["TVA à décaisser (CA3)", e(res["tva_a_decaisser_ca3"])],
            ["Crédit de TVA", e(res["credit_tva_ca3"])],
        ],
        (1,),
    )
    if res["status"] == "CONFORME":
        txt += "\n\n✅ Cadrage **conforme** : la TVA collectée correspond à la TVA théorique sur le chiffre d'affaires."
    else:
        txt += f"\n\n⚠️ **Écart détecté** de {e(res['ecart_collectee'])} entre TVA collectée et TVA théorique : vérifiez les taux appliqués, les ventes exonérées et les écritures de TVA mal imputées."
    return txt


def r_bank(res: dict, r: random.Random, **_) -> str:
    lines = [f"**Situation bancaire** : {res['unreconciled_count']} mouvement(s) non rapproché(s), {res['rules_count']} règle(s) d'imputation active(s).", ""]
    for a in res["accounts"]:
        lines.append(f"- {a['bank']} (`{a['iban']}`) : solde {e(a['balance'])} — {a['status']}")
    if res["recent_unreconciled"]:
        lines.append("\n**Derniers suspens :**\n")
        lines.append(table(["Date", "Libellé", "Montant"], [[t["date"], t["label"], e(t["amount"])] for t in res["recent_unreconciled"][:10]], (2,)))
    if not res["accounts"]:
        lines.append("- Aucun compte bancaire connecté sur ce dossier.")
    return "\n".join(lines)


def r_third(res: dict, r: random.Random, **_) -> str:
    cl = [p for p in res["third_parties"] if p["type"] == "CLIENT"]
    fo = [p for p in res["third_parties"] if p["type"] == "FOURNISSEUR"]
    lines = [f"**{res['third_parties_count']} tiers** dans le dossier ({len(cl)} client(s) et {len(fo)} fournisseur(s) parmi les {len(res['third_parties'])} affichés)."]
    if cl:
        lines.append("- Clients : " + ", ".join(f"{p['name']} (`{p['code_aux']}`)" for p in cl[:8]))
    if fo:
        lines.append("- Fournisseurs : " + ", ".join(f"{p['name']} (`{p['code_aux']}`)" for p in fo[:8]))
    docs = res.get("recent_documents") or []
    if docs:
        lines.append("\n**Dernières factures commerciales :**\n")
        lines.append(table(["Type", "Numéro", "Statut", "TTC", "Échéance"], [[d["type"], d["number"], d["status"], e(d["ttc"]), d["due_date"]] for d in docs[:10]], (3,)))
    return "\n".join(lines)


def r_assets(res: dict, r: random.Random, **_) -> str:
    cb_list = res.get("leasings") or []
    cb_count = res.get("leasings_count", len(cb_list))
    lines = [f"**Immobilisations : {res['assets_count']}** · **Emprunts : {res['loans_count']}** · **Crédits-bail : {cb_count}**", ""]
    if res["assets"]:
        lines.append(table(["Immobilisation", "Compte", "Valeur brute", "Durée"], [[a["name"], f"`{a['account']}`", e(a["value"]), f"{a['years']} ans"] for a in res["assets"][:12]], (2,)))
    else:
        lines.append("Aucune immobilisation enregistrée.")
    if res["loans"]:
        lines.append("")
        lines.append(table(["Emprunt", "Prêteur", "Capital", "Taux", "Durée"], [[l["name"], l["lender"], e(l["principal"]), taux_fr(float(l["rate"])), f"{l['months']} mois"] for l in res["loans"][:8]], (2,)))
    if cb_list:
        lines.append("")
        lines.append(table(["Crédit-bail", "Bailleur", "Type", "Loyer HT/mois", "Durée"], [[c["name"], c.get("lessor") or "—", c.get("contract_type") or "—", e(c.get("monthly_rent_ht")), f"{c.get('duration_months', 0)} mois"] for c in cb_list[:8]], (3,)))
    return "\n".join(lines)


def r_ged(res: dict, r: random.Random, **_) -> str:
    docs = res["documents"]
    if not docs:
        return "La GED de ce dossier ne contient aucune pièce."
    attente = [d for d in docs if d["status"] in ("A_VALIDER", "EN_ATTENTE", "NOUVEAU")]
    txt = f"**GED : {res['count']} pièce(s) récente(s)**, dont {len(attente)} à valider.\n\n"
    txt += table(["Fichier", "Statut", "Fournisseur", "TTC"], [[d["filename"], d["status"], d.get("supplier") or "—", e(d["ttc"]) if d.get("ttc") else "—"] for d in docs[:12]], (3,))
    if attente:
        txt += f"\n\nPièce à traiter en priorité : **{attente[0]['filename']}**."
    return txt


def r_tax(res: dict, r: random.Random, **_) -> str:
    lines = [f"**Synthèse fiscale — millésime {res['millesime']}**", ""]
    if "resultat_fiscal" in res:
        rows = [
            ["Résultat comptable", e(res.get("resultat_comptable"))],
            ["Réintégrations fiscales", e(res.get("reintegrations_fiscales"))],
            ["Déductions fiscales", e(res.get("deductions_fiscales"))],
            ["Déficits antérieurs", e(res.get("deficits_anterieurs"))],
            ["**Résultat fiscal (2058-A XN)**", f"**{e(res.get('resultat_fiscal'))}**"],
            ["IS au taux réduit (15 %)", e(res.get("is_taux_reduit_15"))],
            ["IS au taux normal (25 %)", e(res.get("is_taux_normal_25"))],
            ["IS brut", e(res.get("is_brut"))],
            ["Crédits d'impôt imputés", e(res.get("credits_impot_imputes"))],
            ["Acomptes d'IS versés", e(res.get("acomptes_is_verses"))],
            ["**Solde d'IS à payer**", f"**{e(res.get('solde_is_a_payer'))}**"],
            ["Total crédits & réductions d'impôt", e(res.get("total_credits_reductions_impot"))],
        ]
        if float(res.get("creances_remboursables_2573") or 0.0) > 0:
            rows.append(["Créances remboursables (2573-SD)", e(res.get("creances_remboursables_2573"))])
        lines.append(table(["Élément", "Montant"], rows, (1,)))
    else:
        adj = res.get("adjustments") or {}
        if adj:
            lab = {
                "reintegrations_fiscales": "Réintégrations fiscales", "deductions_fiscales": "Déductions fiscales", "deficits_anterieurs": "Déficits antérieurs",
                "acomptes_is_verses": "Acomptes d'IS versés", "dons_mecenat": "Dons (mécénat)", "frais_reception": "Frais de réception", "cadeaux_clients": "Cadeaux clients",
            }
            rows = [[v, e(adj.get(k))] for k, v in lab.items() if k in adj]
            lines.append(table(["Élément", "Montant"], rows, (1,)))
    forms = res.get("forms_summary") or []
    if forms:
        lines.append("\n**Formulaires calculés :** " + ", ".join(f"{f['code']} ({f['title']})" for f in forms[:8]))
    return "\n".join(lines)


def r_ged_batch(res: dict, r: random.Random, **_) -> str:
    st = res.get("status")
    if st == "EXERCICE_CLOTURE":
        return "Cet exercice est clôturé : aucune saisie en lot GED n'est possible."
    if st == "RIEN_A_SAISIR":
        parts = ["**Simulation saisie en lot GED** : aucune pièce prête à comptabiliser."]
        if res.get("duplicates_skipped_count"):
            parts.append(f"- Doublons potentiels détectés : **{res['duplicates_skipped_count']}**")
        if res.get("incomplete_count"):
            parts.append(f"- Pièces incomplètes à vérifier : **{res['incomplete_count']}**")
        return "\n".join(parts)

    lines = [
        f"**Simulation saisie en lot GED** : **{res.get('ready_count', 0)} pièce(s) prête(s)** "
        f"({res.get('achats_count', 0)} achat(s), {res.get('ventes_count', 0)} vente(s)).",
        "",
        table(
            ["Indicateur", "Valeur"],
            [
                ["Total HT", e(res.get("total_ht"))],
                ["Total TVA", e(res.get("total_tva"))],
                ["**Total TTC**", f"**{e(res.get('total_ttc'))}**"],
                ["Doublons écartés", str(res.get("duplicates_skipped_count", 0))],
                ["Pièces incomplètes", str(res.get("incomplete_count", 0))],
            ],
            (1,),
        ),
    ]
    prev = res.get("ready_preview") or []
    if prev:
        lines.append("")
        lines.append(
            table(
                ["Sens", "Journal / Compte", "Tiers / Pièce", "TTC"],
                [[it["direction"], f"{it['journal_code']} {it['account_num']}", f"{it['supplier_name']} ({it['invoice_number']})", e(it["amount_ttc"])] for it in prev[:6]],
                (3,),
            )
        )
    lines.append("\nAucune écriture n'a été créée : validez la proposition affichée sous la réponse pour enregistrer ces pièces en brouillard.")
    return "\n".join(lines)


def r_revision_workflow(res: dict, r: random.Random, **_) -> str:
    let = res.get("lettrage") or {}
    amo = res.get("amortissements") or {}
    co = res.get("cutoff") or {}
    dr = res.get("creances_douteuses") or {}
    dg = res.get("diagnostics") or {}
    rows = [
        ["Lettrage 401/411", f"{let.get('candidate_pairs', 0)} paire(s) ({let.get('candidate_lines', 0)} lignes)", e(let.get("candidate_amount"))],
        [
            "Dotations amortissements",
            "Déjà comptabilisées" if amo.get("already_booked") else f"{amo.get('assets_count', 0)} bien(s)",
            e(amo.get("total_dotation_economique")),
        ],
        ["OD de cut-off (CCA/PCA/FNP/FAE)", f"{co.get('actionable_count', 0)} écriture(s)", e(co.get("total_actionable_ht"))],
        ["Créances douteuses > 1 an", f"{dr.get('actionable_count', 0)} facture(s)", e(dr.get("total_additional_provision_ht"))],
        ["Solde compte 471", "Contrôle", e(dg.get("compte_471_solde"))],
        ["Banque non affectée", f"{dg.get('banque_non_affectee_count', 0)} ligne(s)", e(dg.get("banque_non_affectee_montant"))],
        ["TVA collectée / déductible", "Contrôle", f"{e(dg.get('tva_collectee'))} / {e(dg.get('tva_deductible'))}"],
        ["Solde TVA CA3 / crédit", "Contrôle", f"{e(dg.get('solde_ca3'))} / {e(dg.get('credit_tva'))}"],
    ]
    lines = [
        f"**Préparation de révision {res.get('millesime')} (simulation)**",
        "",
        table(["Bloc / Contrôle", "Volume", "Montant"], rows, (2,)),
    ]
    if res.get("proposal_id"):
        lines.append("\nAucune écriture n'a été passée : cochez les blocs souhaités sous la réponse puis cliquez sur **Valider et appliquer en brouillard**.")
    else:
        lines.append("\nAucun bloc d'écriture automatique à appliquer ; vérifiez les contrôles ci-dessus.")
    return "\n".join(lines)


def r_suspense_pack(res: dict, r: random.Random, **_) -> str:
    rows = [
        ["Mouvements bancaires non rapprochés", str(res.get("bank_unreconciled_count", 0)), e(res.get("bank_unreconciled_amount"))],
        ["Comptes d'attente 471", str(res.get("compte_471_count", 0)), e(res.get("compte_471_solde"))],
        ["Pièces GED à clarifier / doublons", str(res.get("ged_to_clarify_count", 0)), "—"],
        ["Créances clients > 1 an", str(res.get("old_receivables_count", 0)), "—"],
        ["Anomalies bloquantes", str(res.get("blocking_anomalies_count", 0)), "—"],
    ]
    lines = [
        f"**Points en suspens : {res.get('total_points', 0)} point(s) relevé(s)**",
        "",
        table(["Catégorie", "Nombre", "Montant"], rows, (1, 2)),
        "",
        f"Un brouillon d'email destiné à **{res.get('email_recipient') or 'Madame, Monsieur'}** (objet : *{res.get('email_subject')}*) est prêt sous la réponse.",
    ]
    if res.get("fichier_genere"):
        lines.append(f"Le récapitulatif **{res['fichier_genere']}** est disponible en téléchargement sous la réponse.")
    lines.append("Aucun email n'a été envoyé automatiquement.")
    return "\n".join(lines)


def r_closing_liasse(res: dict, r: random.Random, **_) -> str:
    statut = "Prêt pour validation finale" if res.get("ready_for_closing") else "Points bloquants à traiter"
    lines = [
        f"**Pré-contrôle bilan & liasse ({res.get('millesime')}) — {statut}**",
        "",
        table(
            ["Indicateur", "Valeur"],
            [
                ["Résultat comptable", e(res.get("resultat_comptable"))],
                ["Réintégrations fiscales", e(res.get("reintegrations_fiscales"))],
                ["Déductions fiscales", e(res.get("deductions_fiscales"))],
                ["**Résultat fiscal (2058-A)**", f"**{e(res.get('resultat_fiscal'))}**"],
                ["IS brut", e(res.get("is_brut"))],
                ["Crédits d'impôt", e(res.get("credits_impot"))],
                ["**Solde IS à payer**", f"**{e(res.get('is_net_a_payer'))}**"],
                ["Contrôles DGFiP OK / en échec", f"{res.get('dgfip_controls_ok', 0)} / {res.get('dgfip_controls_failed_count', 0)}"],
                ["Anomalies bloquantes / alertes", f"{res.get('blocking_anomalies_count', 0)} / {res.get('warning_anomalies_count', 0)}"],
                ["Écritures en brouillard à sceller", str(res.get("open_entries_to_seal", 0))],
            ],
            (1,),
        ),
    ]
    plan = res.get("action_plan") or []
    if plan:
        lines.append("\n**Plan d'actions priorisé :**")
        for it in plan[:6]:
            lines.append(f"- {it}")
    if res.get("fichier_genere"):
        lines.append(f"\nLe Dossier de Révision PDF **{res['fichier_genere']}** est prêt au téléchargement sous la réponse.")
    lines.append("Aucune clôture d'exercice n'a été exécutée automatiquement.")
    return "\n".join(lines)


RENDUS: Dict[str, Callable[..., str]] = {
    "get_portfolio_summary": r_portfolio,
    "get_company_profile": r_profile,
    "get_financial_statements": r_statements,
    "get_trial_balance": r_trial_balance,
    "get_account_ledger": r_ledger,
    "get_anomalies": r_anomalies,
    "get_tva_cadrage": r_tva,
    "get_bank_status": r_bank,
    "get_third_parties_and_invoices": r_third,
    "get_assets_and_loans": r_assets,
    "get_ged_documents": r_ged,
    "get_tax_and_liasse_summary": r_tax,
    "prepare_ged_batch_booking": r_ged_batch,
    "prepare_revision_workflow": r_revision_workflow,
    "generate_client_suspense_pack": r_suspense_pack,
    "prepare_closing_and_liasse_check": r_closing_liasse,
}
