import logging
import sys

import redis

from app.config import settings
from app.consumer import RedisQueueConsumer, default_job_handlers
from app.health import check_worker_readiness
from app.job_store import PostgresWorkerJobStore
from app.jobs import supported_queue_names
from app.kill_switch import SupabaseKillSwitchGuard

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(settings.app_name)


def main() -> None:
    if "--healthcheck" in sys.argv:
        is_ready, failures = check_worker_readiness()
        if failures:
            logger.error("worker healthcheck failed: %s", ",".join(failures))
        raise SystemExit(0 if is_ready else 1)

    client = redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=2,
        socket_timeout=5,
    )
    consumer = RedisQueueConsumer(
        client=client,
        queues=supported_queue_names(),
        handlers=default_job_handlers(logger),
        poll_timeout_seconds=settings.worker_poll_timeout_seconds,
        worker_id=settings.worker_id,
        max_attempts=settings.worker_max_attempts,
        lock_ttl_seconds=settings.worker_lock_ttl_seconds,
        job_store=PostgresWorkerJobStore(settings.database_url),
        kill_switch_guard=SupabaseKillSwitchGuard(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            timeout_seconds=settings.supabase_timeout_seconds,
        ),
        logger=logger,
    )
    logger.info("%s started queues=%s", settings.app_name, ",".join(consumer.queues))
    consumer.run_forever(idle_sleep_seconds=settings.worker_idle_sleep_seconds)


if __name__ == "__main__":
    main()
