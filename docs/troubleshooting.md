# Troubleshooting

## LISTEN/NOTIFY under pgbouncer / pooled proxies

Transaction pooling does not preserve the session a listener needs. Postgres
`LISTEN` is connection-scoped: when pgbouncer hands the same backend connection
to another client, the subscription is gone and NOTIFY payloads are dropped
silently.

Fix: use a separate **direct, non-pooled** connection for the listener
(`STAFETT_LISTENER_DATABASE_URL` / `LISTENER_DATABASE_URL`). Keep ordinary query
traffic on the pooled URL if you want; never point the listener or migrations
at a transaction-pooled proxy.

Same rule on Fly.io Managed Postgres: the app pool may use the pooled URL, but
the SSE change-feed listener and `pgq` worker LISTEN connection must use the
direct DSN.

## Table bloat and autovacuum

High-churn queue and log tables (`pgqueuer`, `pgqueuer_log`, `stafett_jobs`)
turn over quickly. `pgqueuer` is the worst of them: a row is deleted on every
successful delivery. `pgqueuer_log` is append-only rather than churning, but it
grows without bound and is what the dashboard's attempt history reads.

pgqueuer ships its own recommended settings — `pgq autovac` prints them, and
`--rollback` resets them — which is the better starting point for its tables
than the values below.

Recommended starting points on the Stafett database (tune from `pg_stat_user_tables`
after a few days of production traffic):

```sql
-- Queue / job tables: vacuum sooner, analyze often enough for claim plans.
ALTER TABLE pgqueuer SET (
    autovacuum_vacuum_scale_factor = 0.05,
    autovacuum_analyze_scale_factor = 0.02,
    autovacuum_vacuum_cost_delay = 2
);

ALTER TABLE stafett_jobs SET (
    autovacuum_vacuum_scale_factor = 0.05,
    autovacuum_analyze_scale_factor = 0.02
);

ALTER TABLE pgqueuer_log SET (
    autovacuum_vacuum_scale_factor = 0.05,
    autovacuum_analyze_scale_factor = 0.02
);
```

Also keep an eye on:

- `n_dead_tup` vs `n_live_tup` in `pg_stat_user_tables`
- wraparound risk (`age(datfrozenxid)` on the database)
- index bloat on the hot claim indexes (`pgqueuer` entrypoint/`execute_after`,
  `pgqueuer_log (job_id, created DESC)`, `stafett_jobs` tenant/`updated_at`)

If vacuum cannot keep up, lower the scale factors further or raise
`autovacuum_max_workers` at the instance level — do not disable autovacuum.
