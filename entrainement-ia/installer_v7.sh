#!/bin/zsh
# Installe le modèle v7 dans Ollama puis lance l'évaluation comparative v5 / v7.
# Usage : ./installer_v7.sh /chemin/vers/zlcompta-saisie-v7.Q4_K_M.gguf
set -e
ICI="${0:A:h}"
GGUF="${1:-$HOME/Downloads/zlcompta-saisie-v7.Q4_K_M.gguf}"
[[ -f "$GGUF" ]] || { echo "GGUF introuvable : $GGUF"; exit 1; }
DEST="$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v7-gguf"
mkdir -p "$DEST"
[[ "$GGUF" -ef "$DEST/zlcompta-saisie-v7.Q4_K_M.gguf" ]] || mv "$GGUF" "$DEST/zlcompta-saisie-v7.Q4_K_M.gguf"
cp "$ICI/Modelfile.v7" "$DEST/Modelfile"
cd "$DEST" && ollama create zlcompta-saisie-v7 -f Modelfile
echo "Modèle installé. Évaluation (quelques minutes)…"
python3 "$ICI/evaluer.py" --modele zlcompta-saisie-v7 --limite 120
echo "Test de bout en bout dans l'application (base temporaire)…"
cd "$ICI/../backend" && .venv/bin/python "$ICI/tester_application.py" --modele zlcompta-saisie-v7
