#!/usr/bin/env python3
"""Upsert the app's private Flutter/Fastlane files into its CircleCI contexts."""

import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parent.parent
CREDENTIALS_FILE = ROOT / ".circleci" / ".circleci.env"
# Rename these with the project: <project>-development and <project>-production.
CONTEXTS = {
    "development": "flutter-skeleton-development",
    "production": "flutter-skeleton-production",
}
P8_NAME = re.compile(r"^\./[A-Za-z0-9._-]+\.p8$")
MATCH_KEYS = (
    "MATCH_GIT_URL",
    "MATCH_STORAGE_MODE",
    "MATCH_TYPE",
    "MATCH_PASSWORD",
    "MATCH_GIT_BASIC_AUTHORIZATION",
)
API = "https://circleci.com/api/v2"


def fail(message: str) -> None:
    raise ValueError(message)


def required_file(path: Path) -> Path:
    if not path.is_file() or path.stat().st_size == 0:
        fail(f"Missing or empty file: {path}")
    return path


def encoded(path: Path) -> str:
    return base64.b64encode(required_file(path).read_bytes()).decode("ascii")


def raw(path: Path) -> str:
    return required_file(path).read_text(encoding="utf-8")


def match_env_is_complete(contents: str) -> None:
    values = {}
    for line in contents.splitlines():
        match = re.match(r"^\s*(MATCH_[A-Z_]+)\s*=\s*(.*?)\s*$", line)
        if match:
            values[match.group(1)] = match.group(2).strip("\"'")
    missing = [key for key in MATCH_KEYS if not values.get(key)]
    if missing:
        fail(f"Missing Fastlane Match values in fastlane/.env: {', '.join(missing)}")


def key_properties_for(source: Path) -> Path:
    # Each environment's keystore may have its own passwords; fall back to the shared file.
    candidate = source / "key.properties"
    if not (candidate.is_file() and candidate.stat().st_size):
        candidate = ROOT / "android" / "key.properties"
        print(f"Note: {source.name}/key.properties not found; using android/key.properties")
    if not re.search(r"^\s*storeFile\s*=\s*release-key\.jks\s*$", raw(candidate), re.MULTILINE):
        fail(f"{candidate} must contain storeFile=release-key.jks")
    return candidate


def variables_for_environment(source: Path) -> dict[str, str]:
    fastlane = source / "fastlane"
    store_json = raw(fastlane / "store.json")
    try:
        store = json.loads(store_json)
        key_path = store["key_filepath"]
        if not all(isinstance(store.get(key), str) and store[key] for key in ("key_id", "issuer_id")):
            fail("store.json needs nonempty key_id and issuer_id")
        if not isinstance(key_path, str) or not P8_NAME.fullmatch(key_path):
            fail("store.json key_filepath must be ./<filename>.p8")
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        fail(f"Invalid fastlane/store.json: {error}")

    ios_env = raw(fastlane / ".env")
    match_env_is_complete(ios_env)
    android_env = raw(fastlane / "android.env")
    if not re.search(r"^\s*ANDROID_PACKAGE_NAME\s*=\s*\S+", android_env, re.MULTILINE):
        fail("fastlane/android.env needs ANDROID_PACKAGE_NAME")

    play_json = raw(fastlane / "play-service-account.json")
    try:
        play = json.loads(play_json)
        if play.get("type") != "service_account" or not play.get("client_email") or not play.get("private_key"):
            fail("Play JSON needs service_account type, client_email, and private_key")
    except (json.JSONDecodeError, AttributeError) as error:
        fail(f"Invalid Play service-account JSON: {error}")

    return {
        "CONFIG_DART_BASE64": encoded(source / "config.dart"),
        "FIREBASE_OPTIONS_BASE64": encoded(source / "firebase_options.dart"),
        "GOOGLE_SERVICE_PLIST_BASE64": encoded(source / "GoogleService-Info.plist"),
        "ASC_JSON_KEY": store_json,
        "ASC_P8_BASE64": encoded(fastlane / key_path),
        "FASTLANE_ENV_BASE64": base64.b64encode(ios_env.encode()).decode("ascii"),
        "ANDROID_GOOGLE_SERVICES_BASE64": encoded(source / "google-services.json"),
        "ANDROID_KEY_PROPERTIES_BASE64": encoded(key_properties_for(source)),
        "ANDROID_KEYSTORE_BASE64": encoded(source / "release-key.jks"),
        "PLAY_SERVICE_ACCOUNT_JSON": play_json,
        "ANDROID_FASTLANE_ENV_BASE64": base64.b64encode(android_env.encode()).decode("ascii"),
    }


def request(token: str, method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}{path}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Circle-Token": token, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        fail(f"CircleCI {method} {path.split('?')[0]} failed: HTTP {error.code}")
    except urllib.error.URLError as error:
        fail(f"Could not reach CircleCI: {error.reason}")


def uploader_setting(name: str) -> str:
    """A shell variable wins; otherwise the value from the git-ignored .circleci/.circleci.env."""
    value = os.environ.get(name, "").strip()
    if value or not CREDENTIALS_FILE.is_file():
        return value
    for line in CREDENTIALS_FILE.read_text(encoding="utf-8").splitlines():
        match = re.match(rf"^\s*(?:export\s+)?{name}\s*=\s*(.*?)\s*$", line)
        if match:
            return match.group(1).strip("\"'")
    return ""


def credentials(need_token: bool) -> tuple[str, str]:
    """ORG_ID and CIRCLECI_TOKEN from the shell or .circleci/.circleci.env, else prompted."""
    org_id = uploader_setting("ORG_ID")
    token = uploader_setting("CIRCLECI_TOKEN")
    interactive = sys.stdin.isatty()
    if not org_id and interactive:
        org_id = input("CircleCI organization ID (ORG_ID): ").strip()
    if need_token and not token and interactive:
        token = getpass.getpass("CircleCI personal API token (CIRCLECI_TOKEN): ").strip()
    if not org_id:
        fail("Set ORG_ID to the CircleCI organization ID (Organization Settings → Overview)")
    if need_token and not token:
        fail("Set CIRCLECI_TOKEN to a CircleCI personal API token")
    return org_id, token


def find_context(token: str, org_id: str, name: str) -> str:
    page_token = ""
    while True:
        query = {"owner-id": org_id, "owner-type": "organization"}
        if page_token:
            query["page-token"] = page_token
        data = request(token, "GET", f"/context?{urllib.parse.urlencode(query)}")
        for item in data.get("items", []):
            if item.get("name") == name:
                return item["id"]
        page_token = data.get("next_page_token") or ""
        if not page_token:
            return ""


def context_id(token: str, org_id: str, name: str, dry_run: bool = False) -> str:
    found = find_context(token, org_id, name)
    if found:
        print(f"Found context {name} ({found})")
        return found
    if dry_run:
        print(f"Context {name} was not found; a real run would offer to create it")
        return ""
    if not sys.stdin.isatty():
        fail(f"Context {name} was not found; run interactively to create it")
    answer = input(f"Context {name} was not found. Create it? (y/N): ").strip().lower()
    if answer != "y":
        fail("Cancelled without uploading anything")
    created = request(token, "POST", "/context", {"name": name, "owner": {"id": org_id, "type": "organization"}})
    print(f"Created context {name} ({created['id']}); add its project and expression restrictions in CircleCI")
    return created["id"]


def upload(token: str, target: str, name: str, value: str) -> None:
    request(token, "PUT", f"/context/{target}/environment-variable/{name}", {"value": value})
    print(f"Uploaded {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--type", choices=tuple(CONTEXTS), required=True)
    parser.add_argument("--env", help="environment directory relative to repository root")
    parser.add_argument("--dry-run", action="store_true", help="validate files without uploading")
    parser.add_argument("--slack-webhook", action="store_true", help="prompt for and upload the Slack webhook only")
    args = parser.parse_args()
    context_name = CONTEXTS[args.type]

    if args.slack_webhook:
        if args.env or args.dry_run:
            fail("--slack-webhook cannot be combined with --env or --dry-run")
        org_id, token = credentials(need_token=True)
        target = context_id(token, org_id, context_name)
        webhook = uploader_setting("SLACK_WEBHOOK_URL") or getpass.getpass("Paste Slack incoming webhook URL: ")
        if not re.fullmatch(r"https://hooks\.(?:slack\.com|slack-gov\.com)/services/\S+", webhook):
            fail("Expected a Slack incoming webhook URL")
        upload(token, target, "SLACK_WEBHOOK_URL", webhook)
        return

    if not args.env or Path(args.env).is_absolute():
        fail("Use --env with a path relative to the repository root")
    source = (ROOT / args.env).resolve()
    if not source.is_relative_to(ROOT) or not source.is_dir():
        fail("--env must name an existing directory inside this repository")
    if args.type == "development" and source == ROOT / "env" / "prod":
        fail("Production files cannot be uploaded to the development context")
    if args.type == "production" and source == ROOT / "env" / "dev":
        fail("Development files cannot be uploaded to the production context")

    variables = variables_for_environment(source)
    oversized = [name for name, value in variables.items() if len(value) > 32_000]
    if oversized:
        fail(f"CircleCI context value exceeds 32k characters: {', '.join(oversized)}")
    print(f"Local files validated for {args.type}; {len(variables)} variables prepared for {context_name}")
    if args.dry_run:
        # With credentials available, also check whether the context exists.
        if uploader_setting("ORG_ID") and uploader_setting("CIRCLECI_TOKEN"):
            org_id, token = credentials(need_token=True)
            context_id(token, org_id, context_name, dry_run=True)
        for name in variables:
            print(f"  {name}")
        print("Dry run: no CircleCI variables uploaded")
        return

    org_id, token = credentials(need_token=True)
    target = context_id(token, org_id, context_name)
    for name, value in variables.items():
        upload(token, target, name, value)


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
