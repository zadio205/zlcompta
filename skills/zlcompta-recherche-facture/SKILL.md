---
name: zlcompta-recherche-facture
description: Retrouver une facture fournisseur ou client dans ZLCompta par montant, nom, numéro ou date. À utiliser pour « trouve-moi la facture de 1 704,60 € d'EDF », « à quoi correspond ce montant ? », « a-t-on la facture de X ? », « cette facture est-elle réglée ? ».
---

# Retrouver une facture

Objectif : la bonne facture, avec sa preuve, ou un « pas trouvée » dont on peut être sûr.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `rechercher_factures`, `detail_ecriture`, `lister_pieces`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## Chercher

1. `lister_dossiers` si le dossier n'est pas clair. Plusieurs dossiers possibles : demande lequel.
2. `rechercher_factures(company_id, montant=…, tiers="…")` avec tout ce que l'utilisateur a donné, et rien de plus. `sens` seulement s'il a dit « fournisseur » ou « client ». La recherche couvre tous les
   exercices : ne mets une date que s'il en a donné une.
3. Le montant peut être TTC, HT ou la TVA : `montant_trouve` dit lequel correspond. Précise-le dans la réponse quand ce n'est pas le TTC.

## Lire le résultat

- **Une facture** : réponds.
- **Plusieurs** : montre-les toutes et demande laquelle. Même tiers, même montant, dates proches : signale un doublon possible.
- **Aucune, mais `pieces_non_saisies`** : la facture est déposée et pas encore comptabilisée. Dis-le, ce n'est pas « introuvable ».
- **Aucune, mais `proches`** : rien ne correspond exactement. Propose-les comme des pistes, avec l'écart de montant ou le tiers différent. Ne les présente jamais comme la réponse.
- **Rien** : réessaie une fois avec un seul critère, un nom plus court ou le numéro. Ensuite, dis ce qui a été cherché.

`reglement` : `LETTREE` avec ses dates, elle est réglée. `NON_LETTREE` veut dire « aucun règlement rapproché », pas « impayée ». `PAYEE_COMPTANT` : achat sans compte de tiers.

## Répondre

```
<Tiers>, facture <numéro> du <date> : <TTC> € TTC (<HT> € HT + <TVA> € de TVA)
Écriture <journal et numéro>, <validée | en brouillard>. Règlement : <lettrée le … | aucun règlement rapproché>
Pièce jointe : <nom du fichier | aucune, à demander>
```

Le fichier s'ouvre dans la GED de ZLCompta : le connecteur ne le transmet pas.

## Interdits

- Donner un montant ou un numéro qui ne vient pas de l'outil.
- Conclure « impayée » ou « jamais reçue » sur la seule absence de lettrage ou de pièce.
