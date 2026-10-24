"""The usage report to stafett.dev: counts and versions, nothing else (ADR 0002).

A background loop that never raises into the worker. A portal outage, a
revoked key, or blocked egress only produce log lines; delivery goes on.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import asyncpg
import httpx2
from pydantic import SecretStr

from stafett_worker import __version__
from stafett_worker.settings import Role

_log = logging.getLogger(__name__)

MAX_BUCKETS = 288
HEARTBEAT_FRESH = timedelta(minutes=1)
HEARTBEAT_PRUNE = timedelta(hours=1)
REPORTED_RETENTION = timedelta(days=7)
# Any constant works; it only has to be the same in every replica.
REPORT_LOCK = 0x5374616665747401


class Reporter:
    def __init__(
        self,
        pool: asyncpg.Pool,
        client: httpx2.AsyncClient,
        *,
        url: str,
        license_key: SecretStr,
    ) -> None:
        self.pool = pool
        self.client = client
        self.url = url
        self.license_key = license_key

    async def run(self, interval: timedelta) -> None:
        while True:
            try:
                await self.report_once()
            except Exception:
                _log.warning("usage report failed; retrying next cycle", exc_info=True)
            await asyncio.sleep(interval.total_seconds())

    async def report_once(self) -> None:
        async with self.pool.acquire() as connection:
            # Session-level, so no transaction stays open across the POST.
            if not await connection.fetchval(
                """
                SELECT pg_try_advisory_lock($1)
                """,
                REPORT_LOCK,
            ):
                return
            try:
                await self._report(connection)
            finally:
                await connection.execute(
                    """
                    SELECT pg_advisory_unlock($1)
                    """,
                    REPORT_LOCK,
                )

    async def _report(
        self, connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record]
    ) -> None:
        await connection.execute(
            """
            DELETE FROM stafett.workers WHERE seen_at < now() - $1::INTERVAL
            """,
            HEARTBEAT_PRUNE,
        )
        await connection.execute(
            """
            DELETE FROM stafett.usage
            WHERE reported_at IS NOT NULL
              AND bucket_start < now() - $1::INTERVAL
            """,
            REPORTED_RETENTION,
        )
        buckets = await connection.fetch(
            """
            SELECT bucket_start, attempts, delivered, retried, dead,
                   delivered_bytes, updated_at
            FROM stafett.usage
            WHERE reported_at IS NULL OR updated_at > reported_at
            ORDER BY bucket_start
            LIMIT $1
            """,
            MAX_BUCKETS,
        )
        replicas = {role.value: 0 for role in Role}
        for row in await connection.fetch(
            """
            SELECT role, count(*) AS n FROM stafett.workers
            WHERE seen_at >= now() - $1::INTERVAL
            GROUP BY role
            """,
            HEARTBEAT_FRESH,
        ):
            replicas[row["role"]] = row["n"]
        server_version: str = await connection.fetchval(
            """
            SHOW server_version
            """
        )

        response = await self.client.post(
            self.url,
            headers={"authorization": f"Bearer {self.license_key.get_secret_value()}"},
            json={
                "worker_version": __version__,
                "postgres_version": server_version.split()[0],
                "replicas": replicas,
                "buckets": [
                    {
                        "start": row["bucket_start"].isoformat().replace("+00:00", "Z"),
                        "attempts": row["attempts"],
                        "delivered": row["delivered"],
                        "retried": row["retried"],
                        "dead": row["dead"],
                        "delivered_bytes": row["delivered_bytes"],
                    }
                    for row in buckets
                ],
            },
        )
        if response.status_code == 401:
            _log.error(
                "stafett.dev rejected the license key; delivery continues, "
                "but usage is not reported"
            )
            return
        if not response.is_success:
            _log.warning(
                "usage report not accepted; retrying next cycle",
                extra={"status_code": response.status_code},
            )
            return
        # Marked with the updated_at that was sent, not now(): a replica that
        # flushed in the meantime leaves the bucket changed for the next cycle.
        await connection.execute(
            """
            UPDATE stafett.usage AS u SET reported_at = sent.updated_at
            FROM unnest($1::TIMESTAMPTZ[], $2::TIMESTAMPTZ[])
                AS sent (bucket_start, updated_at)
            WHERE u.bucket_start = sent.bucket_start
            """,
            [row["bucket_start"] for row in buckets],
            [row["updated_at"] for row in buckets],
        )
