# stafett-worker

Self-hosted webhook delivery on your own Postgres. Your services call
`POST /enqueue`; Stafett commits the job, then delivers it with retries,
backoff, and a dead-letter queue.

One release runs two Deployments, one image each:

- `enqueue` (`<repository>-enqueue`): the HTTP API, behind a ClusterIP
  Service on port 8000. It has no auth, so keep it in-cluster.
- `deliver` (`<repository>-deliver`): sends the HTTP requests.

Every pod first runs `setup` as an init container, which installs or
upgrades schema `stafett`.

## You need

- Postgres 14 or later, reachable over a direct connection, not a pooler.
- A database role that can create schema `stafett`, or owns it.
- Optionally, a signing secret. Without one, deliveries go out unsigned.

## Install

```bash
helm repo add stafett https://stafett.dev/charts
helm repo update

kubectl create namespace stafett
kubectl -n stafett create secret generic stafett-worker \
  --from-literal=DATABASE_URL='postgresql://user:password@host:5432/db' \
  --from-literal=STAFETT_SIGNING_SECRET="whsec_$(openssl rand -base64 24)"

helm install stafett-worker stafett/stafett-worker -n stafett \
  --set secret.existingSecret=stafett-worker --wait
```

The images are not published yet: add
`--set image.repository=<registry>/stafett` for a registry your cluster can
pull from. The notes printed after install show the in-cluster enqueue URL.

## Upgrade

```bash
helm repo update
helm upgrade stafett-worker stafett/stafett-worker -n stafett \
  --reset-then-reuse-values --wait
```

## Values

`helm show values stafett/stafett-worker` prints every value with its
comments. `values.schema.json` checks them on install and upgrade, so a
misspelt key fails before anything reaches the cluster.

## Docs

https://stafett.dev/docs/deployment
