# Safari hotfix image

Build from the repository root on `fix/call-upload-unit-labels`:

```sh
docker buildx build --platform linux/amd64 \
  --build-arg SOURCE_DATE_EPOCH="$(git log -1 --pretty=%ct)" \
  --load -t ghcr.io/jamie75/rdio-scanner:safari-hotfix-20261115 .
```

The Dockerfile builds the Angular client with `npm ci`, then embeds the generated
`server/webapp` assets in a static Go 1.26.11 Linux amd64 binary. Existing local
assets, dependencies, binaries, configuration, and databases are excluded from the
build context. Go tests run during the build. The Alpine runtime includes ffmpeg,
mailcap, tzdata, and CA certificates, and keeps the existing `/app/data`, port 3000,
and `DOCKER=1` behavior.

Base images and GitHub Actions are pinned by digest or commit, npm and Go use
their committed dependency locks, and the workflow normalizes image timestamps
to the source commit time, including Angular's service-worker timestamp.
Direct Alpine package versions are pinned; transitive
Alpine packages still come from the versioned distribution repositories. This
is a repeatable source build, not a guarantee of byte-identical image digests
across future Alpine repository changes. Retain the published image digest for
an exact artifact reference.

Pushing this branch starts `.github/workflows/docker-publish.yml`. The workflow
builds Linux amd64, tests server startup, the embedded `/admin` and JS/CSS assets,
audio conversion and runtime data files, then publishes
`ghcr.io/jamie75/rdio-scanner:safari-hotfix-20261115` using `GITHUB_TOKEN` with
`packages: write`. Manual workflow runs are also supported on this branch. Later
runs replace the same hotfix tag; each published digest is recorded in the run
summary. The package's visibility is controlled separately by GitHub's package
settings.

Publishing does not update Portainer or deploy the image.
