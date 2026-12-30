# Serveur MCP ZLCompta : connecter Claude, ChatGPT, Mistral, Gemini, GLM…

Le serveur MCP (Model Context Protocol) expose les données et les actions comptables de ZLCompta à tout assistant IA
compatible MCP. Il tourne en **microservice séparé** (port `8765` par défaut) et partage la base SQLite de l'application.

| Transport | Pour qui | Authentification |
|---|---|---|
| Streamable HTTP `https://…/mcp` | Claude, ChatGPT, Gemini, Mistral Le Chat, API GLM (Z.ai), Claude Code, Cursor, VS Code… | OAuth 2.1 intégré (enregistrement dynamique + PKCE) **ou** `Authorization: Bearer <clé>` |
| stdio | Claude Desktop, Gemini CLI, Cursor, Cline… en local | clé dans `ZLCOMPTA_MCP_TOKEN` |

## 1. Démarrer

```bash
cd backend
.venv/bin/pip install -r requirements.txt          # ajoute le SDK officiel « mcp » (v2)
.venv/bin/python -m app.mcp_server http             # → http://localhost:8765/mcp
```

Créez ensuite une **clé d'accès** (`zlc_pat_…`) :

- dans l'interface : bouton **« Connecteur IA »** en haut de l'écran → *Nouvelle clé d'accès* ;
- ou en ligne de commande :

```bash
.venv/bin/python -m app.mcp_server token create --name "Claude — Cabinet" --scopes lecture,revision,saisie --days 90
.venv/bin/python -m app.mcp_server token create --name "Gemini lecture Dupont" --scopes lecture --companies 3
.venv/bin/python -m app.mcp_server token list
.venv/bin/python -m app.mcp_server token revoke 4
```

La clé n'est affichée qu'une fois ; seule son empreinte SHA-256 est stockée.

### Variables d'environnement

| Variable | Défaut | Rôle |
|---|---|---|
| `ZLCOMPTA_MCP_PUBLIC_URL` | `http://localhost:8765` | Adresse publique (HTTPS en production) : sert d'émetteur OAuth et d'adresse de ressource |
| `ZLCOMPTA_MCP_HOST` / `ZLCOMPTA_MCP_PORT` | `127.0.0.1` / `8765` | Écoute du serveur |
| `ZLCOMPTA_MCP_ALLOWED_HOSTS` | | En-têtes `Host` supplémentaires acceptés (protection DNS rebinding), séparés par des virgules |
| `ZLCOMPTA_MCP_FORWARDED_ALLOW_IPS` | `127.0.0.1` | IP du reverse proxy autorisé à transmettre `X-Forwarded-*` |
| `ZLCOMPTA_MCP_TOKEN` | | Clé utilisée en mode stdio |
| `ZLCOMPTA_DATA_DIR` | `backend/data` | Même dossier de données que l'application |

## 2. Exposer en HTTPS (assistants en ligne)

Claude.ai, ChatGPT, Gemini et Le Chat appellent le serveur **depuis leurs propres serveurs** : il faut une adresse HTTPS
publique, servie **à la racine d'un sous-domaine** (ex. `https://mcp.moncabinet.fr`), car les routes OAuth
(`/.well-known/…`, `/authorize`, `/token`, `/register`, `/oauth/consent`) sont à la racine.

- **Reverse proxy** (Caddy) :
  ```
  mcp.moncabinet.fr {
      reverse_proxy 127.0.0.1:8765
  }
  ```
  puis `ZLCOMPTA_MCP_PUBLIC_URL=https://mcp.moncabinet.fr python -m app.mcp_server http`.
- **Poste local sans serveur** : un tunnel (Cloudflare Tunnel, ngrok…) vers `localhost:8765`, avec la même variable.

> ⚠️ N'exposez **que le port MCP (8765)**. L'API principale (port 8000) n'a pas d'authentification hors du
> [mode serveur](../website/src/content/docs/demarrer/serveur-cabinet.md) : elle doit rester locale.

## 3. Sécurité et garde-fous

- **Trois périmètres** cumulables, la lecture étant toujours incluse :
  `zlcompta:lecture` (consultation), `zlcompta:revision` (notes, statuts, questions client, pointage),
  `zlcompta:saisie` (écritures, lettrage, rapprochement bancaire).
- **Dossiers autorisés** par clé (ou tous).
- **OAuth** : la page de consentement ZLCompta demande la clé ; les jetons émis (1 h, rafraîchissement 30 jours avec
  rotation) ne dépassent jamais les droits de la clé et sont **révoqués avec elle**.
- **Jamais de validation automatique** : les écritures créées par l'IA sont au statut `OUVERTE` (brouillard),
  source `IA_MCP`. Le statut de révision `VALIDE_EC` reste réservé à l'expert-comptable.
- **Partie double contrôlée** avant enregistrement (équilibre, 1 ligne = débit **ou** crédit, exercice ouvert,
  période TVA non verrouillée, comptes 79x interdits en PCG 2025) ; `simulation=true` pour vérifier sans écrire.
- **Traçabilité** : chaque modification est inscrite dans la piste d'audit chaînée SHA-256 (PAF) au nom de l'assistant
  (rôle `IA_MCP`) ; chaque appel (lecture comme écriture, refus compris) est journalisé (`/api/mcp/logs`, visible dans
  l'écran « Connecteur IA »).
- **Restauration complète d'une sauvegarde** : toutes les clés sont révoquées, car la sauvegarde peut en contenir d'anciennes.
  Créez une nouvelle clé pour chaque assistant.
- Les outils déclarent `readOnlyHint` / `destructiveHint` : ChatGPT et Claude demandent une confirmation avant les
  actions d'écriture.

## 4. Outils disponibles

| Périmètre | Outil | Rôle |
|---|---|---|
| lecture | `lister_dossiers` | Dossiers accessibles + exercices (point de départ) |
| lecture | `fiche_dossier` | Identité, régimes, mission, notes internes |
| lecture | `plan_comptable`, `lister_journaux` | Référentiels du dossier |
| lecture | `rechercher_ecritures`, `detail_ecriture` | Écritures filtrées (journal, période, compte, texte, montant) |
| lecture | `rechercher_factures` | Factures par montant, tiers ou numéro, tous exercices ; lettrage, pièces, dépôts non saisis |
| lecture | `balance_generale`, `balance_auxiliaire` | Balance N/N-1, anomalies, balance âgée |
| lecture | `grand_livre` | Grand livre d'un compte, filtres non lettré / non pointé |
| lecture | `etats_financiers` | Bilan, compte de résultat, SIG |
| lecture | `propositions_lettrage` | Groupes de lignes qui s'équilibrent (même pièce, même tiers, même montant) |
| lecture | `rapprochement_bancaire` | Solde 512 vs relevé, opérations à comptabiliser |
| lecture | `lister_pieces` | Pièces GED + résumé OCR |
| lecture | `dossier_revision`, `feuille_travail_compte` | Dossier de travail, cycles, feuille par compte/tiers |
| lecture | `immobilisations` | Biens, dotations à passer, rapprochement 20/21/28/681/145 |
| lecture | `analyser_fichier_import` | Aperçu d'un fichier TXT ou CSV de paie, d'immobilisations ou de banque : colonnes, valeurs par défaut, problèmes |
| lecture | `emprunts` | Échéances, capital restant dû, intérêts courus, écart avec le 164 |
| lecture | `credits_bails` | Loyers, engagements restants, écart avec le 612 |
| lecture | `controler_fec` | Rapport de contrôle du FEC (sans le fichier) |
| lecture | `tva_a_payer` | TVA à payer ou crédit d'une période, et ce qui peut changer le montant |
| lecture | `echeances_fiscales` | Prochaines échéances fiscales, dates et montants connus |
| lecture | `prevision_tresorerie` | Solde, mouvements connus jour par jour, point bas |
| lecture | `evolution_resultat` | Écart avec l'exercice précédent, par famille et par compte |
| lecture | `dividendes_possibles` | Maximum distribuable, trésorerie, net par associé |
| lecture | `annexe_comptable` | Tableaux de l'annexe, concordance avec les comptes, phrases à confirmer |
| lecture | `liasse_fiscale`, `detail_case_liasse` | Contrôles, résultat fiscal, impôt, points à régler ; origine d'une case |
| lecture | `revue_crm` | Pipeline, relances, propositions, tâches en retard (sans coordonnées) |
| lecture | `verifier_piste_audit` | Intégrité PAF + derniers événements |
| révision | `annoter_compte` | Note (ajoutée, horodatée, signée), statut, question/réponse client |
| révision | `mettre_a_jour_cycle_revision` | Statut et commentaire d'un cycle |
| révision | `pointer_lignes` | Pointer / dépointer des lignes |
| révision | `ajouter_note_dossier` | Note interne sur le dossier |
| révision | `creer_tache_crm`, `noter_echange_crm` | Tâche ou échange passé sur un prospect ou un client, rien n'est envoyé |
| révision | `deplacer_opportunite_crm` | Change l'étape d'une opportunité en cours (gagnée ou perdue reste humain) |
| saisie | `saisir_ecriture` | Écriture en brouillard, contrôle partie double, mode simulation |
| saisie | `rattacher_piece` | Rattache une pièce GED à l'écriture qu'elle justifie |
| saisie | `lettrer`, `delettrer` | Lettrage / délettrage |
| saisie | `rapprocher_operation_bancaire` | Comptabilise une opération bancaire importée (journal BQ) |
| saisie | `importer_fichier` | Enregistre ce fichier avec les mêmes réglages : tout ou rien, sans doublon |
| saisie | `creer_immobilisation` | Fiche d'un bien déjà comptabilisé, sans écriture |
| saisie | `comptabiliser_dotations` | Dotations manquantes de l'exercice, en brouillard, une seule fois |
| saisie | `comptabiliser_echeances_emprunt`, `comptabiliser_icne` | Échéances et intérêts courus d'un emprunt, en brouillard |
| saisie | `comptabiliser_loyers_credit_bail` | Loyers de crédit-bail, en brouillard |
| saisie | `enregistrer_retraitements_fiscaux` | Totaux des retraitements de la liasse et effectif moyen, avec justification |

Deux *prompts* sont fournis : `reviser_compte` et `apurer_471`.

Des modes d'emploi par mission (lettrage, pointage bancaire, suspens 471, TVA, révision, clôture…) sont fournis dans [`skills/`](https://github.com/zadio205/zlcompta/tree/main/skills).

## Version entreprise

En [version entreprise](https://github.com/zadio205/zlcompta/blob/main/website/src/content/docs/entreprise/version-entreprise.md), l'assistant reçoit
d'autres outils : ceux de la vente et des achats, plus les outils de consultation comptable utiles à une entreprise. La clé
propose deux choix : **Lire**, ou **Lire et écrire**.

- **Lire** : tableau de bord, clients, catalogue, affaires, devis et factures, factures à relancer, agenda, achats, fournisseurs,
  écritures, états financiers, TVA, trésorerie.
- **Écrire** : clients, contacts, articles, affaires, devis et leur réponse, tâches, relances, facture réglée, facture d'achat et son
  paiement. `simulation=true` contrôle un devis ou un achat sans l'enregistrer.
- **Jamais** : émettre une facture, valider une écriture, supprimer, envoyer un message ou payer.

La liste des outils est choisie au démarrage du serveur MCP : après un changement de version, relancez l'assistant.

## 5. Connecter chaque assistant

Les menus des assistants évoluent souvent : les chemins ci-dessous sont ceux constatés en décembre 2026.

### Claude (claude.ai, Claude Desktop, mobile)
*Paramètres → Connecteurs → Ajouter un connecteur personnalisé* → URL `https://mcp.moncabinet.fr/mcp`.
Claude s'enregistre seul puis ouvre la page « Autoriser un assistant IA » de ZLCompta : collez la clé, choisissez les
droits. Disponibilité selon l'offre (Team/Enterprise : ajout par un administrateur).

**Claude Desktop en local (stdio)**, `claude_desktop_config.json` :
```json
{
  "mcpServers": {
    "zlcompta": {
      "command": "/chemin/zlcompta/backend/.venv/bin/python",
      "args": ["-m", "app.mcp_server", "stdio"],
      "cwd": "/chemin/zlcompta/backend",
      "env": { "ZLCOMPTA_MCP_TOKEN": "zlc_pat_…" }
    }
  }
}
```

**Application macOS installée depuis le .dmg** (sans code source) : le binaire embarqué sait lancer le serveur MCP
(version construite après l'ajout du MCP). Créez la clé dans l'application (bouton « Connecteur IA »), puis :
```json
{
  "mcpServers": {
    "zlcompta": {
      "command": "/Applications/ZLCompta.app/Contents/Resources/backend/zlcompta-backend",
      "args": ["mcp", "stdio"],
      "env": {
        "ZLCOMPTA_DATA_DIR": "/Users/VOUS/Library/Application Support/ZLCompta",
        "ZLCOMPTA_MCP_TOKEN": "zlc_pat_…"
      }
    }
  }
}
```
`ZLCOMPTA_DATA_DIR` doit être le dossier de données de l'application (affiché dans *Sauvegarde → Dossier données*).
Le même binaire accepte `mcp http` (serveur HTTP sur le port 8765) et `mcp token create|list|revoke`.

**Application Windows installée depuis le .exe** : le binaire embarqué fonctionne de la même façon (`%APPDATA%\Claude\claude_desktop_config.json`) :
```json
{
  "mcpServers": {
    "zlcompta": {
      "command": "C:\\Users\\VOUS\\AppData\\Local\\Programs\\ZLCompta\\zlcompta-backend.exe",
      "args": ["mcp", "stdio"],
      "env": {
        "ZLCOMPTA_DATA_DIR": "C:\\Users\\VOUS\\AppData\\Local\\ZLCompta",
        "ZLCOMPTA_MCP_TOKEN": "zlc_pat_…"
      }
    }
  }
}
```

**Claude Code** :
```bash
claude mcp add --transport http zlcompta https://mcp.moncabinet.fr/mcp --header "Authorization: Bearer zlc_pat_…"
```

### ChatGPT
Activer le **mode développeur** (*Paramètres → Applications / Connecteurs → Avancé*), puis *Créer* une application
avec l'URL `…/mcp` et l'authentification **OAuth** (enregistrement dynamique). ChatGPT n'accepte pas de clé statique :
le passage par la page de consentement est donc obligatoire. Les outils sans `readOnlyHint` (écriture) demandent une
confirmation. Disponibilité selon l'offre et les réglages de l'espace de travail.

### Mistral Le Chat
*Connecteurs → + Ajouter un connecteur → Connecteur MCP personnalisé* : nom `zlcompta`, URL `…/mcp`. Le Chat détecte
l'authentification : **OAuth 2.1** (page de consentement) ou **jeton Bearer** (collez directement la clé `zlc_pat_…`).
Ajout réservé à l'administrateur de l'espace (le titulaire du compte sur les offres Free/Pro).

### Gemini
*gemini.google.com → Paramètres → Applications connectées → Ajouter une application personnalisée* → URL `…/mcp`
(enregistrement dynamique supporté, puis page de consentement). Limites actuelles côté Google : compte personnel,
18 ans et plus, **États-Unis uniquement**, interface en anglais.

**Gemini CLI** (`~/.gemini/settings.json`), utilisable partout :
```json
{
  "mcpServers": {
    "zlcompta": {
      "httpUrl": "https://mcp.moncabinet.fr/mcp",
      "headers": { "Authorization": "Bearer zlc_pat_…" }
    }
  }
}
```

### GLM (Zhipu / Z.ai)
Le chat grand public de Z.ai n'offre pas, à ce jour, d'ajout de serveur MCP personnalisé documenté. Deux voies :
1. **API Z.ai** : l'outil `type: "mcp"` de `chat/completions` appelle directement le serveur.
   ```bash
   curl https://api.z.ai/api/paas/v4/chat/completions \
     -H "Authorization: Bearer $ZAI_API_KEY" -H "Content-Type: application/json" \
     -d '{
       "model": "glm-4.6",
       "messages": [{"role": "user", "content": "Donne-moi la balance du dossier 1, exercice 2"}],
       "tools": [{"type": "mcp", "mcp": {
         "server_label": "zlcompta",
         "server_url": "https://mcp.moncabinet.fr/mcp",
         "transport_type": "streamable-http",
         "headers": {"Authorization": "Bearer zlc_pat_…"},
         "allowed_tools": ["lister_dossiers", "balance_generale", "grand_livre"]
       }}]
     }'
   ```
   Astuce : `allowed_tools` permet de limiter l'IA à la lecture même avec une clé plus large.
2. **Modèles GLM dans un client MCP** (Claude Code, Cline, Cherry Studio, Open WebUI…) : configurez ZLCompta comme
   ci-dessus dans le client.

### Autres clients
- **Cursor** (`.cursor/mcp.json`) / **VS Code + Copilot** (`.vscode/mcp.json`) : `"url": "…/mcp"` + en-tête
  `Authorization`.
- **Test / débogage** : `npx @modelcontextprotocol/inspector` puis URL `http://localhost:8765/mcp` et en-tête Bearer.

### Assistants sans MCP natif
Un assistant qui ne parle pas MCP ne peut pas appeler ZLCompta directement. Il faut passer par un client ou un agent
qui, lui, supporte MCP (Claude Code, Cline, n8n, LibreChat…) et utilise le modèle de votre choix. Ne contournez pas en
exposant l'API principale : elle n'est pas authentifiée.

## 6. Tests

```bash
cd backend && rm -f data/zlcompta.db* && .venv/bin/python -m pytest -q tests/test_mcp_server.py
```

## Sources

- [Mistral — Connecteurs MCP](https://docs.mistral.ai/le-chat/knowledge-integrations/connectors/mcp-connectors)
- [Google — Applications personnalisées dans Gemini](https://support.google.com/gemini/answer/17209137)
- [OpenAI — ChatGPT Developer mode](https://developers.openai.com/api/docs/guides/developer-mode)
- [Z.ai — Appel MCP](https://docs.z.ai/guides/capabilities/mcp-call)
- [SDK Python MCP v2](https://py.sdk.modelcontextprotocol.io/v2/migration/)
