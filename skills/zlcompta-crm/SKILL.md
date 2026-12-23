---
name: zlcompta-crm
description: Faire la revue commerciale du cabinet dans le CRM de ZLCompta : opportunités qui dorment, propositions en attente, tâches en retard, clients à risque, prochaines actions. À utiliser pour « revue du pipeline », « qui dois-je relancer », « prépare mon point commercial ».
---

# CRM du cabinet

Objectif : une liste courte de prochaines actions, datées et justifiées, et un CRM à jour.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `revue_crm`, `creer_tache_crm`, `noter_echange_crm`, `deplacer_opportunite_crm`, `verifier_piste_audit`. Droit de la clé : **révision**
(lecture pour une simple revue). Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

Il s'agit du CRM du cabinet (écran « CRM Cabinet & Pipeline ») : prospects, missions proposées, suivi des clients. Pour relancer les factures impayées d'un dossier client, le skill est `zlcompta-relances`.

## 1. Cadrer

`lister_dossiers` : demande dans quel dossier le cabinet tient son CRM s'il y en a plusieurs. Puis `revue_crm(company_id, jours_sans_echange=30)`.

## 2. Trier par urgence

1. **Réclamations ouvertes**, surtout de gravité haute : avant toute démarche commerciale.
2. **Propositions** expirées, puis celles qui expirent dans les quinze jours, puis les brouillons jamais envoyés.
3. **Tâches en retard.**
4. **Opportunités à relancer** : les montants les plus élevés et les étapes les plus avancées d'abord. Lis `motifs`.
5. **Clients à risque** : le score additionne retards de paiement, réclamations et silence. C'est un indice, pas un jugement.
6. **Prospects sans opportunité** : qualifier ou abandonner.

« Aucun échange enregistré » veut dire que rien n'est noté dans le CRM. Demande si un échange a eu lieu avant de conclure à un oubli.

## 3. Proposer

Cinq à dix actions au plus, dans un tableau : qui, quoi, pourquoi, échéance, montant HT en jeu. Une action commence par un verbe et tient en une ligne. Ne crée pas de tâche si une tâche ouverte couvre déjà le sujet.

## 4. Mettre à jour, après accord

- `creer_tache_crm(company_id, titre, echeance, prospect_id)`, ou `client_id` pour un client. Une seule cible.
- `noter_echange_crm(company_id, type_echange, objet, date_echange, contenu)` pour un échange **qui a eu lieu** et que l'utilisateur te raconte. Reste factuel : pas d'avis sur la personne, pas d'information privée.
- `deplacer_opportunite_crm(company_id, opportunite_id, etape_id)` entre deux étapes en cours.

Un brouillon d'e-mail se rédige dans la réponse. Rien ne part de ZLCompta.

## 5. Contrôler et rendre compte

Relance `revue_crm` : les opportunités traitées n'ont plus « aucune action prévue ». `verifier_piste_audit` intacte.

Donne le pipeline (nombre, montant HT, montant pondéré), les actions créées avec leur date, et les décisions qui restent à prendre.

## Interdits

- Envoyer un message, ou dire qu'il est parti.
- Déclarer une affaire gagnée ou perdue, accepter une proposition, convertir un prospect : c'est fait par le cabinet dans ZLCompta.
- Inventer un échange, une date ou un montant.
