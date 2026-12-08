# OTA text-tag release: 2026-12-08

Target: `ghcr.io/jamie75/rdio-scanner:ota-text-tags-20261208`.
Branch: `feature/ota-text-tags`; feature commit: `5fe369c`.

## Included fixes

The feature branch descends from each of these commits (verified with
`git merge-base --is-ancestor`):

| Commit | Fix |
| --- | --- |
| `05f9441` | Call-upload unit label ingestion |
| `7682155` | Conventional call display metadata |
| `60ea5cb` | Audio-conversion persistence and admin authentication state |
| `ff55207` | Safari admin rendering and reconnect loop |
| `61f3574` | Safari admin WebSocket retry reset |
| `12fb872` | Safari admin validation timer loop |
| `2952b42` | Fresh web assets, embedded Go build and Linux AMD64 publishing |
| `5fe369c` | Per-call OTA metadata in live calls and replay |

No cherry-picks or changes to those fixes were necessary.

## Source build and publication

The existing Dockerfile generates Angular assets with `npm ci` and a production
build, then embeds that output in the Go executable. Host `node_modules`,
`server/webapp`, binaries, configuration and databases do not enter the Docker
context. Dependency locks, base-image digests and pinned GitHub Actions remain
unchanged. The service-worker timestamp is normalized to the source commit time.

The build runs the Go suite, cross-compiles the server and its test executable,
then runs the tests again inside the Linux AMD64 runtime using its actual
ffmpeg. The test executable is a build-time mount and is absent from the final
image. The existing `/app/data`, port 3000, entrypoint, runtime packages and
`DOCKER=1` contract are preserved.

`.github/workflows/ota-publish.yml` builds from a clean Git checkout, verifies
the image, and publishes that exact tested image under the new tag only. It
refuses to overwrite an already existing OTA release tag. The workflow pulls
the published digest and rechecks architecture, revision labels and behavior.
The existing Safari workflow and tag are unchanged. No Portainer, deployment,
scanner, or iOS release step is part of this workflow.

Local verification (replace the source epoch and revision with build values):

```sh
python3 ops/verify-ota-image.py IMAGE \
  --previous-image ghcr.io/jamie75/rdio-scanner@sha256:2261add36842f2c30549f66f7d7c48597efde83daff3e0f35a845354ed1743d8 \
  --source-epoch EPOCH --revision REVISION
```

This verifier uses only disposable containers, localhost ports and temporary
synthetic databases. It never connects to production data or Portainer.

## Release checks

- All Go server tests, including unit-label ingestion, conventional metadata,
  audio-conversion option persistence and OTA JSON/database round trips.
- Actual WAV-to-AAC conversion and decode, plus disabled conversion and both
  normalization modes, in the final Linux AMD64 runtime.
- Main and `/admin` responses, generated JS/CSS and every service-worker asset
  checksum (37 assets in this release).
- A legacy SQLite database created by the previous published executable, with
  existing calls/audio, curated units, options and API keys populated using
  synthetic records. The upgrade preserves those records byte-for-byte and
  passes SQLite integrity and foreign-key checks.
- A real multipart call upload, live WebSocket OTA metadata, replay metadata,
  AAC audio decoding and preservation of the curated unit store.
- Repeat startup against the migrated database and rollback to the previous
  published executable using the same migrated data.
- Workflow lint, exact commit ancestry and whitespace checks.

These checks do not constitute a physical SDS200/iOS transmission test or a
manual Safari device test. SQLite is exercised end to end; MySQL/PostgreSQL
migration definitions are retained, but those database servers are not part of
this release validation.

## Migration and backup requirements

At startup, an existing `callUnits` table receives the additive column:

```sql
ALTER TABLE "callUnits" ADD COLUMN "otaAlias" varchar(200) NOT NULL DEFAULT '';
```

New installations create the column directly. Repeated startup is idempotent.
Historical rows read as an empty OTA alias. The migration does not rename or
remove columns, rebuild the call table, replace curated units, or transform
existing audio. It requires database write access and an available schema lock;
a migration error fails startup rather than silently discarding OTA data.

Before a separately approved deployment, capture the current running image
reference/digest and back up the entire `/app/data` configuration plus a
WAL-consistent SQLite snapshot. Use SQLite's backup API or stop the application
before copying the database; copying only an active `.db` file can omit WAL
transactions. Check the backup's integrity and retain its restoration path.
No real production database or volume was used in these tests.

## Rollback

The previous published Safari image verified for this release is:

`ghcr.io/jamie75/rdio-scanner@sha256:2261add36842f2c30549f66f7d7c48597efde83daff3e0f35a845354ed1743d8`

Record the actually running production image at deployment time rather than
assuming it is this reference. The previous executable was tested against the
new schema and can read both historical and newly uploaded calls without a
reverse migration. It ignores OTA text, while retained OTA data remains in the
database for a subsequent upgrade. Do not drop the column to roll back.

If corruption or another unexpected migration problem requires restoring the
backup, stop the application first and restore a consistent database/config
set. A full backup restore loses calls recorded after that snapshot; prefer
image-only rollback when the database remains healthy. Backend/uploader/iOS
rollout coordination and the live SDS200 test remain separate steps.
