# Release plan

**Status:** decided 2026-12-03 (D1, D6-O, D6-T). Nothing is published until
jb approves each externally visible step.

## Where things live

- Image: `ghcr.io/janbjorge/stafett`. One image, three commands: `enqueue`,
  `deliver`, `setup` (D6-O).
- Chart: `oci://ghcr.io/janbjorge/charts/stafett` (`stafett-worker` up to 0.3.0).
- Docs: `docs/` in the repository.

## Versions and tags

- One version for image and chart. Tag `vX.Y.Z` publishes image `X.Y.Z` and
  `latest`, and chart `X.Y.Z` with `appVersion: X.Y.Z`.
- The version lives in `worker/pyproject.toml`, `stafett_worker.__version__`,
  and `Chart.yaml`. The release fails if they disagree.
- Pre-1.0, a minor bump may break.
- After the first release, bump the chart version on every chart change.

## Build

`linux/amd64` and `linux/arm64`, with SBOM and provenance attestations.
