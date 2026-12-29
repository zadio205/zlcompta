# ZLCompta — Glossaire du Domaine Comptable & Fiscal

Vocabulaire canonique de la suite comptable et fiscale française **ZLCompta** (PCG 2025 ANC 2022-06, EDI DGFiP, FEC, Immobilisations, Factur-X et modules d'audit).

## Entités & Périodes

**Dossier**:
Une entité juridique française tenue dans ZLCompta, identifiée de manière unique par son SIREN, son régime fiscal (Réel Normal ou Réel Simplifié) et son régime d'imposition (IS ou IR-BIC).
_Avoid_: Entreprise, société, tenant, client

**Exercice**:
Une période comptable bornée par une date d'ouverture et une date de clôture, rattachée à un **Dossier** et gouvernée par un **Millésime**.
_Avoid_: Année fiscale, période

**Millésime**:
Une version annuelle des normes comptables et fiscales françaises (2024, 2025 PCG ANC 2022-06, 2026 Factur-X) définissant les taux d'impôts, les comptes autorisés et les maquettes CERFA/EDIFACT applicables à un **Exercice**.
_Avoid_: Version, campagne, année

**Édition (imprimé officiel)**:
L'année imprimée par la DGFiP sur un formulaire de la liasse, de la TVA ou du solde d'IS, celle de la campagne de dépôt : un exercice clos le 31 décembre 2025 (**Millésime** 2025) se déclare sur l'édition 2026. Les pages et les cases sont produites par `scripts/build_cerfa_forms.py` et `scripts/build_tax_payment_forms.py` à partir des PDF publiés ; une édition absente est remplacée par la plus proche, marquée provisoire.
_Avoid_: Millésime, version

## Vente (version entreprise)

**Version entreprise**:
Le mode d'une installation où une TPE ou une PME gère seule ses ventes et ses achats, sur un unique **Dossier** et avec un menu réduit. L'autre mode est la version cabinet.
_Avoid_: Mode PME, édition, licence

**Affaire**:
Une vente possible, suivie d'étape en étape jusqu'à ce qu'elle soit gagnée ou perdue. Elle porte ses devis et le montant du dernier.
_Avoid_: Opportunité, deal, projet

**Contact**:
Une personne à joindre chez un client. Le client peut en avoir plusieurs, dont un principal.
_Avoid_: Interlocuteur, utilisateur

**Article**:
Un produit ou une prestation du catalogue, repris dans une ligne de devis ou de facture. Le document garde le prix du jour où il a été fait.
_Avoid_: Référence, SKU

**Relance**:
Un message de rappel pour une facture échue et non réglée, préparé par ZLCompta et envoyé par l'utilisateur lui-même.
_Avoid_: Notification, envoi automatique

**Facture d'achat**:
Une facture reçue d'un fournisseur, à payer, en retard ou payée. Noter son paiement ne passe pas d'écriture : le règlement vient du relevé bancaire.
_Avoid_: Dépense, facture fournisseur, achat à régler

**Envoi au comptable**:
Le départ automatique des **Factures d'achat** et des factures de vente vers l'espace client du cabinet, une fois l'entreprise reliée par un code et d'accord. Le cabinet accepte ou refuse chaque facture.
_Avoid_: Synchronisation, export, partage

**Plateforme agréée**:
L'intermédiaire immatriculé par l'État qui achemine les factures électroniques entre entreprises et déclare leurs données. La **Version entreprise** utilise Super PDP, avec le compte de l'entreprise.
_Avoid_: PDP, portail, partenaire

**Refus**:
La réponse définitive d'un acheteur à une facture reçue, pour l'un des motifs admis par la norme. La facture s'annule par un avoir.
_Avoid_: Rejet (décidé par une plateforme : la facture n'est pas arrivée)

**Litige**:
Un désaccord sur le contenu d'une facture reçue (prix, quantité, livraison), qui reste à régler sans l'annuler.
_Avoid_: Refus, contestation

## Saisie & Intangibilité

**Pièce Justificative**:
Un document comptable source (facture Factur-X, relevé bancaire, bordereau fiscal) qui justifie une ou plusieurs **Écritures Comptables**.
_Avoid_: Document, justificatif, fichier

**Écriture Comptable**:
Un enregistrement équilibré (Débit = Crédit) composé d'au moins deux lignes imputées sur des comptes du Plan Comptable Général dans un journal d'un **Exercice**.
_Avoid_: Transaction, mouvement, ligne

**Écriture Ouverte**:
Une **Écriture Comptable** enregistrée et modifiable librement jusqu'à validation ou clôture de période, affichée directement dans les journaux sans mention ni badge « brouillon/brouillard ».
_Avoid_: Brouillon, brouillard, draft

**Écriture Validée**:
Une **Écriture Comptable** définitivement figée, immuable, dotée d'une `ValidDate` conforme au **FEC** et scellée cryptographiquement dans la **Chaîne PAF**.
_Avoid_: Écriture fermée, écriture archivée

**Chaîne PAF**:
Le registre cryptographique chaîné en SHA-256 garantissant la Piste d'Audit Fiable et l'intangibilité mathématique des **Écritures Validées**, des **Transmissions EDI** et des **Pièces Justificatives** scellées.
_Avoid_: Blockchain, log d'audit, historique

## États, Fiscalité & Immobilisations

**FEC**:
Le Fichier des Écritures Comptables normalisé à 18 colonnes conforme à l'article A.47 A-1 du Livre des Procédures Fiscales, généré pour un **Exercice** d'un **Dossier**.
_Avoid_: Export comptable, fichier fiscal

**Liasse & Formulaire Fiscal**:
Un imprimé réglementaire DGFiP (2050–2059, 2033-A..G, 2571-SD, 2572-SD, 2573-SD, 2069-RCI/A/M, CA3/CA12, 1329, 2501, 2067) calculé à partir de la balance d'un **Exercice** selon son **Millésime** et éditable en PDF ou télétransmis en **Transmission EDI**.
_Avoid_: Déclaration, tableau fiscal, rapport

**Transmission EDI**:
Un flux EDIFACT D00B généré selon les cahiers des charges EDIFICAS/DGFiP (`EDI-TDFC`, `EDI-TVA`, `EDI-PAIEMENT`) accompagné de ses accusés `CONTRL` et `AUTACK`.
_Avoid_: Envoi fiscal, fichier EDI

**Immobilisation**:
Un actif durable suivi individuellement avec son plan d'amortissement (linéaire, dégressif ou dérogatoire), ses dotations, ses cessions et son rapprochement avec la comptabilité générale.
_Avoid_: Actif fixe, matériel, bien
