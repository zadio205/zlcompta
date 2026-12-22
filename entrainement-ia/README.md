# Entraînement de l'IA ZLCompta (zlcompta-saisie v9)

Ce dossier affine le modèle local `zlcompta-saisie` (Qwen3.5-4B) pour qu'il utilise **toutes les fonctions de l'agent ZLCompta** dans les conditions réelles de l'application :

- les 22 outils, dont 4 de veille ;
- le prompt système de production ;
- l'appel à Ollama avec `think=false`.

## Ce que le modèle apprend

| Famille | Exemples | Contenu |
| --- | ---: | --- |
| Saisie d'écritures | ~1 300 | Achats, ventes, TVA non récupérable (véhicules de tourisme, cadeaux, hôtels), immobilisations, intracommunautaire, avoirs, banque, paie, liquidation de TVA, dotations. Taux DOM et franchise en base. Refus des devis. Questions quand une information manque. Proposition d'écriture puis « oui, enregistre ». |
| Lecture du dossier | ~540 | Les 12 outils de lecture : balance, grand livre, états financiers, anomalies, TVA, banque, tiers, immobilisations, GED, liasse, portefeuille, fiche. |
| Révision | ~220 | CCA, PCA, FNP, FAE, provisions et reclassements, avec extourne. CCA et PCA souvent données par dates (le modèle compte lui-même les mois). |
| Fiabilité | ~300 | Écriture dictée déséquilibrée (écart signalé, rien d'enregistré), demande sans pièce ni montants (questions, aucune invention), exercice absent du dossier, refus d'un outil expliqué sans relancer le même appel. |
| Actions | ~240 | Lettrage, règles bancaires, navigation, recherche INSEE. |
| Enchaînements | ~150 | Plusieurs outils dans un même tour, par exemple résultat, puis TVA, puis anomalies. |
| Veille réglementaire | ~750 | Recherche dans la veille locale, dernières actualités, recherche et lecture sur les sites officiels. Le modèle cite la source avec son titre, sa date et son lien, et privilégie l'information la plus récente. Il reconnaît honnêtement quand aucune source n'existe. |
| Garde-fous | ~150 | Sans dossier actif ; hors périmètre ; pas de suppression, de validation ni de conseil en investissement. |
| JSON sans outils | ~500 | Affinage OCR des factures (prompt exact de la GED) et format JSON de la v4. Le modèle ne doit pas les oublier. |

Les résultats d'outils ne sont pas inventés : le générateur exécute réellement chaque outil de ZLCompta sur des dossiers de démonstration. Ces dossiers sont créés dans une base temporaire, jamais dans votre base. Chaque résultat est ensuite tronqué à 6 000 caractères, comme dans l'application. Les réponses de l'assistant ne reprennent que des chiffres visibles dans ces résultats.

## Format exact d'Ollama (important)

Ollama 0.40 ne transmet pas les schémas d'outils tels quels : il **trie par ordre alphabétique les `properties`** de chaque schéma avant de construire le prompt. Une ligne d'écriture y apparaît donc comme `account_num, credit, debit, line_label`. La v5, entraînée sur l'ordre d'origine (`… debit, credit`), se trompait de colonne une fois en production : 401 et 706 au débit, écriture refusée. La v6 est entraînée sur ce format exact, vérifié au nombre de tokens près contre le prompt réel d'Ollama :

- `outils.json` contient les schémas aux propriétés triées ;
- les arguments des appels suivent l'ordre qu'Ollama réinjecte dans l'historique : paramètres requis d'abord, objets imbriqués triés.

## Historique des versions (tests du 20-21/12/2026)

| Version | Test dans l'application | Point faible |
| --- | --- | --- |
| v5 | 23/30 | ordre des colonnes d'Ollama : saisie refusée |
| v6 | 30/31 | CCA calculée par dates : mois mal comptés |
| v7 | 30/31 | saisit une pièce ambiguë (HT/TTC inconnu) au lieu de demander (1/8 en évaluation) |
| v8 | 30/31, puis 8/8 sur les documents | « payée le 1er octobre pour 12 mois » : période mal lue, refusée par ZLCompta ; tutoie et ne rédige pas l'analyse des notes |
| v9 | 39/40 (dont 8/8 documents), 0 hallucination ; éval. 120 ex. : bon outil 96,6 % (v8 : 94,3 %), pas d'outil quand il ne faut pas 100 % (v8 : 88,2 %) | « payée le 1er octobre pour 12 mois » : fin de période encore mal lue (refusée par ZLCompta) ; arguments de saisie exacts 18/23 |

Depuis la v7, **ZLCompta calcule lui-même la part reportée des CCA/PCA** : l'outil `post_revision_od` reçoit `montant_total`, `debut_periode` et `duree_mois` (ou `fin_periode`) et renvoie le détail du calcul. Si le modèle fournit aussi une part qui contredit la période, rien n'est passé et l'incohérence est renvoyée au modèle.

## Documents PDF, Excel et Word (depuis la v9)

L'outil `generer_document` produit le bilan, le compte de résultat, les SIG, les états de synthèse, la balance, le grand livre, la TVA, la liasse, le registre des immobilisations et la **note de synthèse**, au format PDF, Excel (xlsx) ou Word (docx). ZLCompta calcule tout le contenu ; le modèle ne choisit que le document et le format. Le lien n'est jamais transmis au modèle : un bouton de téléchargement s'affiche sous sa réponse (fichiers conservés 7 jours dans `documents_ia/`).

Pour la note de synthèse, le modèle peut rédiger le commentaire après avoir lu `get_indicateurs_gestion` (indicateurs N/N-1, ratios, points d'attention) : ZLCompta refuse le document si un chiffre du commentaire n'existe pas dans ces indicateurs. Sans commentaire, ZLCompta rédige lui-même un commentaire factuel.

## Étapes

### 1. (Optionnel) Rafraîchir les sources de veille et régénérer les données

```bash
cd backend && .venv/bin/python ../entrainement-ia/capturer_sources.py
```

```bash
cd backend && .venv/bin/python ../entrainement-ia/generer_dataset.py
```

```bash
cd entrainement-ia/sortie && zip -9 zlcompta-v9-donnees.zip train.jsonl eval.jsonl outils.json stats.json
```

Le zip est déjà prêt dans `sortie/zlcompta-v9-donnees.zip` (2 Mo).

### 2. Entraîner sur Google Colab

1. Ouvrez `zlcompta_v9_colab.ipynb` dans Colab (*Fichier → Importer un notebook*).
2. Choisissez un GPU **L4 ou A100**, ce qui demande Colab Pro. Le T4 gratuit est trop juste : avec le prompt système et les outils, chaque exemple fait 4 200 tokens en moyenne.
3. Déposez `zlcompta-v9-donnees.zip` dans `Mon Drive/zlcompta-v9/`. Vous pouvez aussi l'envoyer quand le notebook le demande.
4. Lancez *Exécution → Tout exécuter*. Comptez environ 1 h sur A100, ou 2 h 30 à 3 h sur L4.
5. Récupérez `zlcompta-saisie-v9.Q4_K_M.gguf` (2,8 Go) dans `Mon Drive/zlcompta-v9/`.

Réglages choisis :

- **1 époque**, avec un taux d'apprentissage de 1e-4. La v4 avait sur-appris en 2 époques (perte de 0,002).
- **LoRA 16 bits**, rang 32. Unsloth déconseille le QLoRA 4 bits pour Qwen3.5.
- La perte ne porte que sur les tours de l'assistant : appels d'outils et réponses.

### 3. Installer et évaluer dans ZLCompta

```bash
./entrainement-ia/installer_v9.sh ~/Downloads/zlcompta-saisie-v9.Q4_K_M.gguf
```

Le script crée le modèle Ollama `zlcompta-saisie-v9`, lance l'évaluation, puis le test de bout en bout dans l'application. Pour comparer avec la v5 :

```bash
python3 entrainement-ia/evaluer.py --modele zlcompta-saisie-v5 --limite 120
```

Ensuite, dans ZLCompta, ouvrez le panneau de l’assistant IA, choisissez le fournisseur Ollama puis le modèle `zlcompta-saisie-v9:latest`, détecté automatiquement.

## Évaluation (`evaluer.py`)

Le script rejoue les conversations mises de côté et mesure :

- le choix du bon outil ;
- l'exactitude des arguments : écriture équilibrée avec les mêmes comptes et montants, type et montant de l'OD, page ;
- l'absence d'outil quand il faut répondre directement ;
- les montants repris dans la réponse finale ;
- la citation des sources de veille ;
- l'exactitude des JSON.

Le rapport détaillé est écrit dans `sortie/rapport_eval_<modele>.json`.

## Test dans l'application (`tester_application.py`)

`evaluer.py` appelle Ollama directement. `tester_application.py` passe au contraire par la vraie route `POST /api/ai/chat` de ZLCompta, sur une base temporaire alimentée comme pour le jeu de données, avec la veille locale et la recherche web réelle. Une trentaine de scénarios couvrent la saisie, la lecture, la fiabilité, la révision, la banque, la navigation, la veille, les enchaînements et la lecture de facture. Pour chacun, le script vérifie :

- les outils appelés ;
- l'effet réel en base (écriture créée, équilibrée, bons comptes et montants ; règle créée) ;
- les **hallucinations** : tout montant ou lien cité dans la réponse doit apparaître dans un résultat d'outil ou dans la question.

```bash
cd backend && .venv/bin/python ../entrainement-ia/tester_application.py --modele zlcompta-saisie-v9
```

Le rapport est écrit dans `sortie/test_application_<modele>.json`.

## Fichiers

- `capturer_sources.py` : capture le corpus de veille et des pages officielles. Le résultat est dans `donnees/`.
- `scenarios_saisie.py` : moteur de scénarios comptables. Il vérifie l'équilibre et les comptes PCG à 6 chiffres.
- `rendus.py` : réponses rédigées à partir des résultats réels des outils.
- `generer_dataset.py` : générateur du jeu de données. Il écrit dans `sortie/`, qui est ignoré par git.
- `zlcompta_v9_colab.ipynb` : notebook d'entraînement Unsloth avec export GGUF.
- `evaluer.py`, `tester_application.py`, `Modelfile.v9`, `installer_v9.sh` : évaluation, test dans l'application et installation dans Ollama. Les fichiers `*v5*`, `*v6*` et `*v7*` restent pour mémoire.

## Améliorer la qualité sans changer de base (`Qwen3.5-4B`)

### Option rapide (~5 min, sans réentraînement) : re-exporter la v9 en `Q8_0` ou `Q6_K`
- `Modelfile.v9` inclut désormais un décodage cadré (`temperature 0.1`, `top_p 0.8`, `top_k 20`, `repeat_penalty 1.05`, `num_ctx 16384`).
- Ouvrez `zlcompta_v9_reexport_q8_colab.ipynb` sur Colab avec votre adaptateur `zlcompta-saisie-v9-lora.zip` pour exporter `zlcompta-saisie-v9.Q8_0.gguf` (~4,5 Go, quasi sans perte vs FP16) ou `Q6_K` (~3,5 Go), puis :

```bash
./entrainement-ia/installer_v9.sh ~/Downloads/zlcompta-saisie-v9.Q8_0.gguf
```

### Option complète : `v10` (même base `unsloth/Qwen3.5-4B`)
Le jeu de données `sortie/zlcompta-v10-donnees.zip` intègre les retours d'outils enrichis (`resultat_fiscal`, `is_brut`, `solde_is_a_payer`, `total_debit`/`total_credit`, `lines` d'OD `408100`/`418100`, `tva_rate`, `leasings`), plus davantage d'exemples CCA/PCA exprimés par durée naturelle.
1. Ouvrez `zlcompta_v10_colab.ipynb` sur Colab (L4/A100) avec `zlcompta-v10-donnees.zip` (`RANG=32, ALPHA=64`, `EPOQUES=1.5`, `LR=5e-5`, `load_best_model_at_end=True`, export `Q8_0` par défaut).
2. Installez et évaluez (`installer_v10.sh` déplace le `.gguf` sans le dupliquer, supprime automatiquement `zlcompta-saisie-v9` d'Ollama et ses dossiers GGUF v9, puis bascule ZLCompta sur `zlcompta-saisie-v10:latest` si le backend local est lancé) :

```bash
./entrainement-ia/installer_v10.sh ~/Downloads/zlcompta-saisie-v10.Q8_0.gguf
```
