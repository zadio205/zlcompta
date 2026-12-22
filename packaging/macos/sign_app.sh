#!/usr/bin/env bash
# Signe ZLCompta.app fichier par fichier, du plus profond au plus externe, comme Apple l'exige pour la notarisation.
# Usage : sign_app.sh <ZLCompta.app> <identité>   (l'identité « - » donne une signature locale, sans certificat)
set -euo pipefail
APP="$1"
IDENTITY="$2"
ENTITLEMENTS="${ZLCOMPTA_ENTITLEMENTS:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/entitlements.plist}"
OPTIONS=(--force --options runtime --sign "$IDENTITY")
[[ "$IDENTITY" == "-" ]] || OPTIONS+=(--timestamp)

# Bibliothèques, puis programmes : seuls les programmes portent les autorisations
LIBRARIES=()
PROGRAMS=()
while IFS= read -r -d '' FILE; do
  case "$(file -b "$FILE")" in
    *Mach-O*executable*) PROGRAMS+=("$FILE") ;;
    *Mach-O*) LIBRARIES+=("$FILE") ;;
  esac
done < <(find "$APP/Contents" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \) -print0)
codesign "${OPTIONS[@]}" "${LIBRARIES[@]}"
while IFS= read -r -d '' FRAMEWORK; do
  codesign "${OPTIONS[@]}" "$FRAMEWORK"
done < <(find "$APP/Contents" -type d -name '*.framework' -print0)
codesign "${OPTIONS[@]}" --entitlements "$ENTITLEMENTS" "${PROGRAMS[@]}"
codesign "${OPTIONS[@]}" --entitlements "$ENTITLEMENTS" "$APP"
codesign --verify --deep --strict "$APP"
echo "    ${#LIBRARIES[@]} bibliothèques et ${#PROGRAMS[@]} programmes signés."
