---
title: "Formats d'import"
description: "Les fichiers que ZLCompta sait importer."
sidebar:
  order: 3
---

| Donnée | Formats | Écran |
|---|---|---|
| Écritures d'un dossier | FEC 18 colonnes (tabulation, `\|` ou `;`) | [Reprise par FEC](../../demarrer/reprise-fec/) |
| Écritures de paie (tout logiciel) | Texte et CSV (séparé ou à largeur fixe), FEC, Excel (`.xlsx`, `.xls`) | [Import de la paie](../../production/import-paie/) |
| Écritures d'ACD (i-Suite Expert) | Liaison directe avec le serveur du cabinet, ou FEC | [Liaison ACD](../../production/liaison-acd/) |
| Pièces justificatives | PDF, images, archive `.zip` | [GED](../../production/ged-ocr/) |
| Relevés bancaires | CFONB 120, CAMT.053 (XML), MT940, OFX, texte et CSV de toute banque, Excel (`.xlsx`) | [Banque & Règles](../../production/banque/) |
| Factures électroniques | XML CII EN 16931, PDF Factur-X | [Factur-X](../../revision/facturx/) |
| Immobilisations | Texte et CSV (séparé ou à largeur fixe), Excel (`.xlsx`, `.xls`) | [Immobilisations](../../production/immobilisations/) |
| Prospects | CSV, Excel | [CRM](../../cabinet/crm/) |
| Retours EDI | `.edi` (CONTRL, INFENT CR, AUTACK) | [Liasse & EDI](../../revision/liasse-plaquette-edi/) |
| Sauvegarde | `.zip` complet ou `.db` | [Sauvegarde](../../demarrer/sauvegarde/) |

## Colonnes absentes d'un fichier TXT ou CSV

Pour la paie, les immobilisations et la banque, ZLCompta retrouve les colonnes par leur titre ou par leur contenu. Si une colonne manque, il en ajoute une avec une valeur par défaut, affichée dans **Colonnes ajoutées par défaut**. Vous pouvez la changer avant l'import.

| Fichier | Complété par défaut | Toujours demandé |
|---|---|---|
| Paie | Libellé, pièce, journal | Compte, montant, date |
| Immobilisations | Libellé, compte (218300), durée selon le compte, mode linéaire, valeur résiduelle nulle, localisation | Valeur d'origine, date de mise en service |
| Banque | Libellé, date de valeur, devise (euro) | Montant, date |

Un montant ou une date illisible arrête l'import et le numéro de la ligne s'affiche. Rien n'est enregistré à moitié.

## Colonnes en trop

Un fichier peut avoir plus de colonnes que nécessaire : solde, catégorie, fournisseur, TVA… ZLCompta les retire de l'import et les affiche dans **Colonnes retirées**, avec un exemple de leur contenu. Votre fichier d'origine n'est pas modifié. Si une colonne retirée vous est utile, choisissez-la dans **Colonnes du fichier**.
