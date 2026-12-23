# Skills ZLCompta : un mode d'emploi par mission

Chaque dossier contient un `SKILL.md` : la méthode qu'un assistant (Claude, Codex…) suit pour mener une mission comptable à travers
le [connecteur IA](../docs/MCP.md). Le skill décrit la méthode, ZLCompta fait les calculs et les contrôles, l'humain valide.

| Skill | Mission | Droits de la clé |
|---|---|---|
| [`zlcompta-lettrage`](zlcompta-lettrage/SKILL.md) | Lettrer 401, 411 et 471 sans forcer les cas douteux | saisie |
| [`zlcompta-pointage`](zlcompta-pointage/SKILL.md) | Pointer le 512 avec le relevé et prouver l'écart | révision (+ saisie pour les frais oubliés) |

## Installer

1. Reliez votre assistant à ZLCompta avec le bouton **Connecteur IA** de l'application.
2. Ajoutez le skill : dans Claude, importez le dossier du skill depuis les réglages ; dans Codex, copiez-le dans `.agents/skills/`.
3. Demandez par exemple : « Lettre les fournisseurs du dossier Atelier Pistache pour 2025 ».

Ces skills sont distincts de `.agents/skills/`, qui sert au développement du logiciel.

## Tester

`cd backend && python -m pytest tests/test_skills.py` vérifie que chaque skill ne cite que des outils et des paramètres existants,
puis rejoue les missions sur le dossier de démonstration.
