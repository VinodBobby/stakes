"""Daily jobs published after a session's ingestion and regime complete.

The ``data_ingestion`` handler calls :meth:`PostIngestionScheduler.
enqueue_for_session` once the latest session has its regime row. It publishes
the market scans, one ``holdings_review`` per active connected account of every
recommendations-enabled account, and one ``plan_outcomes`` run per account that
still has plans without an outcome. Every job has a stable request key and is
published with the atomic publish-once script, so a retried ingestion never
publishes a job twice.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date
from typing import Any, Protocol

import psycopg
from stakes_market_signals.regime import RegimeSnapshot
from stakes_runtime.database import PostgresConnectionPool

from app.holdings_review import HOLDINGS_REVIEW_QUEUE, build_holdings_review_job
from app.jobs import stream_queue_name
from app.market_data_ingestion import PUBLISH_ONCE_SCRIPT

logger = logging.getLogger(__name__)

PLAN_OUTCOMES_QUEUE = "stakes:plan_outcomes"
MARKER_TTL_SECONDS = 21 * 24 * 60 * 60


class ScanScheduler(Protocol):
    def enqueue_for_session(
        self, session_date: str, regime: RegimeSnapshot | None = None
    ) -> int: ...


class DailyAccountSource(Protocol):
    def holdings_review_accounts(self) -> list[tuple[str, str]]:
        """``(platform_account_id, connected_financial_account_id)`` pairs."""
        ...

    def plan_outcome_accounts(self) -> list[str]: ...


class QueueClient(Protocol):
    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Any: ...


class MemoryDailyAccountSource:
    def __init__(
        self,
        *,
        holdings: list[tuple[str, str]] | None = None,
        outcomes: list[str] | None = None,
    ) -> None:
        self.holdings = list(holdings or [])
        self.outcomes = list(outcomes or [])

    def holdings_review_accounts(self) -> list[tuple[str, str]]:
        return sorted(self.holdings)

    def plan_outcome_accounts(self) -> list[str]:
        return sorted(self.outcomes)


class PostgresDailyAccountSource:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def holdings_review_accounts(self) -> list[tuple[str, str]]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select settings.platform_account_id,
                           account.connected_financial_account_id
                    from account_settings settings
                    join connected_financial_accounts account
                      on account.platform_account_id = settings.platform_account_id
                    where settings.settings -> 'recommendations_enabled'
                          = 'true'::jsonb
                      and account.status = 'active'
                    order by 1, 2
                    """
                )
                return [(str(row[0]), str(row[1])) for row in cursor.fetchall()]

    def plan_outcome_accounts(self) -> list[str]:
        # Not filtered by recommendations_enabled: tracking continues for open
        # plans after an account opts out, so the evidence record stays complete.
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct plan.platform_account_id
                    from trade_plans plan
                    where not exists (
                      select 1 from plan_outcomes outcome
                      where outcome.plan_id = plan.id
                    )
                    order by 1
                    """
                )
                return [str(row[0]) for row in cursor.fetchall()]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class PostIngestionScheduler:
    def __init__(
        self,
        *,
        queue_client: QueueClient,
        scans: ScanScheduler,
        accounts: DailyAccountSource,
        stream_maxlen: int = 10_000,
    ) -> None:
        self.queue_client = queue_client
        self.scans = scans
        self.accounts = accounts
        self.stream_maxlen = stream_maxlen

    def enqueue_for_session(
        self,
        session_date: str,
        regime: RegimeSnapshot | None = None,
    ) -> int:
        scans = self.scans.enqueue_for_session(session_date, regime)
        session = date.fromisoformat(session_date)
        reviews = 0
        for (
            platform_account_id,
            connected_id,
        ) in self.accounts.holdings_review_accounts():
            job = build_holdings_review_job(
                platform_account_id=platform_account_id,
                connected_financial_account_id=connected_id,
                requested_by_user_id="system",
                trace_id=f"holdings-review-{session_date}",
                session_date=session,
            )
            reviews += self._publish(HOLDINGS_REVIEW_QUEUE, "holdings-review", job)
        outcomes = 0
        for platform_account_id in self.accounts.plan_outcome_accounts():
            job = build_plan_outcomes_job(
                platform_account_id=platform_account_id, session_date=session_date
            )
            outcomes += self._publish(PLAN_OUTCOMES_QUEUE, "plan-outcomes", job)
        if reviews or outcomes:
            logger.info(
                "enqueued post-ingestion jobs session=%s reviews=%s outcomes=%s",
                session_date,
                reviews,
                outcomes,
            )
        return scans + reviews + outcomes

    def _publish(self, queue: str, marker: str, job: dict[str, Any]) -> int:
        published = self.queue_client.eval(
            PUBLISH_ONCE_SCRIPT,
            2,
            stream_queue_name(queue),
            f"stakes:{marker}:enqueued:{job['request_key']}",
            str(self.stream_maxlen),
            str(job["job_id"]),
            json.dumps(job, sort_keys=True),
            str(MARKER_TTL_SECONDS),
        )
        return 1 if int(published or 0) == 1 else 0


def plan_outcomes_request_key(platform_account_id: str, session_date: str) -> str:
    return f"{platform_account_id}:plan-outcomes:{session_date}"


def build_plan_outcomes_job(
    *,
    platform_account_id: str,
    session_date: str,
) -> dict[str, Any]:
    request_key = plan_outcomes_request_key(platform_account_id, session_date)
    job_id = f"job-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"
    trace_id = f"plan-outcomes-{session_date}"
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": "system",
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "environment": "worker",
    }
    return {
        "schema_version": 1,
        "attempts": 0,
        "job_id": job_id,
        "job_name": "plan_outcomes",
        "queue_name": PLAN_OUTCOMES_QUEUE,
        **context,
        "context": context,
        "request_key": request_key,
        "payload": {"session_date": session_date},
    }
