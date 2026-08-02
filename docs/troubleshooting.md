# Troubleshooting

## LISTEN/NOTIFY under pgbouncer
Transaction pooling does not preserve the session a listener needs.
Fix: use a separate direct, non-pooled connection for the listener.

## Table bloat
High-churn job rows need autovacuum tuning. Recommended settings: TODO.
