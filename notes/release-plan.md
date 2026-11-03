# Release plan: hosting the image and the Helm chart

**Date:** 2026-11-03
**Status:** proposal. Nothing is published until the user approves each
externally visible step (E6: "build, never push").
**Scope:** the free self-hosted worker. The portal and the dashboard are out of
scope for now (user, 2026-11-03).

## Blocking decisions

These come before any push. Both are the user's call.

1. **License.** `LICENSE` is "Stafett Proprietary License, all rights
   reserved" (#14). Handing customers an image under it gives them no
   written right to run it. ADR 0001 proposes Apache-2.0 for the whole
   repository. The alternative is a short free-use EULA for the image.
2. **Repository visibility.** `janbjorge/stafett` is private. Two options:
   - **Public repository** (with an OSI license). Customers' platform teams
     can read the chart, the Dockerfile, and the code before running it in
     their cluster, file issues, and pin to a commit. The quickstart works
     from a checkout, as the docs say today. The cost: `notes/` (pricing,
     competitive analysis) must move to a private repository first.
   - **Private repository, public packages.** ghcr package visibility is
     set per package, so the image and the chart can be public while the
     code stays private. The quickstart then needs a standalone Compose
     file and `receiver.py`, downloadable without a checkout, and the docs
     drop "from the repository root".

   Recommendation: public repository under Apache-2.0. A free
   infrastructure component that runs inside someone else's cluster is
   expected to be inspectable.

## Where things live

| Artifact | Location | Pulled with |
|---|---|---|
| Images | `ghcr.io/janbjorge/stafett-enqueue`, `ghcr.io/janbjorge/stafett-deliver` | `docker pull ghcr.io/janbjorge/stafett-enqueue:0.1.0` |
| Chart | `oci://ghcr.io/janbjorge/charts/stafett-worker` | `helm install stafett-worker oci://ghcr.io/janbjorge/charts/stafett-worker --version 0.1.0` |
| Docs | `docs/` in the repo; stafett.dev/docs once the site is deployed | browser |

ghcr has no anonymous pull rate limit for public packages, unlike Docker
Hub, and it shares GitHub's auth, so one workflow token publishes both. Helm
3.8+, Argo CD, and Flux all install charts from OCI registries, so a classic
`index.yaml` chart repository (GitHub Pages, chart-releaser) is not needed.
Add one only if a customer's tooling cannot use OCI.

Artifact Hub can list an OCI chart; register it once the chart is public.

Until then, the site serves a classic chart repository at
`https://stafett.dev/charts`. The portal image packages
`deploy/helm/stafett-worker` at build time (the `charts` stage in
`deploy/Dockerfile`), so each portal deploy republishes the chart. Bump the
chart `version` on every chart change: Helm caches by version, and a changed
chart under an old version reaches nobody who already pulled it.

## Versions and tags

- One version for both artifacts while they move together: tag `vX.Y.Z`
  releases image `X.Y.Z` and chart `X.Y.Z` with `appVersion: X.Y.Z`. The
  chart's default image tag is then a real release, not `edge`.
- The version lives in `worker/pyproject.toml`, `stafett_worker.__version__`,
  and `Chart.yaml`. The release job fails if they and the tag disagree.
- Image tags:
  - On every push to `main`: `edge` and `sha-<short sha>`. No chart.
  - On `vX.Y.Z`: `X.Y.Z`, `X.Y`, and `latest`.
- Pre-1.0, a minor bump may break; the changelog says so.
- A chart-only fix bumps the patch version and republishes both, so the
  versions never drift.

## Build and supply chain

- Multi-arch: `linux/amd64` and `linux/arm64` with `docker buildx`. GitHub's
  arm64 runners build natively; QEMU is the fallback.
- Provenance and SBOM attestations: `buildx --provenance=mode=max --sbom=true`.
- Keyless signing with cosign through GitHub OIDC (`id-token: write`), for
  the image and the chart. Customers can enforce it with Kyverno or
  sigstore's policy-controller.
- Vulnerability scan (Trivy) on the built image. It fails the release on a
  critical finding that has a fix available.
- Renovate or Dependabot for the base images, `uv.lock`, and the GitHub
  Actions.

## Gates before a release

Already in CI: worker tests, the image smoke test (`worker-image`), `helm
lint`, and the chart-versus-manifest check (`helm-chart`).

To add:

1. **Chart install test on kind.** Install the chart in a namespace that
   enforces the `restricted` Pod Security Standard, then:
   - enqueue a job and check that a receiver verifies the delivery;
   - upgrade from the last released chart with `--reset-then-reuse-values`;
   - uninstall.

   This is the manual k3s run from 2026-11-03, automated. That run found two
   chart bugs that lint and the render check missed: no resources on the
   `setup` init container, which a ResourceQuota refuses, and a nil lookup
   under `--reuse-values`. Both are now fixed.
2. **Version check** (above).
3. **Docs check:** the getting-started commands run against the released
   image.

## Release workflow (tag-triggered)

On `vX.Y.Z`:

1. Check the versions, then run the gates.
2. Build and push the multi-arch image with attestations, then sign it.
3. `helm package` and `helm push` to `oci://ghcr.io/janbjorge/charts`, then
   sign the chart.
4. Create a GitHub release with the changelog section and install commands.

Workflow permissions: `contents: write`, `packages: write`, `id-token: write`.

## Docs that change at the first release

- Image and chart coordinates replace "build it from the repository root" in
  `deployment.md` and the Helm install command.
- The quickstart Compose file uses `image: ghcr.io/janbjorge/stafett-enqueue:X.Y.Z`
  and `stafett-deliver:X.Y.Z` instead of `build:`.
- A short upgrade note per release in `CHANGELOG.md`.

## Order of work

1. The user decides the license and repository visibility.
2. Add the kind chart test to CI. This is local to the repository.
3. Draft the release workflow and `CHANGELOG.md`, and review them with the
   user.
4. First publish. The user approves, then: push tag `v0.1.0`, set the ghcr
   packages public in the GitHub UI, and register on Artifact Hub.
5. Update the docs to the published coordinates.
