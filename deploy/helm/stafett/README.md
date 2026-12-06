# stafett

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
kubectl -n stafett create secret generic stafett \
  --from-literal=DATABASE_URL='postgresql://user:password@host:5432/db' \
  --from-literal=STAFETT_SIGNING_SECRET="whsec_$(openssl rand -base64 24)"

helm install stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version 0.4.0 -n stafett \
  --set database.existingSecret=stafett --wait
```

The notes printed after install show the in-cluster enqueue URL.

### Use an existing Secret

A Secret an operator made works too, if it is in the release's namespace.
CloudNativePG's `<cluster>-app` Secret, here for a cluster named `mydb`,
holds the connection string under key `uri`, and its role owns the database,
so `setup` can create schema `stafett`. The signing secret goes in a Secret
of your own:

```bash
kubectl -n stafett create secret generic stafett-signing \
  --from-literal=STAFETT_SIGNING_SECRET="whsec_$(openssl rand -base64 24)"
helm install stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version 0.4.0 -n stafett \
  --set database.existingSecret=mydb-app --set database.key=uri \
  --set signing.existingSecret=stafett-signing --wait
```

## Test

`helm test stafett -n stafett` starts a Pod that calls `/healthz` on the
enqueue Service.

## Metrics

The enqueue Service serves Prometheus metrics at `/metrics`. With the
Prometheus Operator, add a ServiceMonitor; the label is the one your
Prometheus selects by:

```bash
--set metrics.serviceMonitor.enabled=true \
--set metrics.serviceMonitor.labels.release=kube-prometheus-stack
```

## Network policy

`networkPolicy.enabled=true` lets only the peers in `networkPolicy.from`
reach enqueue on port 8000, and deliver accepts no traffic at all. With
`from` empty, the peers are the pods in the release's namespace. Egress
stays open, and your CNI must enforce NetworkPolicy for any of this to
apply.

## Scale and spread

Set `enqueue.replicas` and `deliver.replicas`. Above one replica, a role
gets a PodDisruptionBudget. A `topologySpreadConstraints` entry without a
`labelSelector` gets one that matches its own role, so it spreads each role.

## Rotate a secret

Pods read Secrets only at start, so restart them after a Secret changes.
A new signing secret also needs your receivers to accept it first; see
[Signing secret rotation](https://stafett.dev/docs/operations.html#signing-secret-rotation).

```bash
kubectl -n stafett rollout restart deployment -l app.kubernetes.io/instance=stafett
```

## Upgrade

A new release is a new chart version. Pass it as `--version`:

```bash
helm upgrade stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version <new version> -n stafett \
  --reset-then-reuse-values --wait
```

## Values

`helm show values oci://ghcr.io/janbjorge/charts/stafett --version 0.4.0`
prints every value with its comments. `values.schema.json` checks them on
install and upgrade, so a misspelt key fails before anything reaches the
cluster.

## Docs

[Deployment](https://stafett.dev/docs/deployment.html) and
[Operations](https://stafett.dev/docs/operations.html).
