#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP_NAME="ZLCompta"
APP_VERSION="${ZLCOMPTA_VERSION:-$(tr -d '[:space:]' < "$ROOT_DIR/backend/VERSION")}"
ARCH="$(uname -m)"

# Distribution sans avertissement (compte Apple Developer requis) :
#   ZLCOMPTA_SIGN_IDENTITY   « Developer ID Application: Nom (EQUIPE) »
#   ZLCOMPTA_NOTARY_PROFILE  profil créé une fois avec : xcrun notarytool store-credentials
# Sans ces variables, l'application est signée localement : macOS demande une confirmation à la première ouverture.
SIGN_IDENTITY="${ZLCOMPTA_SIGN_IDENTITY:-}"
NOTARY_PROFILE="${ZLCOMPTA_NOTARY_PROFILE:-}"
if [[ -n "$NOTARY_PROFILE" && "$SIGN_IDENTITY" != "Developer ID Application:"* ]]; then
  echo "Erreur: la notarisation exige ZLCOMPTA_SIGN_IDENTITY=« Developer ID Application: … »" >&2
  exit 1
fi

BUILD_DIR="$ROOT_DIR/build"
DIST_DIR="$ROOT_DIR/dist"
PYINSTALLER_DIST="$BUILD_DIR/pyinstaller-dist/zlcompta-backend"

SKIP_PYINSTALLER=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-pyinstaller)
      SKIP_PYINSTALLER=1
      shift
      ;;
    --version)
      if [[ $# -lt 2 ]]; then
        echo "Erreur: --version requiert une valeur (ex: --version 1.2.3)" >&2
        exit 1
      fi
      APP_VERSION="$2"
      shift 2
      ;;
    --version=*)
      APP_VERSION="${1#--version=}"
      shift
      ;;
    *)
      shift
      ;;
  esac
done

APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"
DMG_PATH="$DIST_DIR/${APP_NAME}-${APP_VERSION}-macOS-${ARCH}.dmg"
SHA256_PATH="${DMG_PATH}.sha256"

echo "==> [1/6] Build production du frontend React/Vite..."
npm run build --prefix "$ROOT_DIR/frontend"

if [[ "$SKIP_PYINSTALLER" -eq 0 ]] || [[ ! -x "$PYINSTALLER_DIST/zlcompta-backend" ]]; then
  echo "==> [2/6] Empaquetage autonome du backend Python (PyInstaller)..."
  PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-/tmp/pyinstaller-cache}" \
  "$ROOT_DIR/backend/.venv/bin/pyinstaller" \
    --noconfirm \
    --clean \
    --distpath "$BUILD_DIR/pyinstaller-dist" \
    --workpath "$BUILD_DIR/pyinstaller-work" \
    "$ROOT_DIR/packaging/macos/zlcompta-backend.spec"
else
  echo "==> [2/6] Réutilisation du bundle PyInstaller existant."
fi

echo "==> [3/6] Assemblage de ${APP_NAME}.app..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS"
mkdir -p "$APP_BUNDLE/Contents/Resources/frontend"
mkdir -p "$APP_BUNDLE/Contents/Resources/backend"
mkdir -p "$APP_BUNDLE/Contents/Resources/bundled_data/millesimes"
mkdir -p "$APP_BUNDLE/Contents/Resources/bin"

cp "$ROOT_DIR/packaging/macos/Info.plist" "$APP_BUNDLE/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $APP_VERSION" "$APP_BUNDLE/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $APP_VERSION" "$APP_BUNDLE/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :ZLPublisherKey $(tr -d '[:space:]' < "$ROOT_DIR/packaging/cle-publication.txt")" "$APP_BUNDLE/Contents/Info.plist"

echo "==> [4/6] Génération de l'icône AppIcon.icns et compilation de l'enveloppe native Swift + OCR Vision..."
"$ROOT_DIR/backend/.venv/bin/python" \
  "$ROOT_DIR/packaging/macos/generate_icon.py" \
  "$APP_BUNDLE/Contents/Resources/AppIcon.icns"

mkdir -p /tmp/swift-module-cache
swiftc -O \
  -target "${ARCH}-apple-macos13.0" \
  -module-cache-path /tmp/swift-module-cache \
  -framework Cocoa \
  -framework WebKit \
  "$ROOT_DIR/packaging/macos/ZLComptaApp.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/${APP_NAME}"
chmod +x "$APP_BUNDLE/Contents/MacOS/${APP_NAME}"

swiftc -O \
  -target "${ARCH}-apple-macos13.0" \
  -module-cache-path /tmp/swift-module-cache \
  -framework Vision \
  -framework PDFKit \
  -framework AppKit \
  "$ROOT_DIR/backend/app/services/vision_ocr.swift" \
  -o "$APP_BUNDLE/Contents/Resources/bin/zlcompta-vision-ocr"
chmod +x "$APP_BUNDLE/Contents/Resources/bin/zlcompta-vision-ocr"

# Copier frontend compilé, backend autonome et millésimes JSON de référence
cp -R "$ROOT_DIR/frontend/dist/"* "$APP_BUNDLE/Contents/Resources/frontend/"
cp -R "$PYINSTALLER_DIST/"* "$APP_BUNDLE/Contents/Resources/backend/"
chmod +x "$APP_BUNDLE/Contents/Resources/backend/zlcompta-backend"

if [[ -d "$ROOT_DIR/backend/data/millesimes" ]]; then
  cp -R "$ROOT_DIR/backend/data/millesimes/"* "$APP_BUNDLE/Contents/Resources/bundled_data/millesimes/"
fi
printf '%s' "$APP_VERSION" > "$APP_BUNDLE/Contents/Resources/bundled_data/VERSION"
if [[ -d "$ROOT_DIR/backend/data/edi" ]]; then
  mkdir -p "$APP_BUNDLE/Contents/Resources/bundled_data/edi"
  cp -R "$ROOT_DIR/backend/data/edi/"* "$APP_BUNDLE/Contents/Resources/bundled_data/edi/"
fi

if [[ -n "$SIGN_IDENTITY" ]]; then
  echo "==> [5/6] Signature avec le certificat : $SIGN_IDENTITY"
  "$ROOT_DIR/packaging/macos/sign_app.sh" "$APP_BUNDLE" "$SIGN_IDENTITY"
else
  echo "==> [5/6] Signature locale (aucun certificat fourni)..."
  codesign --force --deep --sign - "$APP_BUNDLE"
fi

echo "==> [6/6] Création de l'installateur DMG : $DMG_PATH"
DMG_STAGING="$BUILD_DIR/dmg-staging"
DMG_RW="$BUILD_DIR/${APP_NAME}-${APP_VERSION}-rw.dmg"
rm -rf "$DMG_STAGING" "$DMG_RW" "$DMG_PATH"
mkdir -p "$DMG_STAGING"
cp -R "$APP_BUNDLE" "$DMG_STAGING/${APP_NAME}.app"
ln -s /Applications "$DMG_STAGING/Applications"
cp "$ROOT_DIR/packaging/macos/README_INSTALL.txt" "$DMG_STAGING/LISEZ-MOI.txt"
cp "$APP_BUNDLE/Contents/Resources/AppIcon.icns" "$DMG_STAGING/.VolumeIcon.icns"

hdiutil create \
  -volname "${APP_NAME} ${APP_VERSION}" \
  -srcfolder "$DMG_STAGING" \
  -ov \
  -format UDRW \
  "$DMG_RW"

ATTACH_OUT="$(hdiutil attach -readwrite -noverify -noautoopen "$DMG_RW")"
MOUNT_DIR="$(echo "$ATTACH_OUT" | awk -F'\t' '/\/Volumes\// {print $NF; exit}')"
if [[ -n "$MOUNT_DIR" && -d "$MOUNT_DIR" ]]; then
  /usr/bin/SetFile -a C "$MOUNT_DIR" || true
  /usr/bin/SetFile -a V "$MOUNT_DIR/.VolumeIcon.icns" || true
  hdiutil detach "$MOUNT_DIR" -quiet || hdiutil detach "$MOUNT_DIR" -force -quiet || true
fi

hdiutil convert "$DMG_RW" -format UDZO -imagekey zlib-level=9 -o "$DMG_PATH"
rm -rf "$DMG_STAGING" "$DMG_RW"

swift -module-cache-path /tmp/swift-module-cache -e 'import AppKit
let args = CommandLine.arguments
if args.count >= 3, let icon = NSImage(contentsOfFile: args[1]) {
    _ = NSWorkspace.shared.setIcon(icon, forFile: args[2], options: [])
}' "$APP_BUNDLE/Contents/Resources/AppIcon.icns" "$DMG_PATH" 2>/dev/null || true

if [[ -n "$SIGN_IDENTITY" ]]; then
  codesign --force --timestamp --sign "$SIGN_IDENTITY" "$DMG_PATH"
fi
if [[ -n "$NOTARY_PROFILE" ]]; then
  echo "==> Notarisation par Apple (quelques minutes)..."
  xcrun notarytool submit "$DMG_PATH" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG_PATH"  # échoue si Apple a refusé le fichier
  spctl --assess --type open --context context:primary-signature --verbose "$DMG_PATH"
fi

(cd "$DIST_DIR" && shasum -a 256 "$(basename "$DMG_PATH")" > "$(basename "$SHA256_PATH")")

echo ""
echo "============================================================"
echo "Build terminé avec succès !"
echo "  Version     : $APP_VERSION"
echo "  Application : $APP_BUNDLE"
echo "  Installateur: $DMG_PATH"
echo "  Empreinte   : $SHA256_PATH"
echo "============================================================"
