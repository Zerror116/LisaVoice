#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-.venv/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Python interpreter not found: $PYTHON_BIN" >&2
  exit 1
fi

"$PYTHON_BIN" -m pip install -U pip
"$PYTHON_BIN" -m pip install -e ".[desktop,packaging,wake,ai,security,browser_automation,automation,ocr]"

rm -rf build dist

"$PYTHON_BIN" -m PyInstaller \
  --noconfirm \
  --clean \
  "packaging/pyinstaller/LisaVoice.macos.spec"

APP_PATH="dist/LisaVoice.app"
if [[ ! -d "$APP_PATH" ]]; then
  ALT_APP_PATH="dist/LisaVoice/LisaVoice.app"
  if [[ -d "$ALT_APP_PATH" ]]; then
    APP_PATH="$ALT_APP_PATH"
  else
    echo "Build failed: app bundle not found at dist/LisaVoice.app or dist/LisaVoice/LisaVoice.app" >&2
    exit 1
  fi
fi

if [[ -n "${APPLE_SIGN_IDENTITY:-}" ]]; then
  codesign --force --deep --options runtime --sign "$APPLE_SIGN_IDENTITY" "$APP_PATH"
fi

DMG_PATH="dist/LisaVoice.dmg"
rm -f "$DMG_PATH"
hdiutil create -volname "LisaVoice" -srcfolder "$APP_PATH" -ov -format UDZO "$DMG_PATH"

if [[ -n "${APPLE_NOTARY_KEYCHAIN_PROFILE:-}" ]]; then
  xcrun notarytool submit "$DMG_PATH" --keychain-profile "$APPLE_NOTARY_KEYCHAIN_PROFILE" --wait
  xcrun stapler staple "$APP_PATH"
fi

echo "Build complete:"
echo "  app: $APP_PATH"
echo "  dmg: $DMG_PATH"
