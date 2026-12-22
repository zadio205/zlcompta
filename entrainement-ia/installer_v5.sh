#!/bin/zsh
# Installe le modèle v5 dans Ollama puis lance l'évaluation comparative v4 / v5.
# Usage : ./installer_v5.sh /chemin/vers/zlcompta-saisie-v5.Q4_K_M.gguf
set -e
ICI="${0:A:h}"
GGUF="${1:-$HOME/Downloads/zlcompta-saisie-v5.Q4_K_M.gguf}"
[[ -f "$GGUF" ]] || { echo "GGUF introuvable : $GGUF"; exit 1; }
DEST="$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v5-gguf"
mkdir -p "$DEST"
[[ "$GGUF" -ef "$DEST/zlcompta-saisie-v5.Q4_K_M.gguf" ]] || mv "$GGUF" "$DEST/zlcompta-saisie-v5.Q4_K_M.gguf"
cp "$ICI/Modelfile.v5" "$DEST/Modelfile"
cd "$DEST" && ollama create zlcompta-saisie-v5 -f Modelfile
echo "Modèle installé. Évaluation (quelques minutes)…"
python3 "$ICI/evaluer.py" --modele zlcompta-saisie-v5 --limite 120
