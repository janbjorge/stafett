# stafett-worker

Self-hosted webhook delivery on your own Postgres. Your services call
`POST /enqueue`; Stafett commits the job, then delivers it with retries,
backoff, and a dead-letter queue.

One release runs two Deployments from one image. The command picks the role:

- `enqueue`: the HTTP API, behind a ClusterIP
  Service on port 8000. It has no auth, so keep it in-cluster.
- `deliver`: sends the HTTP requests.

Every pod first runs `setup` as an init container, which installs or
upgrades schema `stafett`.

## You need

- Postgres 14 or later, reachable over a direct connection, not a pooler.
- A database role that can create schema `stafett`, or owns it.
- Optionally, a signing secret. Without one, deliveries go out unsigned.

## Install

```bash
kubectl create namespace stafett
kubectl -n stafett create secret generic stafett-worker \
  --from-literal=DATABASE_URL='postgresql://user:password@host:5432/db' \
  --from-literal=STAFETT_SIGNING_SECRET="whsec_$(openssl rand -base64 24)"

helm install stafett-worker oci://ghcr.io/janbjorge/charts/stafett-worker \
  --version 0.3.0 -n stafett \
  --set secret.existingSecret=stafett-worker --wait
```

The notes printed after install show the in-cluster enqueue URL.

## Upgrade

A new release is a new chart version. Pass it as `--version`:

```bash
helm upgrade stafett-worker oci://ghcr.io/janbjorge/charts/stafett-worker \
  --version <new version> -n stafett \
  --reset-then-reuse-values --wait
```

## Values

`helm show values oci://ghcr.io/janbjorge/charts/stafett-worker --version 0.3.0`
prints every value with its comments. `values.schema.json` checks them on
install and upgrade, so a misspelt key fails before anything reaches the
cluster.

## Docs

`docs/deployment.md` in the Stafett repository.
