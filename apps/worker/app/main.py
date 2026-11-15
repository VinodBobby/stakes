import logging
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import redis
from stakes_runtime.config import NotificationEmailProvider, WorkerProfile

from app.ai_generation import (
    AiGenerationHandler,
    PostgresAiArtifactStore,
    RedisExplanationEnqueuer,
)
from app.ai_provider import default_ai_provider
from app.alpaca import (
    default_alpaca_calendar_gateway,
    default_alpaca_historical_bars_gateway,
)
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
from app.holdings_review import (
    HoldingsReviewHandler,
    PostgresHoldingsReviewRepository,
)
from app.job_store import PostgresWorkerJobStore
from app.jobs import (
    JobName,
    WorkerQueueClass,
    legacy_queue_names,
    queue_classes_for_profile,
    supported_queue_names,
)
from app.kill_switch import SupabaseKillSwitchGuard, UnavailableKillSwitchGuard
from app.market_calendar import MarketCalendar
from app.market_data_ingestion import (
    DataIngestionHandler,
    MarketDataIngestionScheduler,
    PostgresMarketFeatureRepository,
    PostgresMarketRegimeRepository,
)
from app.market_scan import (
    MarketScanHandler,
    MarketScanScheduler,
    PostgresMarketScanStore,
    PostgresScanAccountSource,
    PostgresScanMarketInputs,
    TradeCallFanOut,
    default_asset_validator,
)
from app.notifications.audience import SupabaseAudienceSource
from app.notifications.delivery import (
    NotificationDeliveryHandler,
    PostgresDeliveryRepository,
)
from app.notifications.fanout import (
    NotificationFanoutHandler,
    PostgresFanoutRepository,
)
from app.notifications.imports import (
    ContactImportHandler,
    PostgresContactImportRepository,
)
from app.notifications.relay import NotificationOutboxRelay, NotificationRelayRepository
from app.notifications.senders import ConsoleEmailSender, SmtpEmailSender
from app.plan_notifications import FanoutPublisher, PostgresPlanNotificationStore
from app.plan_outcomes import PlanOutcomeHandler, PostgresPlanOutcomeRepository
from app.post_ingestion_scheduler import (
    PostgresDailyAccountSource,
    PostIngestionScheduler,
)
from app.pre_open_check import (
    PostgresPreOpenRepository,
    PreOpenCheckHandler,
    PreOpenCheckScheduler,
)
from app.strategy_execution_guard import PostgresStrategyExecutionGuard
from app.trade_calls import (
    PostgresRegimeReader,
    PostgresTradeCallMarketInputs,
    PostgresTradeCallResultStore,
    VerifiedTradeCallHandler,
    default_latest_quote_gateway,
)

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
    paper_execution_engine = PostgresPaperExecutionEngine(
        settings.database_url,
        kill_switch_reader=kill_switch_guard,
        pool=database_pool,
    )
    job_store = PostgresWorkerJobStore(settings.database_url, pool=database_pool)
    automation_cycle_store = PostgresAutomationCycleStore(
        settings.database_url, pool=database_pool
    )
    strategy_execution_guard = PostgresStrategyExecutionGuard(
        settings.database_url,
        kill_switch_reader=kill_switch_guard,
        pool=database_pool,
    )
    audience_source = (
        SupabaseAudienceSource(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            timeout_seconds=settings.supabase_timeout_seconds,
        )
        if settings.supabase_url and settings.supabase_service_role_key
        else None
    )
    email_sender = (
        SmtpEmailSender(
            host=settings.notifications.smtp_host,
            port=settings.notifications.smtp_port,
            username=settings.notifications.smtp_username,
            password=settings.notifications.smtp_password,
        )
        if settings.notifications.email_provider == NotificationEmailProvider.SMTP
        else ConsoleEmailSender(logger)
    )
    notification_delivery_handler = NotificationDeliveryHandler(
        repository=PostgresDeliveryRepository(
            settings.database_url,
            pool=database_pool,
        ),
        sender=email_sender,
        settings=settings.notifications,
        audience_source=audience_source,
    )
    notification_fanout_handler = NotificationFanoutHandler(
        repository=PostgresFanoutRepository(
            settings.database_url,
            pool=database_pool,
        ),
        settings=settings.notifications,
        audience_source=audience_source,
    )
    contact_import_handler = ContactImportHandler(
        repository=PostgresContactImportRepository(
            settings.database_url,
            pool=database_pool,
            confirmation_daily_cap=settings.notifications.confirmation_daily_cap,
        )
    )
    market_calendar = MarketCalendar(default_alpaca_calendar_gateway())
    market_data_delay = timedelta(minutes=settings.market_data_ingestion_delay_minutes)
    market_feature_repository = PostgresMarketFeatureRepository(
        settings.database_url,
        pool=database_pool,
    )
    scan_accounts = PostgresScanAccountSource(settings.database_url, pool=database_pool)
    market_scan_scheduler = MarketScanScheduler(
        queue_client=client,
        accounts=scan_accounts,
        universe_id=settings.market_data_universe_id,
        stream_maxlen=settings.worker_stream_maxlen,
    )
    plan_notification_store = PostgresPlanNotificationStore(
        settings.database_url, pool=database_pool
    )
    plan_notification_publisher = FanoutPublisher(
        client, stream_maxlen=settings.worker_stream_maxlen
    )
    post_ingestion_scheduler = PostIngestionScheduler(
        queue_client=client,
        scans=market_scan_scheduler,
        accounts=PostgresDailyAccountSource(settings.database_url, pool=database_pool),
        stream_maxlen=settings.worker_stream_maxlen,
    )
    data_ingestion_handler = DataIngestionHandler(
        repository=market_feature_repository,
        gateway=default_alpaca_historical_bars_gateway(),
        calendar=market_calendar,
        feed=settings.alpaca.market_data_feed,
        post_close_delay=market_data_delay,
        regime_repository=PostgresMarketRegimeRepository(
            settings.database_url, pool=database_pool
        ),
        post_ingestion=post_ingestion_scheduler.enqueue_for_session,
    )
    market_scan_handler = MarketScanHandler(
        market=PostgresScanMarketInputs(settings.database_url, pool=database_pool),
        accounts=scan_accounts,
        store=PostgresMarketScanStore(settings.database_url, pool=database_pool),
        fan_out=TradeCallFanOut(
            queue_client=client,
            assets=default_asset_validator(),
            queue_name=settings.execution.trade_call_queue_name,
            stream_maxlen=settings.worker_stream_maxlen,
        ),
        calendar=market_calendar,
        post_close_delay=market_data_delay,
    )
    holdings_review_handler = HoldingsReviewHandler(
        repository=PostgresHoldingsReviewRepository(
            settings.database_url,
            pool=database_pool,
        ),
        calendar=market_calendar,
        post_close_delay=market_data_delay,
        notification_store=plan_notification_store,
        notification_publisher=plan_notification_publisher,
    )
    verified_trade_call_handler = VerifiedTradeCallHandler(
        inputs=PostgresTradeCallMarketInputs(settings.database_url, pool=database_pool),
        quotes=default_latest_quote_gateway(),
        calendar=market_calendar,
        store=PostgresTradeCallResultStore(settings.database_url, pool=database_pool),
        max_attempts=settings.worker_max_attempts,
        post_close_delay=market_data_delay,
        regimes=PostgresRegimeReader(settings.database_url, pool=database_pool),
        explanations=(
            RedisExplanationEnqueuer(
                client, stream_maxlen=settings.worker_stream_maxlen
            )
            if settings.ai.explanations_enabled
            else None
        ),
    )
    plan_outcomes_handler = PlanOutcomeHandler(
        repository=PostgresPlanOutcomeRepository(
            settings.database_url, pool=database_pool
        ),
    )
    pre_open_check_handler = PreOpenCheckHandler(
        repository=PostgresPreOpenRepository(settings.database_url, pool=database_pool),
        quotes=default_latest_quote_gateway(),
        calendar=market_calendar,
        notifications=plan_notification_store,
        publisher=plan_notification_publisher,
        max_quote_age=timedelta(minutes=settings.pre_open_max_quote_age_minutes),
    )
    ai_generation_handler = AiGenerationHandler(
        store=PostgresAiArtifactStore(settings.database_url, pool=database_pool),
        settings=settings.ai,
        provider=default_ai_provider(settings.ai),
        max_attempts=settings.worker_max_attempts,
    )
    if not settings.ai.provider_configured:
        logger.info(
            "ai explanations not configured; set STAKES_AI_EXPLANATIONS_ENABLED "
            "and OPENAI_API_KEY to enable"
        )
    handlers = default_job_handlers(
        logger,
        paper_execution_engine=paper_execution_engine,
        disabled_job_names=disabled_job_names,
        notification_delivery_handler=notification_delivery_handler,
        notification_fanout_handler=notification_fanout_handler,
        contact_import_handler=contact_import_handler,
        data_ingestion_handler=data_ingestion_handler,
        holdings_review_handler=holdings_review_handler,
        verified_trade_call_handler=verified_trade_call_handler,
        market_scan_handler=market_scan_handler,
        plan_outcomes_handler=plan_outcomes_handler,
        ai_generation_handler=ai_generation_handler,
        pre_open_check_handler=pre_open_check_handler,
    )
    queue_classes = queue_classes_for_profile(settings.execution.worker_profile)
    concurrency_by_class = {
        WorkerQueueClass.EXECUTION: settings.execution.worker_execution_concurrency,
        WorkerQueueClass.SYNCHRONIZATION: (
            settings.execution.worker_synchronization_concurrency
        ),
        WorkerQueueClass.NOTIFICATIONS: (
            settings.execution.worker_notifications_concurrency
        ),
        WorkerQueueClass.COMPUTE: settings.execution.worker_compute_concurrency,
    }
    rate_limit_by_class = {
        WorkerQueueClass.EXECUTION: settings.execution.worker_execution_rate_per_minute,
        WorkerQueueClass.SYNCHRONIZATION: (
            settings.execution.worker_synchronization_rate_per_minute
        ),
        WorkerQueueClass.NOTIFICATIONS: (
            settings.execution.worker_notifications_rate_per_minute
        ),
        WorkerQueueClass.COMPUTE: settings.execution.worker_compute_rate_per_minute,
    }
    consumers = [
        (
            queue_class,
            RedisQueueConsumer(
                client=client,
                queues=supported_queue_names(
                    profile=settings.execution.worker_profile,
                    queue_class=queue_class,
                ),
                legacy_queues=legacy_queue_names(
                    profile=settings.execution.worker_profile,
                    queue_class=queue_class,
                ),
                handlers=handlers,
                poll_timeout_seconds=settings.worker_poll_timeout_seconds,
                worker_id=f"{settings.worker_id}:{queue_class.value}",
                max_attempts=settings.worker_max_attempts,
                lock_ttl_seconds=settings.worker_lock_ttl_seconds,
                visibility_timeout_seconds=settings.worker_visibility_timeout_seconds,
                consumer_group=settings.worker_consumer_group,
                stream_maxlen=settings.worker_stream_maxlen,
                job_store=job_store,
                automation_cycle_store=automation_cycle_store,
                database_pool=database_pool,
                kill_switch_guard=kill_switch_guard,
                strategy_execution_guard=strategy_execution_guard,
                disabled_job_names=disabled_job_names,
                queue_class=queue_class.value,
                rate_limit_per_minute=rate_limit_by_class[queue_class],
                queue_backpressure_limit=(
                    settings.execution.worker_queue_backpressure_limit
                ),
                logger=logger,
            ),
        )
        for queue_class in queue_classes
    ]
    scheduler = (
        AutomationScheduler(
            repository=PostgresAutomationDeploymentRepository(
                settings.database_url, pool=database_pool
            ),
            queue_client=client,
            stream_maxlen=settings.worker_stream_maxlen,
            consumer_group=settings.worker_consumer_group,
            scheduler_lease_ttl_seconds=(
                settings.execution.worker_scheduler_lease_ttl_seconds
            ),
            queue_backpressure_limit=(
                settings.execution.worker_queue_backpressure_limit
            ),
        )
        if settings.execution.worker_profile
        in {
            WorkerProfile.ALL,
            WorkerProfile.LIGHTWEIGHT,
            WorkerProfile.EXECUTION,
        }
        else None
    )
    market_data_scheduler = (
        MarketDataIngestionScheduler(
            queue_client=client,
            calendar=market_calendar,
            repository=market_feature_repository,
            platform_account_id=settings.market_data_platform_account_id,
            universe_id=settings.market_data_universe_id,
            post_close_delay=market_data_delay,
            stream_maxlen=settings.worker_stream_maxlen,
            queue_backpressure_limit=(
                settings.execution.worker_queue_backpressure_limit
            ),
        )
        if scheduler is not None and settings.market_data_platform_account_id
        else None
    )
    if market_data_scheduler is None:
        logger.info(
            "market data ingestion scheduler disabled; "
            "set STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID to enable"
        )
    pre_open_check_scheduler = (
        PreOpenCheckScheduler(
            queue_client=client,
            calendar=market_calendar,
            platform_account_id=settings.market_data_platform_account_id,
            stream_maxlen=settings.worker_stream_maxlen,
            queue_backpressure_limit=(
                settings.execution.worker_queue_backpressure_limit
            ),
        )
        if market_data_scheduler is not None
        else None
    )
    notification_relay = NotificationOutboxRelay(
        repository=NotificationRelayRepository(
            settings.database_url,
            pool=database_pool,
        ),
        queue_client=client,
        stream_maxlen=settings.worker_stream_maxlen,
        backpressure_limit=settings.execution.worker_queue_backpressure_limit,
        email_enabled=settings.notifications.email_enabled,
        proof_retention_days=settings.notifications.consent_proof_retention_days,
    )
    stop_event = threading.Event()
    previous_handlers = _install_shutdown_handlers(stop_event)
    logger.info(
        "%s started profile=%s queues=%s",
        settings.app_name,
        settings.execution.worker_profile.value,
        ",".join(
            queue
            for _queue_class, consumer in consumers
            for queue in consumer.queues
        ),
    )
    try:
        with ThreadPoolExecutor(
            max_workers=max(1, len(consumers)),
            thread_name_prefix="stakes-worker-class",
        ) as executor:
            try:
                futures = [
                    executor.submit(
                        consumer.run_forever,
                        idle_sleep_seconds=settings.worker_idle_sleep_seconds,
                        concurrency=concurrency_by_class[queue_class],
                        stop_event=stop_event,
                    )
                    for queue_class, consumer in consumers
                ]
                last_scheduler_scan = 0.0
                last_metrics_scan = 0.0
                last_notification_relay_scan = 0.0
                while not stop_event.is_set():
                    for future in futures:
                        if future.done():
                            future.result()
                            stop_event.set()
                            break
                    if stop_event.is_set():
                        break

                    now = time.monotonic()
                    if (
                        scheduler is not None
                        and now - last_scheduler_scan
                        >= settings.worker_automation_scheduler_interval_seconds
                    ):
                        last_scheduler_scan = now
                        try:
                            enqueued = scheduler.enqueue_due_ticks()
                            if enqueued:
                                logger.info(
                                    "enqueued automation ticks count=%s",
                                    enqueued,
                                )
                        except Exception:
                            logger.exception("automation scheduler scan failed")
                        if market_data_scheduler is not None:
                            try:
                                market_data_scheduler.enqueue_due_sessions()
                            except Exception:
                                logger.exception("market data scheduler scan failed")
                        if pre_open_check_scheduler is not None:
                            try:
                                pre_open_check_scheduler.enqueue_due_session()
                            except Exception:
                                logger.exception("pre-open check scheduler failed")

                    if (
                        now - last_notification_relay_scan
                        >= settings.notifications.relay_interval_seconds
                    ):
                        last_notification_relay_scan = now
                        try:
                            published = notification_relay.republish_unpublished()
                            if published:
                                logger.info(
                                    "republished notification deliveries count=%s",
                                    published,
                                )
                            notification_relay.run_maintenance_if_due()
                        except Exception:
                            logger.exception("notification outbox relay failed")

                    if (
                        now - last_metrics_scan
                        >= settings.execution.worker_metrics_interval_seconds
                    ):
                        last_metrics_scan = now
                        observed_at = datetime.now(UTC)
                        for _queue_class, consumer in consumers:
                            consumer.log_queue_metrics(now=observed_at)

                    stop_event.wait(0.5)
            except KeyboardInterrupt:
                logger.info("worker shutdown requested")
            finally:
                stop_event.set()
    finally:
        _restore_shutdown_handlers(previous_handlers)
        close_database_pool()


def _redis_socket_timeout_seconds() -> float:
    return max(5.0, settings.worker_poll_timeout_seconds + 2.0)


def _install_shutdown_handlers(
    stop_event: threading.Event,
) -> dict[int, signal.Handlers]:
    previous_handlers: dict[int, signal.Handlers] = {}

    def request_shutdown(signum: int, _frame: object) -> None:
        logger.info("worker shutdown signal received signal=%s", signum)
        stop_event.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        previous_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, request_shutdown)
    return previous_handlers


def _restore_shutdown_handlers(previous_handlers: dict[int, signal.Handlers]) -> None:
    for signum, handler in previous_handlers.items():
        signal.signal(signum, handler)


if __name__ == "__main__":
    main()
