# Troubleshooting

## LISTEN/NOTIFY under pgbouncer / pooled proxies
Transaction pooling does not preserve the session a listener needs.
Fix: use a separate direct, non-pooled connection for the listener
(`LISTENER_DATABASE_URL`). Same rule on Fly.io: do not point the listener
at a transaction-pooled Postgres proxy.

## Table bloat
High-churn job rows need autovacuum tuning. Recommended settings: TODO.
