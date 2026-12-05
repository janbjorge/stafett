# Deployment

Stafett runs next to your services, against a Postgres you already operate.
This page covers Kubernetes with Helm and Docker Compose. For plain YAML,
render the chart with `helm template`.

## What you need

- **Postgres 14 or later**, reachable over a direct connection. pgqueuer, the
  queue engine, is tested on 14 through 18. No transaction pooler; see
  [Configuration](reference.md#configuration).
- A database role that can create schema `stafett`, or owns it.
- Optionally, a signing secret, shared with the receivers that verify
  deliveries. Without one, deliveries go out unsigned.
- Outbound network access from `deliver` to your destinations.

Stafett needs no inbound access from the internet and never calls
stafett.dev.

## Files

| What | Where |
|---|---|
| Helm chart | `oci://ghcr.io/janbjorge/charts/stafett` |
| Chart values, with comments | [values.yaml](../deploy/helm/stafett/values.yaml) |
| Values schema | [values.schema.json](../deploy/helm/stafett/values.schema.json) |
| Image | `ghcr.io/janbjorge/stafett` |

Install with Helm:

```bash
helm install stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version 0.3.0 -n stafett \
  --set database.existingSecret=stafett
```

The full steps, the Secret included, are under "Install with Helm" below.

Editors that read a `$schema` comment, such as VS Code with a YAML
extension, check and complete your own values file against the schema:

```yaml
# yaml-language-server: $schema=<checkout>/deploy/helm/stafett/values.schema.json
enqueue:
  replicas: 2
```

## The image

Stafett is one image, `ghcr.io/janbjorge/stafett`. Its command picks the
role.

The chart's default tag is its release version. To pull from your own
registry instead, mirror the image there and add
`--set image.repository=<registry>/stafett`.

It runs as a non-root user (uid 10001) and writes nothing to disk, so it
works with a read-only root filesystem; the chart sets one.
The command picks the role:

| Command | Does |
|---|---|
| `<image> enqueue` | The HTTP API: `POST /enqueue` and `GET /healthz`. |
| `<image> deliver` | The delivery loop: signs and sends each job, with retries. |
| `<image> setup` | Installs or upgrades schema `stafett`, then exits. Safe to run again and from several pods at once. |

## Kubernetes topology

```text
 namespace: stafett
 ┌────────────────────────────────────────────────────────────────┐
 │  your services                                                 │
 │      │ http://stafett-enqueue:8000/enqueue                     │
 │      ▼                                                         │
 │  Service stafett-enqueue (ClusterIP)                           │
 │      │                                                         │
 │      ▼                                                         │
 │  Deployment ...-enqueue (N)       Deployment ...-deliver (M)   │
 │  ┌────────────────────────┐       ┌─────────────────────────┐  │
 │  │ init: setup            │       │ init: setup             │  │
 │  │ enqueue :8000          │       │ deliver (no port)       │  │
 │  │ ready + live: /healthz │       │                         │  │
 │  │ env: DATABASE_URL      │       │ grace period: 60 s      │  │
 │  │                        │       │ env: DATABASE_URL,      │  │
 │  │                        │       │   STAFETT_SIGNING_SECRET│  │
 │  └────────────┬───────────┘       └───────┬──────────┬──────┘  │
 │               │                           │          │         │
 └───────────────┼───────────────────────────┼──────────┼─────────┘
                 │                           │          │
                 └───────────────────────────┤          ▼
                                             ▼    destinations
                               your Postgres (direct)
```

- No Ingress. `enqueue` has no authentication, so it must stay inside the
  cluster. Your services call
  `http://<service>.<namespace>:8000/enqueue`.
- Every pod runs `setup` as an init container, so no pod starts against an
  older schema than its image expects. pgqueuer's schema lock serialises
  concurrent runs.
- `deliver`'s 60-second termination grace period gives deliveries in flight
  time to finish on a rollout. An attempt still running when it ends is cut
  off and retried, so the destination may see it twice.
- `deliver` has no port and no probe. It exits when it loses its database
  connection, for example on a Postgres restart or failover, and the kubelet
  restarts it. Delivery resumes after the restart.
- `enqueue`'s `/healthz` does not check the database. During a database
  outage `enqueue` stays Ready and answers `POST /enqueue` with `503`.
- Both pods meet the `restricted` Pod Security Standard.

## Install with Helm

The chart is `oci://ghcr.io/janbjorge/charts/stafett`.

To read the chart before you install it:

```bash
helm show readme oci://ghcr.io/janbjorge/charts/stafett --version 0.3.0   # what it installs, in short
helm show values oci://ghcr.io/janbjorge/charts/stafett --version 0.3.0   # every value, with comments
helm template stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version 0.3.0 \
  --set database.existingSecret=stafett  # the exact objects it applies
```

Create the Secret yourself, so the database password and signing secret never
appear in Helm values or release history:

```bash
kubectl create namespace stafett
kubectl -n stafett create secret generic stafett \
  --from-literal=DATABASE_URL='postgresql://user:password@host:5432/db' \
  --from-literal=STAFETT_SIGNING_SECRET="whsec_$(openssl rand -base64 24)"
# Leave out the STAFETT_SIGNING_SECRET line to deliver unsigned.

helm install stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version 0.3.0 -n stafett \
  --set database.existingSecret=stafett \
  --wait
```

Release name `stafett` gives these object names: Service `stafett-enqueue`,
Deployments `stafett-enqueue` and `stafett-deliver`. `--wait` fails the
install if `setup` fails, for example on a missing privilege. The notes
printed after install show the in-cluster enqueue URL.

Check it from inside the cluster. A namespace that enforces the `restricted`
Pod Security Standard refuses an ad-hoc `kubectl run curl` pod, so this runs
in the enqueue container, which has Python:

```bash
kubectl -n stafett exec deploy/stafett-enqueue -c enqueue -- python -c "
import urllib.request as u
request = u.Request('http://localhost:8000/enqueue', data=b'{\"hello\": \"world\"}',
                    headers={'content-type': 'application/json',
                             'stafett-url': 'https://example.com/'})
print(u.urlopen(request).read().decode())"
```

`helm test stafett -n stafett` runs a check of `/healthz` as a Pod.

### Network policy

The enqueue API has no auth. With `networkPolicy.enabled=true`, only the
peers in `networkPolicy.from` reach enqueue on port 8000 (default: pods in
the release's namespace), and nothing reaches deliver. Egress stays open.
With the ServiceMonitor on, add your Prometheus's namespace to `from`. It
needs a CNI that enforces NetworkPolicy.

```bash
helm upgrade --install stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version 0.3.0 -n stafett \
  --set database.existingSecret=stafett --set networkPolicy.enabled=true \
  --set 'networkPolicy.from[0].namespaceSelector.matchLabels.kubernetes\.io/metadata\.name=apps'
```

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
  --version 0.3.0 -n stafett \
  --set database.existingSecret=mydb-app --set database.key=uri \
  --set signing.existingSecret=stafett-signing --wait
```

### Rotate a secret

Pods read Secrets only at start, so after a Secret changes, restart both
roles. For a new signing secret, follow
[Signing secret rotation](operations.md#signing-secret-rotation) first.

```bash
kubectl -n stafett rollout restart deployment -l app.kubernetes.io/instance=stafett
```

### Values

The chart's [values.yaml](../deploy/helm/stafett/values.yaml) has
every default, with comments.

`values.schema.json` checks every value on install and upgrade. A misspelt
key, such as `enqueue.replica`, fails with an error naming it before anything
reaches the cluster.

### Upgrade

```bash
helm upgrade stafett oci://ghcr.io/janbjorge/charts/stafett \
  --version <new version> -n stafett \
  --reset-then-reuse-values --wait
```

`--reset-then-reuse-values` (Helm 3.14 or later) keeps your overrides and
picks up defaults the new chart adds. Plain `--reuse-values` skips those new
defaults. Keeping your values in a file and passing `-f values.yaml` works
too.

New pods run `setup` before they start, which upgrades the schema in place.
Old and new `deliver` pods can share the queue during the rollout.

### Scale

- More enqueue throughput: raise `enqueue.replicas`.
- More delivery throughput: raise `deliver.replicas` or `STAFETT_CONCURRENCY`.
  Each `deliver` pod holds one database connection; each `enqueue` pod holds a
  pool of up to 10. Budget Postgres `max_connections` for
  `deliver.replicas + 10 × enqueue.replicas`, plus one per pod while `setup`
  runs.
- Watch the destination: it can receive `deliver.replicas ×
  STAFETT_CONCURRENCY` requests at once.

## Docker Compose

`examples/quickstart/compose.yaml` is for a laptop: it brings its own
Postgres and a receiver. For a single host against your own Postgres, use
`deploy/compose/compose.yaml`. It runs `setup`, `enqueue`, and `deliver`
with restart policies, a healthcheck, a read-only root filesystem, and capped
logs.

```bash
curl -fsSLO https://stafett.dev/production/compose.yaml
curl -fsSL https://stafett.dev/production/env.example -o .env
# edit .env: DATABASE_URL and STAFETT_SIGNING_SECRET
docker compose up -d --wait
```

`enqueue` listens on `127.0.0.1:8000` only, because it has no
authentication. Delete the `STAFETT_SIGNING_SECRET` line in
`compose.yaml` to deliver unsigned.

- **Upgrade:** change the image tag in `compose.yaml`, then
  `docker compose pull && docker compose up -d --wait`. `setup` runs first.
- **Scale:** `docker compose up -d --wait --scale deliver=3`. Budget
  Postgres connections as under [Scale](#scale).
- **Logs:** `docker compose logs -f deliver`.
- **Dashboard:** `ssh -L 8000:127.0.0.1:8000 host`, then open
  http://localhost:8000/dashboard/.

A `deliver` that loses its database connection exits and restarts; see
[Troubleshooting](operations.md#jobs-stay-queued-and-nothing-is-delivered).

## Uninstall

```bash
helm uninstall stafett -n stafett
```

This removes the Deployments and the Service. It leaves your Secret, and
schema `stafett` with every job in it. To remove the schema as well:

```sql
DROP SCHEMA stafett CASCADE;
```

That deletes every queued and dead job, their history, and pgqueuer's
statistics. It cannot be undone.
