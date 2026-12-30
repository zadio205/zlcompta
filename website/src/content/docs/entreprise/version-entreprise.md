---
title: "Version entreprise (TPE et PME)"
description: "Gérer ses clients, ses affaires, ses devis, ses factures et ses achats sans cabinet, avec un menu réduit."
sidebar:
  order: 1
---

La version entreprise s'adresse à une TPE ou une PME qui utilise ZLCompta seule. Elle ne montre que les ventes et les achats. Les écritures des factures sont passées en arrière-plan : votre expert-comptable peut reprendre le dossier plus tard.

## Commencer

Au premier lancement, choisissez **Je gère mon entreprise**, puis indiquez le nom, le SIREN et l'adresse. **Compléter avec l'annuaire** les cherche dans l'annuaire officiel. Ces informations figurent sur vos devis et vos factures : relisez-les.

La version entreprise tient **une seule entreprise** par installation.

Elle existe aussi en [version web](../../demarrer/version-web/#lespace-dune-tpe-ou-pme), sur invitation : votre entreprise y a son propre espace, et vous y invitez votre équipe. Les écrans sont les mêmes, sauf le connecteur IA et le passage à la version cabinet, réservés à l'application installée. Elle n'est pas proposée sur le [serveur d'un cabinet](../../demarrer/serveur-cabinet/).

### Vous avez déjà des dossiers

Ouvrez le menu du profil, en bas à gauche, puis **Passer à la version entreprise (CRM)**. Avec plusieurs dossiers actifs, ZLCompta demande d'abord d'archiver les autres dans le Portefeuille.

## Les écrans

| Écran | Usage |
|---|---|
| Tableau de bord | Ventes du mois, devis en attente, sommes à encaisser et à payer, et ce qui est à faire |
| Affaires | Chaque vente possible, du premier contact à la commande |
| Clients | Fiche, contacts, documents, échanges, tâches et demandes |
| Agenda et tâches | Tâches, rendez-vous, fins de validité des devis, échéances des factures et des achats |
| Service après-vente | Problèmes signalés par les clients, jusqu'à leur résolution |
| Devis et factures | Documents de vente, acomptes, avoirs et abonnements |
| Catalogue | Produits et prestations à reprendre dans un devis |
| Relances | Factures échues et non réglées, avec un message prêt à envoyer |
| Factures d'achat | Ce qui est à payer, en retard ou déjà payé |
| Mon comptable | Envoi automatique des factures à votre cabinet |
| Mon entreprise | Logo et informations imprimés sur les documents |

## Ajouter votre logo

Dans **Mon entreprise**, **Choisir un logo** accepte un fichier PNG ou JPEG de 5 Mo au plus. Il est enregistré aussitôt et s'imprime en haut des devis et des factures. Il apparaît aussi sur les documents déjà faits, si vous téléchargez de nouveau leur PDF.

## Vendre, du contact à la facture

1. **Affaires › Nouvelle affaire** : choisissez un client, ou **Nouveau contact…** pour quelqu'un que vous ne connaissez pas encore. Sa fiche client est créée avec son premier devis.
2. Ouvrez l'affaire, puis **Nouveau devis**. Les lignes se reprennent du catalogue. L'affaire avance à l'étape « Devis remis », si vous l'avez gardée, et prend le montant du devis.
3. Téléchargez le **PDF** et remettez-le au client. Il porte une date de validité et un cadre « Bon pour accord ».
4. Notez sa réponse. **Accepté** : l'affaire est gagnée. **Refusé** : l'affaire est perdue, avec son motif.
5. **Facturer** émet la facture, avec son numéro définitif et son Factur-X. Seul un avoir l'annule.

Le bouton **Étapes** change les étapes de vente et les chances de signer. Ces pourcentages servent à calculer le montant probable.

Acomptes, avoirs et abonnements suivent les mêmes règles que dans [Tiers, Factures & Âgée](../../cabinet/tiers-factures/).

## Relancer

L'écran **Relances** propose un message, plus ferme à chaque fois : rappel courtois, relance ferme, puis mise en demeure. Modifiez-le, copiez-le ou ouvrez-le dans votre messagerie, puis cliquez sur **Noter comme envoyée**. La relance s'inscrit dans la fiche du client.

:::caution[ZLCompta n'envoie rien à vos clients]
C'est à vous de leur transmettre les devis, les factures et les relances, y compris par une plateforme agréée quand la facturation électronique vous l'impose.
:::

**Payée** change l'état de la facture et l'enlève des relances. Le règlement n'est pas comptabilisé : il le sera avec le relevé bancaire, dans la version cabinet.

## Suivre les factures d'achat

1. **Factures d'achat › Nouvelle facture d'achat** : ajoutez le PDF ou une photo de la facture. ZLCompta remplit le fournisseur, le numéro, les dates, les montants et la nature de la dépense. Vérifiez, complétez, puis **Enregistrer**. Sans document, saisissez ces informations à la main.
2. Les trois montants en haut de l'écran, **À payer**, **En retard** et **Payées cette année**, servent aussi de filtres.
3. Une fois la facture payée, **Noter le paiement** en garde la date et le moyen. **Annuler le paiement** corrige une erreur.

ZLCompta passe l'écriture de l'achat, que votre comptable validera. Une fois l'écriture validée, seules l'échéance et la note de la facture changent encore, et vous ne pouvez plus la supprimer.

:::caution[ZLCompta ne paie rien]
Noter un paiement ne déclenche aucun virement et ne passe aucune écriture : le règlement est comptabilisé avec le relevé bancaire, dans la version cabinet.
:::

### Ce que ZLCompta lit sur la facture

La lecture se fait sur votre ordinateur, ou sur le serveur en version web, sans envoyer le document ailleurs. Une facture électronique (Factur-X) est reprise exactement. Pour un PDF ordinaire ou une photo, relisez les champs avant d'enregistrer.

- Ce qui n'a pas été trouvé reste vide et vous est signalé. Sans échéance lisible, ZLCompta propose le délai de paiement du fournisseur.
- Quand seul le total TTC est lisible, le HT et la TVA sont calculés à 20 %, et un message vous le dit.
- Un fournisseur déjà connu est reconnu, avec la nature de sa dernière facture. Une facture déjà enregistrée est signalée.
- Ce que vous avez saisi avant d'ajouter le document est conservé.

La lecture des photos et des PDF scannés est incluse sur Mac. Sur Windows et Linux, elle demande RapidOCR ou Tesseract ; sans eux, seuls les PDF contenant du texte sont lus. La toute première photo peut demander une minute.

Cet écran ne gère pas encore les paiements partiels ni les avoirs des fournisseurs.

## Envoyer ses factures à son comptable

**Mon comptable** relie votre entreprise à votre cabinet d'expertise comptable. Vos factures d'achat et de vente arrivent ensuite seules dans son ZLCompta. Votre cabinet doit donc utiliser ZLCompta, installé ou en [version web](../../demarrer/version-web/).

1. Demandez à votre cabinet un code d'accès. Il le crée dans **Espace Client & Pièces › Donner un code d'accès** ([mode d'emploi](../../cabinet/acces-client-par-code/)).
2. Dans **Mon comptable**, collez ce code, puis **Vérifier le code**.
3. Saisissez le code d'activation à 6 chiffres, donné à part, puis **Relier mon entreprise**.
4. Choisissez la date de départ et les factures à envoyer. La liste montre ce qui partira.
5. **Activer l'envoi automatique**. Rien ne part avant ce clic.

Les nouvelles factures partent ensuite en une minute environ, quand ZLCompta est ouvert. En version web, l'envoi continue même navigateur fermé. Si le cabinet est éteint ou injoignable, elles attendent et partent plus tard. **Suspendre** arrête l'envoi, **Se déconnecter** retire la liaison.

| Réponse du cabinet | Ce que cela veut dire |
|---|---|
| Reçue par le cabinet | La facture est arrivée, il doit encore la vérifier |
| Acceptée | Rien à faire |
| Refusée | Lisez son motif, puis remplacez le document de la facture d'achat, ou **Renvoyer** |
| Non envoyée | Le fichier manque ou n'a pas pu partir : le motif est indiqué |

Ce qui ne part pas :

- une facture d'achat sans PDF ni photo, tant que le document n'est pas ajouté ;
- les avoirs de vente, dont ZLCompta ne fait pas encore de PDF : prévenez votre cabinet ;
- les écritures : le cabinet reçoit les documents et les comptabilise dans son propre dossier.

La connexion est chiffrée. Votre ordinateur doit pouvoir joindre celui du cabinet. En version web, le cabinet doit être joignable depuis Internet, par exemple en version web lui aussi : voir [D'où le client peut-il se connecter ?](../../cabinet/acces-client-par-code/#doù-le-client-peut-il-se-connecter-).

## Connecter un assistant IA

Dans l'application installée, le bouton **Connecteur IA**, en haut de l'écran, relie Claude, ChatGPT ou un autre assistant à votre entreprise.

1. Choisissez **Lire**, ou **Lire et écrire**, puis **Créer la clé**.
2. Dans **Connexion rapide**, choisissez votre assistant, puis **Installer dans…**. Relancez ensuite l'assistant.

Vous pouvez alors demander : « Quelles factures dois-je payer cette semaine ? » ou « Prépare un devis de deux portes pour Hôtel du Port ».

L'assistant peut créer des clients, des articles, des affaires, des devis, des tâches et des factures d'achat, et noter un paiement. Il ne peut ni émettre une facture, ni supprimer, ni envoyer, ni payer. Ses modifications portent son nom dans la piste d'audit, et ses dernières actions s'affichent dans la même fenêtre. **Révoquer** lui retire l'accès.

Après être passé de la version cabinet à la version entreprise, ou l'inverse, relancez l'assistant : il reçoit la liste d'outils à son démarrage. Les réglages par assistant sont dans [Connecteur IA](../../ia/connecteur-mcp/).

## Changer d'année

Quinze jours avant la fin de l'exercice, un bandeau propose d'ouvrir le suivant. Sans exercice ouvert à la date du jour, ZLCompta refuse les nouveaux devis et les nouvelles factures.

## Passer à la version cabinet

Dans l'application installée, le menu du profil, en bas à gauche, propose **Passer à la version cabinet**, qui ouvre toute la comptabilité sur le même dossier. Rien n'est perdu. Le retour est possible tant qu'il n'y a qu'un dossier actif.
