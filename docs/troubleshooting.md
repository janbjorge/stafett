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

High-churn queue and attempt tables (`pgqueuer`, `stafett_jobs`,
`stafett_delivery_attempts`) turn over quickly. Default autovacuum is often too
timid once the tables hold millions of dead tuples.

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

ALTER TABLE stafett_delivery_attempts SET (
    autovacuum_vacuum_scale_factor = 0.05,
    autovacuum_analyze_scale_factor = 0.02
);
```

Also keep an eye on:

- `n_dead_tup` vs `n_live_tup` in `pg_stat_user_tables`
- wraparound risk (`age(datfrozenxid)` on the database)
- index bloat on the hot claim indexes (`pgqueuer` entrypoint/`execute_after`,
  `stafett_jobs` tenant/status)

If vacuum cannot keep up, lower the scale factors further or raise
`autovacuum_max_workers` at the instance level — do not disable autovacuum.
