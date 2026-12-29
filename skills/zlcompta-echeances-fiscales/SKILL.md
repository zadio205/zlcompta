---
name: zlcompta-echeances-fiscales
description: Lister les prochaines échéances fiscales d'un dossier ZLCompta avec leur date et leur montant (acomptes et solde d'IS, TVA, liasse, CFE, CVAE, dividendes). À utiliser pour « quelles échéances fiscales arrivent ? », « quand payer l'acompte d'IS et combien ? », « qu'est-ce qui tombe en décembre ? ». Pour le détail d'une déclaration de TVA, utiliser zlcompta-tva-a-payer.
---

# Échéances fiscales

Objectif : une liste datée, avec un montant quand les comptes le donnent, et « à préciser » sinon.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `echeances_fiscales`, `tva_a_payer`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Demander la liste

`echeances_fiscales(company_id, a_partir_du="2026-12-01", jours=90)`. Sans date, la liste part d'aujourd'hui. Reprends la durée demandée par l'utilisateur : « ce mois-ci » va jusqu'à la fin du mois, « cette année » jusqu'au 31 décembre.

Les dates tiennent déjà compte des week-ends et des jours fériés. Ne les recalcule pas.

## 2. Lire chaque ligne

- `date` et `date_max` : pour la TVA, la date exacte est entre les deux et figure dans l'espace professionnel impots.gouv.fr. Pour la liasse, `date_max` ajoute les quinze jours de la télétransmission.
- `montant` absent : écris « à préciser » et donne `base`, qui dit où le trouver. Ne l'estime jamais, même à partir de l'an dernier.
- `montant` à zéro : rien à payer ; `base` dit pourquoi (dispense sous 3 000 €, acomptes déjà suffisants, crédits d'impôt).
- `provisoire` : le montant vient d'un exercice pas encore clôturé ou d'une période en cours. Dis-le à côté du montant.
- `autre_montant` sur la TVA : montant si elle est due à l'encaissement. Donne les deux, ou renvoie à `tva_a_payer(company_id, fiscal_year_id, periode="2026-11")`.

## 3. Lire les points à régler

- `PASSAGE_CA3` : à dire en premier. Le dossier passe seul de la CA12 à la CA3, à partir de l'exercice indiqué. Rien à changer dans ZLCompta.
- `SEUIL_TRIMESTRIEL_DEPASSE` : la déclaration est mensuelle. Donne le réglage à choisir dans la fiche client.
- `MONTANTS_A_PRECISER` : reprends la liste.

## 4. Répondre

```
Échéances fiscales de <dossier>, du <date> au <date>
| Date | Échéance | Formulaire | Montant |
Total connu : <…> € (hors montants à préciser : <liste>)
À vérifier ailleurs : <non_couvertes utiles à ce dossier>
```

Termine par la première action à faire et sa date.

## Interdits

- Dire qu'une échéance est payée ou déclarée : l'outil ne le sait pas.
- Présenter la liste comme complète : `non_couvertes` (DSN, taxe sur les salaires, DAS2…) n'y est pas.
- Conseiller de moduler ou de ne pas verser un acompte sans décision du cabinet.
