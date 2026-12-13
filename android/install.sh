#!/usr/bin/env bash
# Builds RailANC and installs it on the phone adb sees (USB or wireless debugging).
#   ./install.sh               build and install
#   ./install.sh --build-only  build the APK only
set -euo pipefail
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/android-sdk}}"
[ -d "$SDK" ] || { echo "Android SDK not found: set ANDROID_HOME" >&2; exit 1; }
export ANDROID_HOME="$SDK"
./gradlew -q :core:test :app:assembleRelease
APK=app/build/outputs/apk/release/app-release.apk
echo "Built $APK ($(du -h "$APK" | cut -f1))"
[ "${1:-}" = "--build-only" ] && exit 0
ADB="$SDK/platform-tools/adb"
"$ADB" get-state >/dev/null 2>&1 || { echo "No phone found by adb. Connect it (USB or wireless debugging) or use --build-only." >&2; exit 1; }
"$ADB" install -r "$APK"
echo "Installed. Open RailANC on the phone."
