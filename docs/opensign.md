# Signature électronique — OpenSign auto-hébergé

ZLCompta envoie des documents en signature électronique via [OpenSign](https://github.com/OpenSignLabs/OpenSign),
une solution **open source (AGPL-3.0)** qui est **auto-hébergée avec le projet** : le dossier
[`deploy/opensign`](../deploy/opensign) lance une instance OpenSign complète à côté de ZLCompta
(aucune dépendance au cloud OpenSign, les documents et preuves de signature restent chez le cabinet).

## Architecture

```
ZLCompta backend (FastAPI :8000) ──REST x-api-token──▶ Caddy :3001 ─┬─ /api/* ─▶ opensign-server (Parse/Node :8080) ─▶ MongoDB
        ▲                                                           └─ /*     ─▶ opensign-client (interface web :3000)
        └──────────── webhook (host.docker.internal:8000) ◀──────────────────────┘
```

OpenSign tourne comme **microservice séparé** (images Docker officielles `opensign/opensignserver` et
`opensign/opensign`). ZLCompta ne fait que l'appeler par son API REST : aucun code OpenSign n'est copié
dans le dépôt.

## Installation (une fois)

```bash
cd deploy/opensign
cp .env.example .env        # renseigner MASTER_KEY, MONGO_ROOT_PASSWORD, SMTP…
docker compose up -d        # ou, depuis la racine : ZLCOMPTA_WITH_OPENSIGN=1 ./start.sh
```

1. Ouvrir http://localhost:3001, créer le compte administrateur du cabinet.
2. OpenSign → Paramètres → **API Token** : générer le jeton.
3. Copier `backend/.env.example` en `backend/.env` et y mettre `OPENSIGN_API_TOKEN` (l'URL par défaut
   `http://localhost:3001/api/v1` pointe déjà sur l'instance locale) et un `OPENSIGN_WEBHOOK_SECRET`.
4. OpenSign → Paramètres → **Webhook** : `http://host.docker.internal:8000/api/esignature/opensign/webhook?token=<OPENSIGN_WEBHOOK_SECRET>`.
5. Relancer `./start.sh`.

Pour un cabinet multi-postes, installer `deploy/opensign` sur un serveur ou un NAS avec un nom de domaine
(`HOST_URL=https://signature.mon-cabinet.fr` : Caddy obtient le certificat HTTPS automatiquement) et
pointer `OPENSIGN_API_URL` de chaque poste dessus.

## Contraintes à connaître

- **Licence AGPL-3.0** : OpenSign est utilisé tel quel, comme service séparé appelé par API. Cela
  n'impose pas de licence à ZLCompta. En revanche, si le cabinet *modifie* le code d'OpenSign et
  l'expose à des utilisateurs par le réseau, il doit publier ces modifications. Ne pas recopier de code
  OpenSign dans ZLCompta (sinon ZLCompta devrait elle-même passer en AGPL).
- **Docker obligatoire** : 4 conteneurs (serveur Node, interface, MongoDB 7, Caddy). Ce n'est pas
  embarquable dans l'app macOS `.dmg` : l'app desktop se connecte à une instance OpenSign lancée sur le
  poste (Docker Desktop) ou sur le serveur du cabinet.
- **Ressources** : ~2 Go de RAM minimum (3 Go conseillés), 2 vCPU, 5 Go de disque + stockage des PDF.
  MongoDB seul demande ~500 Mo de RAM.
- **MongoDB** : base propre à OpenSign (volumes `mongo-data` et `opensign-files`), distincte de la base
  SQLite de ZLCompta : à inclure dans les sauvegardes du cabinet.
- **SMTP obligatoire** : OpenSign envoie lui-même les invitations à signer par e-mail.
- **Certificat de signature** : sans `PFX_BASE64`/`PASS_PHRASE`, OpenSign signe avec un certificat
  auto-signé de démonstration. Pour une valeur probante, fournir le certificat du cabinet.
- **Mises à jour** : épingler `OPENSIGN_IMAGE_TAG` sur une version testée en production.
- Le cloud OpenSign reste possible en changeant simplement `OPENSIGN_API_URL`.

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
| `OPENSIGN_API_URL` | `http://localhost:3001/api/v1` (défaut : instance `deploy/opensign`), instance du cabinet ou cloud OpenSign. |
| `OPENSIGN_WEBHOOK_SECRET` | Secret exigé sur le webhook (`?token=` ou en-tête `X-Webhook-Token`). Sans lui, le webhook est désactivé. |
| `OPENSIGN_EXPIRY_DAYS` | Délai de signature par défaut (15 j). |
| `OPENSIGN_TIMEOUT_SECONDS` | Timeout réseau (30 s). |

`GET /api/esignature/status` indique si l'intégration est configurée (sans jamais renvoyer le jeton).

## Suivi du statut

1. **Webhook** : déclarer dans OpenSign l'URL
   `http://host.docker.internal:8000/api/esignature/opensign/webhook?token=<OPENSIGN_WEBHOOK_SECRET>`
   (OpenSign en docker sur la même machine) ou `https://<zlcompta>/api/esignature/opensign/webhook?token=…`.
   Évènements gérés : `viewed`, `signed`, `completed`, `declined`, `expired`, `revoked`.
   Le contenu du webhook n'est pas cru sur parole : le document est relu via l'API OpenSign et
   le PDF signé n'est téléchargé qu'à partir de l'URL renvoyée par l'API.
2. **Synchronisation manuelle (si le webhook n'est pas joignable)** : bouton *Actualiser le statut*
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
à vérifier lors du premier essai sur l'instance auto-hébergée, ainsi que le placement des zones de signature.
