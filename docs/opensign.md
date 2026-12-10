# Signature électronique — OpenSign

ZLCompta envoie des documents en signature électronique via [OpenSign](https://www.opensignlabs.com/)
(open source AGPL, cloud ou auto-hébergé) et récupère automatiquement le PDF signé.

## Ce qui est couvert

| Document | Où | Ce qui se passe à la signature |
|---|---|---|
| Proposition d'honoraires / lettre de mission (CRM) | CRM → Propositions → fiche → *Signature électronique* | PDF signé archivé en GED (dossier PERMANENT, catégorie `LETTRE_MISSION`), proposition passée à **Acceptée** (opportunité → Gagnée, automatisations CRM déclenchées). Un refus de signature la passe à **Refusée**. |
| N'importe quelle pièce PDF de la GED (statuts, PV d'AG, attestations, liasse…) | API `POST /api/companies/{id}/esignature/ged/{doc_id}/send` | PDF signé archivé en GED (catégorie `DOCUMENT_SIGNE`). |

Les zones *nom*, *signature* et *date* sont placées automatiquement en bas de la dernière page
(une colonne par signataire). Option : contre-signature du cabinet (dirigeant du dossier).

## Configuration

Tout passe par des variables d'environnement (aucun secret en base ni dans le dépôt) — voir
[`backend/.env.example`](../backend/.env.example) :

| Variable | Rôle |
|---|---|
| `OPENSIGN_API_TOKEN` | Jeton API (OpenSign → Paramètres → API Token). Obligatoire. |
| `OPENSIGN_API_URL` | `https://app.opensignlabs.com/api/v1` (défaut), sandbox ou instance auto-hébergée. |
| `OPENSIGN_WEBHOOK_SECRET` | Secret exigé sur le webhook (`?token=` ou en-tête `X-Webhook-Token`). Sans lui, le webhook est désactivé. |
| `OPENSIGN_EXPIRY_DAYS` | Délai de signature par défaut (15 j). |
| `OPENSIGN_TIMEOUT_SECONDS` | Timeout réseau (30 s). |

`GET /api/esignature/status` indique si l'intégration est configurée (sans jamais renvoyer le jeton).

## Suivi du statut

1. **Webhook (serveur accessible publiquement)** : déclarer dans OpenSign l'URL
   `https://<zlcompta>/api/esignature/opensign/webhook?token=<OPENSIGN_WEBHOOK_SECRET>`.
   Évènements gérés : `viewed`, `signed`, `completed`, `declined`, `expired`, `revoked`.
   Le contenu du webhook n'est pas cru sur parole : le document est relu via l'API OpenSign et
   le PDF signé n'est téléchargé qu'à partir de l'URL renvoyée par l'API.
2. **Synchronisation manuelle (app macOS locale, sans URL publique)** : bouton *Actualiser le statut*
   ou `POST /api/companies/{id}/esignature/requests/{req_id}/sync`.

Statuts internes : `ENVOYE` → `VU` → `SIGNE_PARTIEL` → `SIGNE` | `REFUSE` | `EXPIRE` | `ANNULE` (+ `ERREUR`).
Un statut final ne régresse jamais (un évènement tardif est ignoré).

## API

| Méthode | Route |
|---|---|
| GET | `/api/esignature/status` |
| POST | `/api/esignature/opensign/webhook?token=…` |
| GET | `/api/companies/{id}/esignature/requests?source_type=&source_id=` |
| POST | `/api/companies/{id}/esignature/propositions/{prop_id}/send` — `{signers?, cosign_cabinet?, note?, expiry_days?}` |
| POST | `/api/companies/{id}/esignature/ged/{doc_id}/send` — `{signers, note?, expiry_days?}` |
| POST | `/api/companies/{id}/esignature/requests/{req_id}/sync` |
| POST | `/api/companies/{id}/esignature/requests/{req_id}/revoke` |
| GET | `/api/companies/{id}/esignature/requests/{req_id}/signed-pdf` |

## Points à valider sur une vraie instance

L'API OpenSign est appelée telle que documentée (`POST /createdocument`, `GET /document/{id}`,
`POST /document/{id}` pour la révocation, en-tête `x-api-token`). La lecture du statut et des URL
(`status`, `file`, `certificate`) est volontairement tolérante aux différences entre versions d'API ;
à vérifier lors du premier essai en sandbox, ainsi que le placement des zones de signature.
