#!/bin/zsh
# Installe le modèle v9 (Q4_K_M, Q6_K ou Q8_0) dans Ollama sans écraser les autres quantifications,
# puis lance l'évaluation et le test de bout en bout dans l'application.
# Usage : ./installer_v9.sh /chemin/vers/zlcompta-saisie-v9.Q8_0.gguf
set -e
ICI="${0:A:h}"
GGUF="${1:-$HOME/Downloads/zlcompta-saisie-v9.Q4_K_M.gguf}"
[[ -f "$GGUF" ]] || { echo "GGUF introuvable : $GGUF"; exit 1; }

BASENAME="${GGUF:t}"
UPPER_NAME="${BASENAME:u}"

if [[ "$UPPER_NAME" == *Q8_0* ]]; then
  MODEL_NAME="zlcompta-saisie-v9-q8"
  TARGET_GGUF="zlcompta-saisie-v9.Q8_0.gguf"
  DEST="$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v9-q8-gguf"
elif [[ "$UPPER_NAME" == *Q6_K* ]]; then
  MODEL_NAME="zlcompta-saisie-v9-q6"
  TARGET_GGUF="zlcompta-saisie-v9.Q6_K.gguf"
  DEST="$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v9-q6-gguf"
else
  MODEL_NAME="zlcompta-saisie-v9"
  TARGET_GGUF="zlcompta-saisie-v9.Q4_K_M.gguf"
  DEST="$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v9-gguf"
fi

mkdir -p "$DEST"
[[ "$GGUF" -ef "$DEST/$TARGET_GGUF" ]] || mv "$GGUF" "$DEST/$TARGET_GGUF"
sed "s|^FROM .*|FROM ./$TARGET_GGUF|" "$ICI/Modelfile.v9" > "$DEST/Modelfile"

cd "$DEST" && ollama create "$MODEL_NAME" -f Modelfile
echo "Modèle $MODEL_NAME installé ($TARGET_GGUF). Évaluation (quelques minutes)…"
python3 "$ICI/evaluer.py" --modele "$MODEL_NAME" --limite 120
echo "Test de bout en bout dans l'application (base temporaire)…"
cd "$ICI/../backend" && .venv/bin/python "$ICI/tester_application.py" --modele "$MODEL_NAME"
