---
name: zlcompta-tresorerie
description: Dire où en est la trésorerie d'un dossier ZLCompta et ce qu'elle devient dans les prochaines semaines, à partir des factures ouvertes, des emprunts et des impôts. À utiliser pour « où en est ma trésorerie ? », « combien aurai-je en banque dans 30 jours ? », « vais-je être à découvert ? », « puis-je payer ce fournisseur ? ». Pour relancer les clients en retard, utiliser zlcompta-relances.
---

# Trésorerie

Objectif : le solde du jour, le point bas à venir et sa date, puis ce qui n'est pas compté.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `prevision_tresorerie`, `echeances_fiscales`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Demander la prévision

`prevision_tresorerie(company_id, jours=30)`. Sans `date_depart`, elle part d'aujourd'hui. 180 jours au plus : au-delà, trop peu de mouvements sont connus.

Seuls des mouvements **déjà connus et datés** sont comptés. Aucune moyenne, aucune tendance : n'en ajoute pas.

## 2. Vérifier le point de départ avant de parler d'avenir

- `ECART_BANQUE` : la banque et le compte 512 ne disent pas la même chose. Donne les deux soldes ; la prévision vaut ce que vaut le départ.
- `MOUVEMENTS_BANCAIRES_NON_SAISIS` : le départ ignore ces opérations. Donne leur total.
- `BANQUE_PAS_A_JOUR` : la banque n'est plus saisie depuis cette date. Dis-le en premier, et ne présente pas le solde comme celui d'aujourd'hui.
- `solde_banque` absent : aucune banque reliée. Dis que le solde est celui des comptes, à comparer avec le relevé.
- `A_NOUVEAUX_ABSENTS`, `BROUILLARD` : à signaler en une ligne.

## 3. Lire la suite

- `point_bas` compte plus que `solde_fin` : un solde final positif peut cacher un découvert en cours de route. `DECOUVERT_PREVU` se dit en premier.
- Les fournisseurs déjà échus sont placés au premier jour, car ils sont dus maintenant.
- `clients_en_retard` : **non comptés**. Dis combien ils ajouteraient s'ils payaient, et propose `zlcompta-relances`.
- `DETTES_SANS_ECHEANCE` (salaires, cotisations) et `ECHEANCES_SANS_MONTANT` : à retrancher mentalement. Donne-les à côté du point bas, sans refaire la courbe.

## 4. Répondre

```
Trésorerie de <dossier> au <date> : <solde_depart> €
Point bas : <…> € le <date>. Au <date de fin> : <…> €
Entrées connues : <…> € ; sorties connues : <…> €, dont <les trois plus grosses, avec leur date>
Non compté : <clients en retard, dettes sans date, impôts sans montant>
```

Si le point bas est négatif, propose des actions que les chiffres soutiennent : relancer tel client, étaler tel fournisseur, parler à la banque avant telle date. L'utilisateur décide.

## Interdits

- Promettre un solde : c'est ce que les comptes connaissent aujourd'hui, pas une garantie.
- Ajouter des ventes futures, une saisonnalité ou un pourcentage de recouvrement.
