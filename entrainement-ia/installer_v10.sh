#!/bin/zsh
# Installe le modèle v10 (Q8_0, Q6_K ou Q4_K_M) dans Ollama, supprime proprement la v9
# (Ollama + dossiers GGUF v9), bascule ZLCompta sur zlcompta-saisie-v10:latest,
# puis lance l'évaluation et le test applicatif.
# Usage : ./installer_v10.sh /chemin/vers/zlcompta-saisie-v10.Q8_0.gguf
set -e
ICI="${0:A:h}"
GGUF="${1:-$HOME/Downloads/zlcompta-saisie-v10.Q8_0.gguf}"
[[ -f "$GGUF" ]] || { echo "GGUF introuvable : $GGUF"; exit 1; }
DEST="$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v10-gguf"
mkdir -p "$DEST"
[[ "$GGUF" -ef "$DEST/zlcompta-saisie-v10.gguf" ]] || mv "$GGUF" "$DEST/zlcompta-saisie-v10.gguf"
cp "$ICI/Modelfile.v10" "$DEST/Modelfile"
cd "$DEST" && ollama create zlcompta-saisie-v10 -f Modelfile

echo "Suppression des anciens modèles et fichiers GGUF v9…"
for m in zlcompta-saisie-v9 zlcompta-saisie-v9-q6 zlcompta-saisie-v9-q8; do
  ollama rm "$m" 2>/dev/null || true
done
rm -rf \
  "$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v9-gguf" \
  "$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v9-q6-gguf" \
  "$HOME/Downloads/zlcompta-saisie/zlcompta-saisie-v9-q8-gguf"

# Bascule la configuration active de ZLCompta sur la v10 si le backend local est démarré
curl -sf -X PUT http://127.0.0.1:8000/api/ai/config \
  -H "Content-Type: application/json" \
  -d '{"provider_type":"ollama","base_url":"http://127.0.0.1:11434","model_name":"zlcompta-saisie-v10:latest","temperature":0.1,"use_ai_for_ocr":true}' \
  >/dev/null || true

echo "Modèle zlcompta-saisie-v10 installé (v9 supprimée). Évaluation (quelques minutes)…"
python3 "$ICI/evaluer.py" --modele zlcompta-saisie-v10 --limite 120
echo "Test de bout en bout dans l'application (base temporaire)…"
cd "$ICI/../backend" && .venv/bin/python "$ICI/tester_application.py" --modele zlcompta-saisie-v10
