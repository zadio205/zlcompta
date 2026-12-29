# Skills ZLCompta : un mode d'emploi par mission

Chaque dossier contient un `SKILL.md` : la méthode qu'un assistant (Claude, Codex…) suit pour mener une mission comptable à travers
le [connecteur IA](../docs/MCP.md). Le skill décrit la méthode, ZLCompta fait les calculs et les contrôles, l'humain valide.

| Skill | Mission | Droits de la clé |
|---|---|---|
| [`zlcompta-lettrage`](zlcompta-lettrage/SKILL.md) | Lettrer 401, 411 et 471 sans forcer les cas douteux | saisie |
| [`zlcompta-pointage`](zlcompta-pointage/SKILL.md) | Pointer le 512 avec le relevé et prouver l'écart | révision (+ saisie pour les frais oubliés) |
| [`zlcompta-suspens-471`](zlcompta-suspens-471/SKILL.md) | Apurer le compte d'attente, preuve à l'appui | saisie, révision |
| [`zlcompta-pieces-manquantes`](zlcompta-pieces-manquantes/SKILL.md) | Lister les justificatifs absents et préparer la demande au client | lecture (+ saisie pour rattacher, révision pour la question) |
| [`zlcompta-saisie-factures`](zlcompta-saisie-factures/SKILL.md) | Saisir en brouillard les factures de la GED, sans doublon | saisie |
| [`zlcompta-recherche-facture`](zlcompta-recherche-facture/SKILL.md) | « Trouve-moi la facture de tel montant, tel fournisseur ou client » | lecture |
| [`zlcompta-relances`](zlcompta-relances/SKILL.md) | Balance âgée et relances clients | lecture (+ révision pour la note) |
| [`zlcompta-controle-tva`](zlcompta-controle-tva/SKILL.md) | Taux, cadrage et TVA déductible à risque | lecture (+ révision pour la note) |
| [`zlcompta-tva-a-payer`](zlcompta-tva-a-payer/SKILL.md) | « Combien de TVA dois-je payer ce mois-ci ? » | lecture |
| [`zlcompta-echeances-fiscales`](zlcompta-echeances-fiscales/SKILL.md) | « Quelles échéances fiscales arrivent, et combien ? » | lecture |
| [`zlcompta-tresorerie`](zlcompta-tresorerie/SKILL.md) | « Où en est ma trésorerie, et dans 30 jours ? » | lecture |
| [`zlcompta-evolution-resultat`](zlcompta-evolution-resultat/SKILL.md) | « Pourquoi mon résultat a baissé ? » | lecture |
| [`zlcompta-dividendes`](zlcompta-dividendes/SKILL.md) | « Combien puis-je verser en dividendes ? » | lecture |
| [`zlcompta-revision-cycle`](zlcompta-revision-cycle/SKILL.md) | Réviser un cycle et documenter les conclusions | révision |
| [`zlcompta-inventaire`](zlcompta-inventaire/SKILL.md) | CCA, FNP, FAE, PCA et extournes | saisie |
| [`zlcompta-immobilisations`](zlcompta-immobilisations/SKILL.md) | Fiches manquantes, dotations, rapprochement avec les comptes 2 et 28 | saisie |
| [`zlcompta-emprunts`](zlcompta-emprunts/SKILL.md) | Justifier le 164, régulariser les échéances, passer les intérêts courus | saisie |
| [`zlcompta-credit-bail`](zlcompta-credit-bail/SKILL.md) | Loyers du 612 sans doublon, engagements pour l'annexe | saisie |
| [`zlcompta-fec`](zlcompta-fec/SKILL.md) | Dire si le FEC peut être remis, et quoi corriger | lecture |
| [`zlcompta-resultat-fiscal`](zlcompta-resultat-fiscal/SKILL.md) | « Combien est le résultat fiscal ? », avec son explication | lecture |
| [`zlcompta-preparation-liasse`](zlcompta-preparation-liasse/SKILL.md) | Préparer la liasse et l'annexe | saisie |
| [`zlcompta-liasse`](zlcompta-liasse/SKILL.md) | Vérifier la liasse et l'annexe avant dépôt | saisie (lecture pour une relecture) |
| [`zlcompta-crm`](zlcompta-crm/SKILL.md) | Revue du pipeline du cabinet et prochaines actions | révision |
| [`zlcompta-import-paie`](zlcompta-import-paie/SKILL.md) | Adapter et importer un fichier de paie TXT ou CSV de tout logiciel | saisie |
| [`zlcompta-import-immobilisations`](zlcompta-import-immobilisations/SKILL.md) | Adapter et importer un fichier d'immobilisations, colonnes absentes comprises | saisie |
| [`zlcompta-import-banque`](zlcompta-import-banque/SKILL.md) | Adapter et importer un relevé TXT ou CSV de toute banque | saisie |
| [`zlcompta-controle-cloture`](zlcompta-controle-cloture/SKILL.md) | Dire si le dossier est prêt à clôturer, sans rien modifier | lecture |

Pas de skill pour la télétransmission EDI ni pour le calcul des bulletins : le connecteur n'a pas d'outil pour ces missions.

## Installer

1. Reliez votre assistant à ZLCompta avec le bouton **Connecteur IA** de l'application.
2. Ajoutez le skill : dans Claude, importez le dossier du skill depuis les réglages ; dans Codex, copiez-le dans `.agents/skills/`.
3. Demandez par exemple : « Lettre les fournisseurs du dossier Atelier Pistache pour 2025 ».

Ces skills sont distincts de `.agents/skills/`, qui sert au développement du logiciel.

## Tester

`cd backend && python -m pytest tests/test_skills.py tests/test_skills_questions.py tests/test_skills_pilotage.py` vérifie que chaque skill ne cite que des outils et des paramètres existants,
puis rejoue les missions sur le dossier de démonstration.
