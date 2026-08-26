import logging
import sys
import time

import redis

from app.automation.cycles import PostgresAutomationCycleStore
from app.automation.execution import PostgresPaperExecutionEngine
from app.automation.scheduler import (
    AutomationScheduler,
    PostgresAutomationDeploymentRepository,
)
from app.config import settings
from app.consumer import RedisQueueConsumer, default_job_handlers
from app.database import close_database_pool, database_pool, open_database_pool
from app.health import check_worker_readiness
from app.job_store import PostgresWorkerJobStore
from app.jobs import JobName, legacy_queue_names, supported_queue_names
from app.kill_switch import SupabaseKillSwitchGuard, UnavailableKillSwitchGuard
from app.strategy_execution_guard import PostgresStrategyExecutionGuard

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(settings.app_name)
logger.setLevel(logging.INFO)


def main() -> None:
    if "--healthcheck" in sys.argv:
        is_ready, failures = check_worker_readiness()
        if failures:
            logger.error("worker healthcheck failed: %s", ",".join(failures))
        raise SystemExit(0 if is_ready else 1)

    settings.validate_startup()
    open_database_pool()

    client = redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=2,
        socket_timeout=_redis_socket_timeout_seconds(),
    )
    disabled_job_names: set[JobName] = set()
    kill_switch_guard = (
        SupabaseKillSwitchGuard(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            timeout_seconds=settings.supabase_timeout_seconds,
        )
        if settings.auth_mode == "supabase"
        else UnavailableKillSwitchGuard("LOCAL_WORKER_EXECUTION_DISABLED")
    )
    consumer = RedisQueueConsumer(
        client=client,
        queues=supported_queue_names(),
        legacy_queues=legacy_queue_names(),
        handlers=default_job_handlers(
            logger,
            paper_execution_engine=PostgresPaperExecutionEngine(
                settings.database_url,
                kill_switch_reader=kill_switch_guard,
                pool=database_pool,
            ),
            disabled_job_names=disabled_job_names,
        ),
        poll_timeout_seconds=settings.worker_poll_timeout_seconds,
        worker_id=settings.worker_id,
        max_attempts=settings.worker_max_attempts,
        lock_ttl_seconds=settings.worker_lock_ttl_seconds,
        visibility_timeout_seconds=settings.worker_visibility_timeout_seconds,
        consumer_group=settings.worker_consumer_group,
        stream_maxlen=settings.worker_stream_maxlen,
        job_store=PostgresWorkerJobStore(settings.database_url, pool=database_pool),
        automation_cycle_store=PostgresAutomationCycleStore(
            settings.database_url, pool=database_pool
        ),
        database_pool=database_pool,
        kill_switch_guard=kill_switch_guard,
        strategy_execution_guard=PostgresStrategyExecutionGuard(
            settings.database_url,
            kill_switch_reader=kill_switch_guard,
            pool=database_pool,
        ),
        disabled_job_names=disabled_job_names,
        logger=logger,
    )
    scheduler = AutomationScheduler(
        repository=PostgresAutomationDeploymentRepository(
            settings.database_url, pool=database_pool
        ),
        queue_client=client,
        stream_maxlen=settings.worker_stream_maxlen,
    )
    logger.info("%s started queues=%s", settings.app_name, ",".join(consumer.queues))
    last_scheduler_scan = 0.0
    try:
        while True:
            now = time.monotonic()
            if (
                now - last_scheduler_scan
                >= settings.worker_automation_scheduler_interval_seconds
            ):
                last_scheduler_scan = now
                try:
                    enqueued = scheduler.enqueue_due_ticks()
                    if enqueued:
                        logger.info("enqueued automation ticks count=%s", enqueued)
                except Exception:
                    logger.exception("automation scheduler scan failed")

            did_work = consumer.poll_once()
            if did_work:
                continue

            if settings.worker_idle_sleep_seconds > 0:
                time.sleep(settings.worker_idle_sleep_seconds)
    finally:
        close_database_pool()


def _redis_socket_timeout_seconds() -> float:
    return max(5.0, settings.worker_poll_timeout_seconds + 2.0)


if __name__ == "__main__":
    main()
