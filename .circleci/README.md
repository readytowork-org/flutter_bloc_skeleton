# CircleCI for the Flutter skeleton

CircleCI runs the same Fastlane lanes used locally (`ios/fastlane/Fastfile`,
`android/fastlane/Fastfile`). `pubspec.yaml` supplies the version; the lanes pick
the next free build number. No unit or integration tests run here.

| Event | CI | CD |
| --- | --- | --- |
| Push to a feature branch / pull request | `ci-build-ios` + `ci-build-android` (unsigned, placeholder config, no secrets) | — |
| Push to `develop`, including a merge | `ci-build-ios` + `ci-build-android` | then dev-config upload to internal-only TestFlight and Play internal testing |
| Push to `main`, including a merge | `ci-build-ios` + `ci-build-android` | — (production deploys only from a release tag) |
| `v<major>.<minor>.<patch>` tag on a commit in `main`, matching `pubspec.yaml` | `release-check` → `ci-build-ios` + `ci-build-android` | then production upload to App Store Connect (not submitted) and a Play production **draft** |
| Manual pipeline with `action=ios_testflight` or `android_internal` (any branch) | That development upload only |
| Manual pipeline on `main` with `action=ios_production` or `android_production` | That production upload only |

Production uploads never submit for review or start a rollout; finish those in
App Store Connect and Play Console. Every upload job posts its result to Slack.

To test the pipeline from a feature branch before merging, add that branch under
`&deploy-branches` in `config.yml` (with a `# TEMPORARY` comment) and remove it
when done.

## Starting a new project from the skeleton

Rename, in `config.yml` and `scripts/upload-circleci-context-secrets.py`:

- the contexts `flutter-skeleton-development` / `flutter-skeleton-production`
  to `<project>-development` / `<project>-production`;
- the cache prefix `skeleton-` to the project name.

The placeholder build reads the bundle ID and `applicationId` from the native
projects, so it needs no change.

## One-time setup

1. **Connect the project** in CircleCI with `.circleci/config.yml`. Every push and
   tag starts a pipeline with the default `action=ci`. Jobs are selected with
   branch and tag `filters`, not `pipeline.event.name`: with the GitHub OAuth
   integration pushes arrive as `webhook` events, so a `push` check never matches.
2. **Contexts** `flutter-skeleton-development` and `flutter-skeleton-production`
   hold the secrets. The uploader below offers to create a missing one. Afterwards,
   in **Organization Settings → Contexts**, restrict both to this project and
   trusted maintainers. Suggested expression restrictions (they avoid
   `pipeline.event.name` for the same reason):

   ```text
   # flutter-skeleton-development: manual dev uploads may run on any branch
   not job.ssh.enabled

   # flutter-skeleton-production: only main (manual) and vX.Y.Z tags
   (pipeline.git.branch == "main" or pipeline.git.tag matches /^v[0-9]+\.[0-9]+\.[0-9]+$/)
   and not job.ssh.enabled
   ```

   `pipeline.git.branch` is empty for a tag checkout, so a `main`-only
   restriction would reject the release jobs. Keep "Pass secrets to builds from
   forked pull requests" off.
3. **Upload the context variables** (next section).
4. **Turn off GitHub Actions for the repository** before relying on CircleCI.
   The `.github/workflows` release files also react to `v*` tags, so leaving
   both on would upload the same release twice.
5. Protect `main`, `develop` and `v*` tags in GitHub.

## Context variables

Both contexts hold the same 11 names plus `SLACK_WEBHOOK_URL`, with dev or prod
values. Pull-request and branch builds use placeholder files from
`scripts/circleci-prepare.sh <platform> build` (`lib/*.dart.example`) and need no
context.

| Variable | Local source |
| --- | --- |
| `CONFIG_DART_BASE64` | `env/<dev\|prod>/config.dart` |
| `FIREBASE_OPTIONS_BASE64` | `env/<dev\|prod>/firebase_options.dart` |
| `GOOGLE_SERVICE_PLIST_BASE64` | `env/<dev\|prod>/GoogleService-Info.plist` |
| `ASC_JSON_KEY` | `env/<dev\|prod>/fastlane/store.json` (raw JSON) |
| `ASC_P8_BASE64` | the `.p8` named by `store.json`'s `key_filepath` |
| `FASTLANE_ENV_BASE64` | `env/<dev\|prod>/fastlane/.env`, including the Match values |
| `ANDROID_GOOGLE_SERVICES_BASE64` | `env/<dev\|prod>/google-services.json` |
| `ANDROID_KEY_PROPERTIES_BASE64` | `env/<dev\|prod>/key.properties`, else `android/key.properties` |
| `ANDROID_KEYSTORE_BASE64` | `env/<dev\|prod>/release-key.jks` |
| `PLAY_SERVICE_ACCOUNT_JSON` | `env/<dev\|prod>/fastlane/play-service-account.json` (raw JSON) |
| `ANDROID_FASTLANE_ENV_BASE64` | `env/<dev\|prod>/fastlane/android.env` (needs `ANDROID_PACKAGE_NAME`) |

The uploader validates every file before sending anything, finds the context by
name in the organization `ORG_ID` (and offers to create it if missing), replaces
variables of the same name and prints names, never values.

It reads its own settings from `.circleci/.circleci.env`, which Git ignores
(`/.circleci/*.env`). A variable already set in your shell wins, and anything
still missing is prompted for (the token without echo):

- `ORG_ID`: the organization ID from CircleCI **Organization Settings → Overview**.
- `CIRCLECI_TOKEN`: a personal API token from **User Settings → Personal API Tokens**.
- `SLACK_WEBHOOK_URL` (optional): used by `--slack-webhook` instead of a prompt.

These are only for the uploader; none of them is stored in a context except the
Slack webhook through `--slack-webhook`. From the repository root:

```bash
cp .circleci/.circleci.env.example .circleci/.circleci.env   # then fill it in
scripts/upload-circleci-context-secrets.sh --type development --env env/dev --dry-run
scripts/upload-circleci-context-secrets.sh --type development --env env/dev
scripts/upload-circleci-context-secrets.sh --type development --slack-webhook
scripts/upload-circleci-context-secrets.sh --type production --env env/prod --dry-run
scripts/upload-circleci-context-secrets.sh --type production --env env/prod
scripts/upload-circleci-context-secrets.sh --type production --slack-webhook
```

## Manual upload

In CircleCI, choose **Trigger Pipeline**, pick the branch and set the `action`
parameter to `ios_testflight`, `android_internal`, `ios_production` or
`android_production`. Production actions only run on `main`. From a terminal:

```bash
curl -X POST https://circleci.com/api/v2/project/gh/readytowork-org/flutter_bloc_skeleton/pipeline \
  -H "Circle-Token: $CIRCLECI_TOKEN" -H 'Content-Type: application/json' \
  -d '{"branch":"develop","parameters":{"action":"android_internal"}}'
```

## Notes

- Flutter comes from `.fvmrc` (the same pin `fvm` uses locally).
- iOS jobs run on `macos` Xcode 26.4.1, `m4pro.medium`. Pick tags from
  circleci.com/developer/machine/image/xcode; a tag that does not exist (such as
  26.3.0) rejects the job as "not a valid resource class". iOS signing uses
  read-only Match from the values in `FASTLANE_ENV_BASE64`.
- Android jobs run on `xlarge` (16 GB) with Gradle and Kotlin memory limits
  written to `~/.gradle/gradle.properties`; on `large` the release build can run
  out of memory ("Gradle build daemon disappeared").
- CI builds run `flutter build` without `--no-pub`, so the release plugin
  registrant drops dev-only plugins such as `integration_test`.
- The Play production lane sets `rescue_changes_not_sent_for_review: true`, so it
  works whether or not the app sends changes for review automatically.
- Validate config changes with `circleci config validate .circleci/config.yml`.

## Build speed and superseded pushes

- **Caches** (keys start with `skeleton-`): Flutter SDK (on `.fvmrc`),
  `~/.pub-cache` (on `pubspec.lock`), Gradle `~/.gradle` (on the Android Gradle
  files) and the Fastlane gems (on each `Gemfile.lock`). iOS uses Swift Package
  Manager, so there is no CocoaPods cache. To force a clean cache, bump the `v1`
  in the key.
- **Auto-cancel redundant workflows**: in **Project Settings → Advanced**, turn on
  *Auto-cancel redundant workflows*. A new push to the same branch then cancels the
  older, still-running workflow. CircleCI never auto-cancels on the default branch,
  so a running dev upload there always finishes.
