#!/usr/bin/env bash
# Build MacSTT.app, the macOS speech-to-text helper used by mac_demo.py.
# It is a real .app bundle so macOS asks for (and remembers) Microphone and
# Speech Recognition permission for "MacSTT" itself, not for the terminal.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
app=MacSTT.app
rm -rf "$app" mac_stt
mkdir -p "$app/Contents/MacOS"
cp Info.plist "$app/Contents/Info.plist"
swiftc -O -target "$(uname -m)-apple-macos13.0" mac_stt.swift -o "$app/Contents/MacOS/MacSTT"
codesign -s - -f "$app"
echo "Built $(pwd)/$app"
