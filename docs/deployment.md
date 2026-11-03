# Deployment

Stafett runs next to your services, against a Postgres you already operate.
This page covers Kubernetes with Helm, plain Kubernetes manifests, and Docker
Compose.

## What you need

- **Postgres 17** (the version Stafett is tested on), reachable over a direct
  connection. No transaction pooler; see
  [Configuration](/docs/configuration).
- A database role that can create schema `stafett`, or owns it.
- Optionally, a signing secret, shared with the receivers that verify
  deliveries. Without one, deliveries go out unsigned.
- Outbound network access from the worker to your destinations.

Stafett needs no inbound access from the internet and never calls
stafett.dev.

## The image

The image is not published to a registry yet. Build it from the repository
root and push it to a registry your cluster can pull from:

```bash
docker build -f deploy/Dockerfile --target worker -t <registry>/stafett:edge .
docker push <registry>/stafett:edge
```

For a local kind cluster, load it instead: `kind load docker-image <image>`.

The image runs as a non-root user (uid 10001) and writes nothing to disk, so
it works with a read-only root filesystem; the chart and the plain manifest
set one. Its entrypoint takes one optional argument:

| Command | Does |
|---|---|
| `<image>` | Serves `STAFETT_ROLE`: the api or the worker. |
| `<image> setup` | Installs or upgrades schema `stafett`, then exits. Safe to run again and from several pods at once. |

## Kubernetes topology

```text
 namespace: stafett
 ┌────────────────────────────────────────────────────────────────┐
 │  your services                                                 │
 │      │ http://stafett-worker-api:8000/enqueue                  │
 │      ▼                                                         │
 │  Service stafett-worker-api (ClusterIP)                        │
 │      │                                                         │
 │      ▼                                                         │
 │  Deployment ...-api (N)           Deployment ...-worker (M)    │
 │  ┌────────────────────────┐       ┌─────────────────────────┐  │
 │  │ init: setup            │       │ init: setup             │  │
 │  │ api :8000              │       │ worker :8000 /healthz   │  │
 │  │ ready + live: /healthz │       │ live: /healthz          │  │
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

- No Ingress. The api has no authentication, so it must stay inside the
  cluster. Your services call
  `http://<service>.<namespace>:8000/enqueue`.
- Every pod runs `setup` as an init container, so no pod starts against an
  older schema than its image expects. pgqueuer's schema lock serialises
  concurrent runs.
- The worker's 60-second termination grace period gives deliveries in flight
  time to finish on a rollout. An attempt still running when it ends is cut
  off and retried, so the destination may see it twice.
- A worker whose delivery loop stopped answers `503` on `/healthz`, and the
  kubelet restarts it. The loop stops when the worker loses its database
  connection, for example on a Postgres restart or failover; delivery resumes
  after the restart, about 30 seconds later.
- The api's `/healthz` does not check the database. During a database outage
  the api stays Ready and answers `POST /enqueue` with `503`.
- Both pods meet the `restricted` Pod Security Standard.

## Install with Helm

stafett.dev serves the chart as a Helm repository:

```bash
helm repo add stafett https://stafett.dev/charts
helm repo update
```

Create the Secret yourself, so the database password and signing secret never
appear in Helm values or release history:

```bash
kubectl create namespace stafett
kubectl -n stafett create secret generic stafett-worker \
  --from-literal=DATABASE_URL='postgresql://user:password@host:5432/db' \
  --from-literal=STAFETT_SIGNING_SECRET="whsec_$(openssl rand -base64 24)"
# Leave out the STAFETT_SIGNING_SECRET line to deliver unsigned.

helm install stafett-worker stafett/stafett-worker -n stafett \
  --set secret.existingSecret=stafett-worker \
  --set image.repository=<registry>/stafett \
  --set image.tag=edge \
  --wait
```

Release name `stafett-worker` gives the same object names as the plain
manifest: Service `stafett-worker-api`, Deployments `stafett-worker-api` and
`stafett-worker-worker`. `--wait` fails the install if `setup` fails, for
example on a missing privilege. The notes printed after install show the
in-cluster enqueue URL.

Check it from inside the cluster. A namespace that enforces the `restricted`
Pod Security Standard refuses an ad-hoc `kubectl run curl` pod, so this runs
in the api container, which has Python:

```bash
kubectl -n stafett exec deploy/stafett-worker-api -c api -- python -c "
import urllib.request as u
request = u.Request('http://localhost:8000/enqueue', data=b'{\"hello\": \"world\"}',
                    headers={'content-type': 'application/json',
                             'stafett-url': 'https://example.com/'})
print(u.urlopen(request).read().decode())"
```

### Values

| Value | Default | Meaning |
|---|---|---|
| `image.repository` | `ghcr.io/janbjorge/stafett` | Image to run. Not published yet: set your own. |
| `image.tag` | chart `appVersion` (`edge`) | Image tag. |
| `image.pullPolicy` | `IfNotPresent` | |
| `imagePullSecrets` | `[]` | For a private registry. |
| `secret.existingSecret` | `""` | Name of a Secret with key `DATABASE_URL`, and `STAFETT_SIGNING_SECRET` to sign. Preferred. |
| `secret.databaseUrl` | `""` | Inline alternative. Ends up in the release, base64 only. |
| `secret.signingSecret` | `""` | Inline alternative. Empty: deliveries go out unsigned. Changing an inline secret rolls the pods. |
| `api.replicas` | `1` | |
| `api.env` | `{}` | Extra environment, `NAME: value`. |
| `api.resources` | 50m CPU, 128Mi requested; 256Mi limit | |
| `api.service.type` | `ClusterIP` | |
| `api.service.port` | `8000` | |
| `worker.replicas` | `1` | |
| `worker.env` | `{}` | Extra environment, e.g. `STAFETT_CONCURRENCY` or the retry settings. |
| `worker.resources` | 50m CPU, 128Mi requested; 256Mi limit | |
| `worker.terminationGracePeriodSeconds` | `60` | Keep it above `STAFETT_DELIVERY_TIMEOUT_SECONDS`. |
| `setup.resources` | 50m CPU, 128Mi requested; 256Mi limit | The `setup` init container. Needed in namespaces with a ResourceQuota. |
| `nodeSelector` | `{}` | Applies to both roles. |
| `tolerations` | `[]` | Applies to both roles. |

Every setting from [Configuration](/docs/configuration) can go in `api.env` or
`worker.env`, except `STAFETT_ROLE` and `STAFETT_PORT`: the chart sets the
role, and its probes expect port 8000.

A namespace with a ResourceQuota on CPU limits also needs
`api.resources.limits.cpu`, `worker.resources.limits.cpu`, and
`setup.resources.limits.cpu`. The chart sets no CPU limits by default.

### Upgrade

```bash
helm repo update
helm upgrade stafett-worker stafett/stafett-worker -n stafett \
  --reset-then-reuse-values --set image.tag=<new tag> --wait
```

`--reset-then-reuse-values` (Helm 3.14 or later) keeps your overrides and
picks up defaults the new chart adds. Plain `--reuse-values` skips those new
defaults. Keeping your values in a file and passing `-f values.yaml` works
too.

New pods run `setup` before they start, which upgrades the schema in place.
Old and new workers can share the queue during the rollout.

### Scale

- More enqueue throughput: raise `api.replicas`.
- More delivery throughput: raise `worker.replicas` or `STAFETT_CONCURRENCY`.
  Each worker pod holds one database connection; each api pod holds a pool of
  up to 10. Budget Postgres `max_connections` for
  `worker.replicas + 10 × api.replicas`, plus one per pod while `setup` runs.
- Watch the destination: it can receive `worker.replicas ×
  STAFETT_CONCURRENCY` requests at once.

## Plain Kubernetes manifest

`examples/kubernetes/stafett-worker.yaml` holds the same objects the chart
renders by default, with no templating. Create the Secret as above, then:

```bash
kubectl -n stafett apply -f examples/kubernetes/stafett-worker.yaml
```

The file's header has the full steps.

## Docker Compose

`examples/quickstart/docker-compose.yml` runs Postgres, `setup`, the api, the
worker, and a signature-verifying receiver. It is the
[Getting started](/docs/getting-started) stack. For a single host against
your own Postgres, keep its `setup`, `api`, and `worker` services, point
`DATABASE_URL` at your database, and generate your own signing secret.
Publish the api port on loopback or a private interface only.

The example stack has no healthchecks or restart policies. A worker that lost
its database connection stays down until restarted; see
[Troubleshooting](/docs/troubleshooting).

## Uninstall

```bash
helm uninstall stafett-worker -n stafett
```

This removes the Deployments, the Service, and a Secret the chart created
from inline values. It leaves a Secret you created yourself, and schema
`stafett` with every job in it. To remove the schema as well:

```sql
DROP SCHEMA stafett CASCADE;
```

That deletes every queued and dead job, their history, and pgqueuer's
statistics. It cannot be undone.
