import json
import unittest
from datetime import UTC, datetime

from app.automation.scheduler import (
    AutomationDeploymentRecord,
    AutomationScheduler,
    MemoryAutomationDeploymentRepository,
    PostgresAutomationDeploymentRepository,
    RedisSchedulerLease,
    build_automation_tick,
)
from app.jobs import parse_worker_job
from redis.exceptions import ResponseError


class AutomationSchedulerTests(unittest.TestCase):
    now = datetime(2026, 5, 27, 14, 30, tzinfo=UTC)

    def test_scheduler_enqueues_due_paper_deployment_once_per_tick_window(self) -> None:
        deployment = _deployment(schedule="daily market open")
        repository = MemoryAutomationDeploymentRepository([deployment])
        queue = FakeRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)

        self.assertEqual(len(queue.items), 1)
        queue_name, raw_payload = queue.items[0]
        payload = json.loads(raw_payload)
        self.assertEqual(queue_name, "stakes:stream:paper_execution")
        self.assertEqual(payload["job_name"], "paper_execution")
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["platform_account_id"], "platform-account-id")
        self.assertEqual(payload["requested_by_user_id"], "usr-admin")
        self.assertEqual(payload["correlation_id"], payload["trace_id"])
        self.assertTrue(payload["payload"]["automation_cycle_id"].startswith("cycle-"))
        self.assertEqual(
            payload["request_key"],
            "platform-account-id:dep-1:daily-market-open:2026-05-27:automation_tick",
        )
        self.assertEqual(payload["payload"]["automation_deployment_id"], "dep-1")
        self.assertEqual(
            payload["payload"]["strategy_version_id"],
            "strat-aapl-cash-v1",
        )
        self.assertEqual(payload["payload"]["environment"], "paper")
        self.assertEqual(payload["payload"]["mode"], "automatic")
        self.assertEqual(payload["payload"]["schedule"], "daily market open")
        self.assertEqual(
            payload["payload"]["tick_window"],
            "daily-market-open:2026-05-27",
        )
        self.assertEqual(payload["payload"]["trigger"], "automation_scheduler")
        self.assertEqual(payload["payload"]["strategy_policy_version"], 1)
        self.assertEqual(payload["payload"]["caps"]["max_daily_orders"], 2)
        self.assertEqual(len(repository.events), 1)
        self.assertEqual(next(iter(repository.cycles.values()))["status"], "queued")
        self.assertEqual(scheduler.last_metrics.due_deployments, 1)
        self.assertEqual(scheduler.last_metrics.lease_contention, 0)

    def test_scheduler_lease_allows_only_one_replica_to_scan(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = FakeRedisPushClient()
        first_replica = RedisSchedulerLease(queue, owner_id="replica-one")
        self.assertTrue(first_replica.acquire())
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        self.assertEqual(scheduler.last_metrics.lease_contention, 1)
        self.assertEqual(repository.events, {})

        first_replica.release()
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)

    def test_scheduler_backpressure_leaves_tick_in_outbox_for_replay(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = FakeRedisPushClient()
        queue.items.append(("stakes:stream:paper_execution", "existing"))
        scheduler = AutomationScheduler(
            repository=repository,
            queue_client=queue,
            queue_backpressure_limit=1,
        )

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        self.assertEqual(scheduler.last_metrics.backpressure_rejections, 1)
        self.assertEqual(len(repository.list_unpublished_ticks()), 1)

        queue.items.clear()
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        self.assertEqual(len(repository.list_unpublished_ticks()), 0)

    def test_scheduler_skips_manual_and_live_deployments(self) -> None:
        repository = MemoryAutomationDeploymentRepository(
            [
                _deployment(deployment_id="dep-manual", schedule="manual"),
                _deployment(deployment_id="dep-live", environment="live"),
            ]
        )
        queue = FakeRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        self.assertEqual(queue.items, [])
        self.assertEqual(repository.events, {})

    def test_build_automation_tick_uses_system_actor_when_user_is_missing(self) -> None:
        deployment = _deployment(supabase_user_id=None, schedule="hourly")

        tick = build_automation_tick(deployment, self.now)

        self.assertEqual(tick.job_payload["requested_by_user_id"], "system")
        self.assertEqual(
            tick.job_payload["request_key"],
            "platform-account-id:dep-1:hourly:2026-05-27T14:automation_tick",
        )
        self.assertEqual(tick.event_payload["tick_window"], "hourly:2026-05-27T14")

    def test_scheduler_output_matches_worker_paper_execution_contract(self) -> None:
        tick = build_automation_tick(
            _deployment(
                environment="live",
                deployment_config={
                    "strategy_policy_version": 1,
                    "allocation": "$5,000",
                    "strategy_drawdown_pct": 20,
                },
            ),
            self.now,
        )

        parsed = parse_worker_job(json.dumps(tick.job_payload))

        self.assertEqual(parsed.job_name, "paper_execution")
        self.assertEqual(parsed.payload["pilot_capital_limit_usd"], 5000.0)
        self.assertEqual(parsed.payload["pilot_drawdown_pct"], 20)
        self.assertEqual(parsed.payload["strategy_policy_version"], 1)

    def test_scheduler_blocks_paused_strategy_and_records_reason(self) -> None:
        deployment = _deployment(
            deployment_config={
                "strategy_lifecycle": "paused",
                "strategy_execution_version_id": "strat-aapl-cash-v1",
                "strategy_policy_version": 1,
            }
        )
        repository = MemoryAutomationDeploymentRepository([deployment])
        queue = FakeRedisPushClient()

        self.assertEqual(
            AutomationScheduler(repository=repository, queue_client=queue)
            .enqueue_due_ticks(self.now),
            0,
        )
        self.assertEqual(queue.items, [])
        self.assertEqual(
            repository.blocked_events[0]["reason"],
            "STRATEGY_LIFECYCLE_NOT_EXECUTABLE",
        )
        self.assertEqual(next(iter(repository.cycles.values()))["status"], "skipped")

    def test_scheduler_blocks_stale_execution_version(self) -> None:
        deployment = _deployment(
            deployment_config={
                "strategy_lifecycle": "approved",
                "strategy_execution_version_id": "strat-aapl-cash-policy-v2",
                "strategy_policy_version": 2,
            }
        )
        repository = MemoryAutomationDeploymentRepository([deployment])
        queue = FakeRedisPushClient()

        self.assertEqual(
            AutomationScheduler(repository=repository, queue_client=queue)
            .enqueue_due_ticks(self.now),
            0,
        )
        self.assertEqual(
            repository.blocked_events[0]["reason"],
            "STRATEGY_EXECUTION_VERSION_STALE",
        )

    def test_supervised_schedule_records_skip_without_queueing(self) -> None:
        repository = MemoryAutomationDeploymentRepository(
            [_deployment(deployment_config={
                "strategy_lifecycle": "approved",
                "strategy_execution_version_id": "strat-aapl-cash-v1",
                "strategy_policy_version": 1,
            }, mode="supervised")]
        )
        queue = FakeRedisPushClient()

        self.assertEqual(
            AutomationScheduler(repository=repository, queue_client=queue)
            .enqueue_due_ticks(self.now),
            0,
        )
        self.assertEqual(queue.items, [])
        self.assertEqual(
            repository.skipped_events[0]["reason"],
            "SUPERVISED_APPROVAL_REQUIRED",
        )
        self.assertEqual(next(iter(repository.cycles.values()))["status"], "skipped")

    def test_weekly_schedule_uses_iso_week_window(self) -> None:
        deployment = _deployment(schedule="weekly rebalance")

        tick = build_automation_tick(deployment, self.now)

        self.assertEqual(tick.event_payload["tick_window"], "weekly-rebalance:2026-W22")

    def test_queue_failure_leaves_cycle_retryable_before_next_publish(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = FailingOnceRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        self.assertEqual(
            next(iter(repository.cycles.values()))["result"]["status"],
            "enqueue_retry_pending",
        )
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        self.assertEqual(len(queue.items), 1)
        result = next(iter(repository.cycles.values()))["result"]
        self.assertEqual(result["error"], "redis unavailable")
        self.assertNotIn("LEAKED", repr(result))

    def test_unpublished_outbox_replays_without_a_due_deployment(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = FailingOnceRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        repository.deployments.clear()

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        self.assertEqual(len(queue.items), 1)

    def test_accepted_enqueue_failure_does_not_reopen_completed_cycle(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = AcceptedThenFailRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        cycle = next(iter(repository.cycles.values()))
        cycle["status"] = "completed"
        cycle["result"] = {"status": "accepted", "simulated": True}
        tick = next(iter(repository.events.values()))

        repository.record_tick_enqueue_failed(
            tick,
            RuntimeError("late enqueue failure"),
        )

        self.assertEqual(cycle["status"], "completed")
        self.assertEqual(cycle["result"], {"status": "accepted", "simulated": True})

    def test_eligible_cycle_replaces_previous_policy_block(self) -> None:
        deployment = _deployment(
            deployment_config={
                "strategy_lifecycle": "paused",
                "strategy_execution_version_id": "strat-aapl-cash-v1",
                "strategy_policy_version": 1,
            }
        )
        repository = MemoryAutomationDeploymentRepository([deployment])
        queue = FakeRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        deployment.deployment_config["strategy_lifecycle"] = "approved"
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)

        cycle = next(iter(repository.cycles.values()))
        self.assertEqual(cycle["status"], "queued")
        self.assertEqual(cycle["decision"]["status"], "eligible")
        self.assertEqual(cycle["action"]["status"], "queued")

    def test_failed_cycle_is_not_reopened_by_publication_replay(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = FakeRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        tick = next(iter(repository.events.values()))
        repository.cycles[tick.cycle_id]["status"] = "failed"

        repository.record_tick_enqueued(tick)

        self.assertEqual(repository.cycles[tick.cycle_id]["status"], "failed")

    def test_nogroup_after_publish_does_not_duplicate_tick(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = NoGroupRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        self.assertEqual(len(queue.items), 1)

    def test_stream_trim_failure_does_not_replay_published_tick(self) -> None:
        repository = MemoryAutomationDeploymentRepository([_deployment()])
        queue = TrimFailingRedisPushClient()
        scheduler = AutomationScheduler(repository=repository, queue_client=queue)

        with self.assertLogs("app.automation.scheduler", level="ERROR") as logs:
            self.assertEqual(scheduler.enqueue_due_ticks(self.now), 1)
        self.assertEqual(scheduler.enqueue_due_ticks(self.now), 0)
        self.assertEqual(len(queue.items), 1)
        self.assertTrue(
            any(
                "worker scheduler stream trim failed" in message
                for message in logs.output
            )
        )

    def test_malformed_outbox_row_is_quarantined_without_blocking_valid_rows(
        self,
    ) -> None:
        tick = build_automation_tick(_deployment(), self.now)
        connection = FakePostgresConnection(
            [
                {
                    "id": tick.event_id,
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {**tick.event_payload, "job_payload": tick.job_payload},
                },
                {
                    "id": "bad-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {"automation_cycle_id": "cycle-bad"},
                },
                {
                    "id": "bad-cycle-type-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {**tick.event_payload, "automation_cycle_id": 7},
                },
                {
                    "id": "bad-cycle-empty-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {**tick.event_payload, "automation_cycle_id": "  "},
                },
                {
                    "id": "bad-live-environment-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {**tick.event_payload, "environment": "live"},
                },
                {
                    "id": "bad-nested-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {
                        **tick.event_payload,
                        "job_payload": {
                            "queue_name": "stakes:stream:paper_execution"
                        },
                    },
                },
                {
                    "id": "bad-list-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {**tick.event_payload, "job_payload": []},
                },
                {
                    "id": "bad-string-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {**tick.event_payload, "job_payload": "bad"},
                },
                {
                    "id": "mismatched-nested-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {
                        **tick.event_payload,
                        "job_payload": {
                            **tick.job_payload,
                            "payload": {
                                **tick.job_payload["payload"],
                                "automation_cycle_id": "cycle-other",
                            },
                        },
                    },
                },
                {
                    "id": "unsupported-queue-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {
                        key: value
                        for key, value in tick.event_payload.items()
                        if key != "job_payload"
                    }
                    | {"queue_name": "stakes:unknown"},
                },
                {
                    "id": "top-level-pairs-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": list(tick.event_payload.items()),
                },
                {
                    "id": "top-level-string-event",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": "not-an-object",
                },
                {
                    "id": "legacy-invalid-request-key",
                    "platform_account_id": tick.platform_account_id,
                    "supabase_user_id": tick.supabase_user_id,
                    "supabase_profile_id": tick.supabase_profile_id,
                    "automation_deployment_id": tick.automation_deployment_id,
                    "payload": {
                        key: value
                        for key, value in tick.event_payload.items()
                        if key != "job_payload"
                    }
                    | {"request_key": 42},
                },
            ]
        )
        repository = FakePostgresRepository(connection)

        ticks = repository.list_unpublished_ticks()

        self.assertEqual([item.event_id for item in ticks], [tick.event_id])
        self.assertEqual(len(connection.cursor_instance.executed), 13)
        for query, _params in connection.cursor_instance.executed[1:]:
            self.assertIn("quarantined", query)

    def test_postgres_enqueue_failure_is_account_fenced(self) -> None:
        tick = build_automation_tick(_deployment(), self.now)
        connection = FakePostgresConnection([])
        repository = FakePostgresRepository(connection)

        repository.record_tick_enqueue_failed(tick, RuntimeError("redis down"))

        query, params = connection.cursor_instance.executed[0]
        self.assertIn("platform_account_id = %s", query)
        self.assertEqual(params[-1], tick.platform_account_id)

    def test_postgres_cycle_upsert_is_account_fenced(self) -> None:
        tick = build_automation_tick(_deployment(), self.now)
        connection = FakePostgresConnection([])
        repository = FakePostgresRepository(connection)

        repository.record_tick_enqueued(tick)

        query, _params = connection.cursor_instance.executed[0]
        self.assertIn(
            "automation_cycles.platform_account_id = excluded.platform_account_id",
            query,
        )

    def test_postgres_due_query_computes_window_and_uses_cycle_key(self) -> None:
        connection = FakePostgresConnection(
            [
                {
                    "id": "dep-1",
                    "platform_account_id": "platform-account-id",
                    "supabase_user_id": "usr-admin",
                    "supabase_profile_id": "profile-id",
                    "strategy_version_id": "strat-aapl-cash-v1",
                    "environment": "paper",
                    "mode": "automatic",
                    "schedule": "daily market open",
                    "caps": {},
                    "deployment_config": {},
                }
            ]
        )
        repository = FakePostgresRepository(connection)

        deployments = repository.list_due_deployments(self.now)

        self.assertEqual([deployment.id for deployment in deployments], ["dep-1"])
        query, params = connection.cursor_instance.executed[0]
        self.assertEqual(params, (self.now,))
        self.assertIn("not exists", query.lower())
        self.assertIn("automation_cycles", query)
        self.assertIn("regexp_replace", query)
        self.assertIn("tick_window", query)


class FakeRedisPushClient:
    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []
        self.locks: dict[str, str] = {}

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        self.items.append((name, fields["payload"]))
        return len(self.items)

    def xlen(self, name: str) -> int:
        return sum(item_name == name for item_name, _payload in self.items)

    def set(
        self,
        name: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool | None:
        if nx and name in self.locks:
            return None
        self.locks[name] = value
        return True

    def eval(self, script: str, _numkeys: int, *keys_and_args: str) -> int:
        key, token = keys_and_args[:2]
        if "pexpire" in script:
            return int(self.locks.get(key) == token)
        if "redis.call('del'" in script:
            if self.locks.get(key) != token:
                return 0
            del self.locks[key]
            return 1
        return 0


class FailingOnceRedisPushClient(FakeRedisPushClient):
    def __init__(self) -> None:
        super().__init__()
        self.failed = False

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        if not self.failed:
            self.failed = True
            raise RuntimeError("redis unavailable")
        return super().xadd(name, fields, id, maxlen, approximate)


class NoGroupRedisPushClient(FakeRedisPushClient):
    def xinfo_groups(self, _name: str) -> list[dict[str, object]]:
        raise ResponseError("NOGROUP No such key 'stakes:stream:paper_execution'")


class TrimFailingRedisPushClient(FakeRedisPushClient):
    def xinfo_groups(self, _name: str) -> list[dict[str, object]]:
        return [{"name": "stakes-workers", "last-delivered-id": "1-0"}]

    def xpending(self, _name: str, _groupname: str) -> dict[str, str]:
        return {"min": "1-0"}

    def xtrim(
        self,
        _name: str,
        maxlen: int | None = None,
        approximate: bool = True,
        minid: str | None = None,
    ) -> int:
        raise RuntimeError("trim unavailable")


class FakePostgresCursor:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, object | None]] = []

    def __enter__(self) -> "FakePostgresCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object | None = None) -> None:
        self.executed.append((query, params))

    def fetchall(self) -> list[dict[str, object]]:
        return self.rows


class FakePostgresConnection:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.cursor_instance = FakePostgresCursor(rows)

    def __enter__(self) -> "FakePostgresConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self, **_kwargs: object) -> FakePostgresCursor:
        return self.cursor_instance


class FakePostgresRepository(PostgresAutomationDeploymentRepository):
    def __init__(self, connection: FakePostgresConnection) -> None:
        super().__init__("postgres://unused")
        self.connection = connection

    def _connect(self) -> FakePostgresConnection:
        return self.connection


class AcceptedThenFailRedisPushClient(FakeRedisPushClient):
    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        super().xadd(name, fields, id, maxlen, approximate)
        raise RuntimeError("redis acknowledgement unavailable")


def _deployment(
    *,
    deployment_id: str = "dep-1",
    environment: str = "paper",
    mode: str = "automatic",
    schedule: str = "daily market open",
    supabase_user_id: str | None = "usr-admin",
    deployment_config: dict[str, object] | None = None,
) -> AutomationDeploymentRecord:
    return AutomationDeploymentRecord(
        id=deployment_id,
        platform_account_id="platform-account-id",
        supabase_user_id=supabase_user_id,
        supabase_profile_id="profile-id" if supabase_user_id else None,
        strategy_version_id="strat-aapl-cash-v1",
        environment=environment,
        mode=mode,
        schedule=schedule,
        caps={
            "max_notional_per_order": 25_000,
            "max_daily_notional": 50_000,
            "max_daily_orders": 2,
        },
        deployment_config=deployment_config
        if deployment_config is not None
        else {
            "strategy_lifecycle": "approved",
            "strategy_execution_version_id": "strat-aapl-cash-v1",
            "strategy_policy_version": 1,
        },
    )
