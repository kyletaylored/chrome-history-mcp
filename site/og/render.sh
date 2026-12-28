#!/bin/sh
# Renders og/og.html to public/og.png with headless Chrome, using a throwaway profile.
set -e
cd "$(dirname "$0")/.."
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
PROFILE="$(mktemp -d)"
"$CHROME" --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$PROFILE" \
  --window-size=1200,630 --screenshot="$PWD/public/og.png" "file://$PWD/og/og.html" >/dev/null 2>&1
rm -rf "$PROFILE"
