---
name: zlcompta-dividendes
description: Dire combien une société tenue dans ZLCompta peut verser en dividendes, si sa trésorerie le permet, et ce que chaque associé recevrait net. À utiliser pour « combien puis-je me verser en dividendes ? », « puis-je distribuer 20 000 € ? », « combien me restera-t-il après impôt ? ». Ne décide pas à la place de l'assemblée.
---

# Dividendes possibles

Objectif : le maximum légal, ce que la trésorerie permet vraiment, et le net par associé.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `dividendes_possibles`, `prevision_tresorerie`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Choisir l'exercice

Le dernier exercice **terminé** : les dividendes se décident sur des comptes approuvés. Si l'utilisateur parle de l'année en cours, dis que le chiffre n'est qu'une projection.

## 2. Demander le maximum

`dividendes_possibles(company_id, fiscal_year_id)`, puis avec un montant : `dividendes_possibles(company_id, fiscal_year_id, montant=20000)`. L'outil refuse les formes qui ne versent pas de dividendes (entreprise individuelle, association).

Le calcul : `resultat_retenu` (après l'impôt pas encore comptabilisé) − pertes antérieures − réserve légale à doter + report à nouveau + réserves libres, dans la limite de `plafond_capitaux_propres`. Ne le refais pas.

## 3. Ce qui se dit à côté du montant

- `CAPITAL_ABSENT_DES_COMPTES` : arrête-toi, le maximum n'a pas de sens sans les à-nouveaux.
- `COMPTES_PROVISOIRES`, `IS_NON_COMPTABILISE` : le maximum changera. Donne l'impôt déduit.
- `TRESORERIE_INSUFFISANTE` : distribuable ne veut pas dire disponible. Donne le point bas à trente jours ; au besoin, `prevision_tresorerie(company_id, jours=90)`.
- `AFFECTATION_DEJA_PASSEE` : le résultat est déjà réparti. Le maximum décrit la situation d'avant.
- `RESULTAT_ANTERIEUR_NON_AFFECTE`, `PRIMES_NON_COMPTEES`, `FRAIS_ETABLISSEMENT` : le cabinet doit trancher avant toute décision.
- `COTISATIONS_GERANT_MAJORITAIRE` : le net affiché est trop élevé pour un gérant majoritaire au-delà du seuil. Demande s'il l'est.
- `SOCIETE_A_L_IR` : pas de prélèvement forfaitaire ; ne donne aucun net.
- `DELAI_DE_PAIEMENT_DEPASSE` : `date_limite_paiement` est passée.

## 4. Répondre

```
Maximum distribuable pour <exercice> : <…> € (<provisoire | comptes clôturés>)
Résultat retenu <…> € + report <…> € + réserves libres <…> € − réserve légale <…> € − pertes <…> €
Trésorerie : <solde> €, point bas <…> € le <date> → <montant prudent ou réserve à émettre>
Pour <montant> € versés : <prélèvements> € de prélèvements, <net> € nets
| Associé | Part | Brut | Net |
Avant de verser : décision de l'assemblée, paiement avant le <date>, déclaration 2777 le 15 du mois suivant
```

Le net suppose des associés personnes physiques résidentes en France, au prélèvement forfaitaire. L'option pour le barème (abattement de 40 %) peut être meilleure : elle dépend de leur foyer, que ZLCompta ne connaît pas.

## Interdits

- Dire « vous pouvez verser » sans rappeler que l'assemblée décide et que les comptes doivent être approuvés.
- Recommander salaire ou dividendes : c'est un conseil du cabinet, avec la situation personnelle du dirigeant.
