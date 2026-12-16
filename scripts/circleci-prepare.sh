#!/usr/bin/env bash
# deploy (default): restore the ignored config, signing and upload files from CircleCI context variables.
# build: write placeholder config for an unsigned CI build check; needs no secrets or context.
set -euo pipefail

platform="${1:-}"
mode="${2:-deploy}"
[[ "$platform" == ios || "$platform" == android ]] && [[ "$mode" == deploy || "$mode" == build ]] || {
  echo 'Usage: circleci-prepare.sh ios|android [deploy|build]' >&2
  exit 2
}

cd "$(dirname "$0")/.."
umask 077

if [[ "$mode" == build ]]; then
  cp lib/config.dart.example lib/config.dart
  cp lib/firebase_options.dart.example lib/firebase_options.dart
  if [[ "$platform" == ios ]]; then
    bundle_id="$(sed -nE 's/^[[:space:]]*PRODUCT_BUNDLE_IDENTIFIER = ([^;]+);/\1/p' ios/Runner.xcodeproj/project.pbxproj | grep -v RunnerTests | head -1)"
    test -n "$bundle_id" || { echo 'PRODUCT_BUNDLE_IDENTIFIER not found in ios/Runner.xcodeproj' >&2; exit 1; }
    cat > ios/Runner/GoogleService-Info.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>API_KEY</key><string>ci-placeholder</string>
<key>GCM_SENDER_ID</key><string>123456789</string>
<key>GOOGLE_APP_ID</key><string>1:123456789:ios:0000000000000000</string>
<key>PROJECT_ID</key><string>ci-placeholder</string>
<key>BUNDLE_ID</key><string>${bundle_id}</string>
</dict></plist>
PLIST
  else
    # The google-services Gradle plugin needs a client whose package_name matches applicationId.
    package_name="$(sed -nE 's/^[[:space:]]*applicationId[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' android/app/build.gradle.kts | head -1)"
    test -n "$package_name" || { echo 'applicationId not found in android/app/build.gradle.kts' >&2; exit 1; }
    cat > android/app/google-services.json <<JSON
{
  "project_info": {"project_number": "123456789", "project_id": "ci-placeholder", "storage_bucket": "ci-placeholder.appspot.com"},
  "client": [{
    "client_info": {"mobilesdk_app_id": "1:123456789:android:0000000000000000", "android_client_info": {"package_name": "${package_name}"}},
    "api_key": [{"current_key": "ci-placeholder"}]
  }],
  "configuration_version": "1"
}
JSON
  fi
  exit 0
fi

require_var() {
  [[ -n "${!1:-}" ]] || { echo "Missing CircleCI context variable: $1" >&2; exit 1; }
}

write_base64() {
  local name="$1" destination="$2"
  require_var "$name"
  mkdir -p "$(dirname "$destination")"
  if [[ "$(uname)" == Darwin ]]; then
    printf '%s' "${!name}" | base64 -D > "$destination"
  else
    printf '%s' "${!name}" | base64 --decode > "$destination"
  fi
}

require_var SLACK_WEBHOOK_URL
write_base64 CONFIG_DART_BASE64 lib/config.dart
write_base64 FIREBASE_OPTIONS_BASE64 lib/firebase_options.dart

if [[ "$platform" == ios ]]; then
  write_base64 GOOGLE_SERVICE_PLIST_BASE64 ios/Runner/GoogleService-Info.plist
  require_var ASC_JSON_KEY
  mkdir -p ios/fastlane
  printf '%s' "$ASC_JSON_KEY" > ios/fastlane/store.json
  p8_name="$(ruby -rjson -e 'path = JSON.parse(File.read(ARGV.fetch(0))).fetch("key_filepath"); abort "Invalid key_filepath" unless path.is_a?(String) && path.match?(/\A\.\/[A-Za-z0-9._-]+\.p8\z/); print File.basename(path)' ios/fastlane/store.json)"
  write_base64 ASC_P8_BASE64 "ios/fastlane/$p8_name"
  write_base64 FASTLANE_ENV_BASE64 ios/fastlane/.env
else
  write_base64 ANDROID_GOOGLE_SERVICES_BASE64 android/app/google-services.json
  write_base64 ANDROID_KEY_PROPERTIES_BASE64 android/key.properties
  grep -Eq '^storeFile[[:space:]]*=[[:space:]]*release-key\.jks[[:space:]]*$' android/key.properties || {
    echo 'Expected storeFile=release-key.jks in key.properties' >&2
    exit 1
  }
  write_base64 ANDROID_KEYSTORE_BASE64 android/app/release-key.jks
  require_var PLAY_SERVICE_ACCOUNT_JSON
  mkdir -p android/fastlane
  printf '%s' "$PLAY_SERVICE_ACCOUNT_JSON" > android/fastlane/play-service-account.json
  # ANDROID_PACKAGE_NAME and other Android Fastlane settings.
  write_base64 ANDROID_FASTLANE_ENV_BASE64 android/fastlane/.env
fi
