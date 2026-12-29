#!/bin/zsh
# Builds the menu-bar helper into the archive's data folder (not into the project or /Applications).
set -eu
HERE="${0:A:h}"
DATA="$HOME/Library/Application Support/Conversation Archive"
FORMER="$HOME/Library/Application Support/Marco Polo Life Archive"  # the app's former name
if [[ ! -e "$DATA/archive.sqlite" && -e "$FORMER/archive.sqlite" ]]; then DATA="$FORMER"; fi
APP="$DATA/agent/ConversationArchiveAgent.app"
mkdir -p "$APP/Contents/MacOS"
swiftc -O -swift-version 5 "$HERE/ConversationArchiveAgent.swift" -o "$APP/Contents/MacOS/ConversationArchiveAgent"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>local.conversation-archive.agent</string>
  <key>CFBundleName</key><string>Conversation Archive</string>
  <key>CFBundleExecutable</key><string>ConversationArchiveAgent</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
</dict></plist>
PLIST
codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo "$APP"
