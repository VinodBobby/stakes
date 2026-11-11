# Worker job delivery

Stakes uses versioned Redis Streams consumer groups for worker jobs. New API
and scheduler messages use `stakes:stream:<job-name>` keys. During the cutover,
the worker atomically stages legacy `stakes:<job-name>` list entries and moves
them into the versioned stream. New retries always go to the versioned stream.
The API and the automation scheduler append an envelope to the stream.
A worker reads the
message into its consumer-group pending list, processes it, and acknowledges
the message only after success, terminal failure, retry publication, or dead
letter publication has been accepted.

Delivery is at least once. A worker crash before acknowledgement leaves the
message pending. After `WORKER_VISIBILITY_TIMEOUT_SECONDS`, another worker can
claim it with `XAUTOCLAIM` and run the idempotent job again. A reclaimed message
may atomically take over its stale Redis lock. Redis lock leases are renewed
and fenced with a per-delivery token, and `WORKER_LOCK_TTL_SECONDS` must not
exceed the visibility timeout so a crashed worker cannot hold the lock past
the recovery window. Redis locks and the account-scoped request key reduce
concurrent duplicate execution. Handlers must remain idempotent.
The envelope includes a supported schema version, account context,
idempotency key, explicit attempt count, and correlation ID. Unsupported schema
versions fail closed.

## Worker capacity

The worker keeps the existing per-job streams and assigns them to four queue
classes. The `compute` class has two deployment profiles:

- execution: `paper_execution`, `reconciliation`
- synchronization: `account_sync`, `data_ingestion`
- notifications: `notification`
- compute: `ai_generation`, `connector_sandbox`, `market_scan`,
  `strategy_validation`
- LEAN compute profile: `backtest`, `optimization`

`WORKER_PROFILE=all` starts one polling pool per class. A deployment can run
the lightweight `execution`, `synchronization`, `notifications`, and generic
`compute` pools, or only the LEAN compute profile, by setting that profile on a
worker process. The production worker defaults to `lightweight`, which keeps
queue handling, synchronization, notifications, paper execution, and the
implemented strategy validation handler on the small Python image. The
reserved LEAN compute image uses `WORKER_PROFILE=lean_compute` for future
backtest and optimization execution only. The default slots are 2, 2, 1, and
1, and the default per-process rates are 120, 120, 60, and 30 jobs per minute.
Execution capacity stays separate from compute capacity, so long-running
analysis jobs do not prevent paper execution or reconciliation from draining.
The `all` profile keeps those pools in one process for simple deployments. It
does not provide OS-level CPU or memory isolation. Run an `execution` process
and a separate `lean_compute` process when LEAN jobs need hard resource
isolation. Each pool uses bounded Redis polling and stops accepting work on
`SIGTERM` or `SIGINT`, then waits for its active polling calls to finish.

The scheduler uses a Redis `SET NX EX` lease at
`stakes:automation:scheduler:lease`. Only the lease holder scans and publishes
ticks. The lease renews during a scan and is released when the scan finishes.
Due deployment selection computes the current hourly, daily, or weekly window
in SQL and excludes existing non-skipped cycles. The deployment schedule
expression and the `(automation_deployment_id, tick_window)` cycle key are
indexed for this lookup.

The scheduler and worker retry path check `WORKER_QUEUE_BACKPRESSURE_LIMIT`
before publishing. When the stream reaches the limit, the scheduler leaves the
outbox event unpublished and a failed worker message remains pending until a
later delivery has capacity. Retry writes also use the configured stream
maximum. This provides backpressure without dropping a tick or growing retry
streams without bound. Queue depth, pending count, oldest job age, scheduler
lag, lease contention, and backpressure rejections are emitted as structured
`worker_queue_metrics` and `worker_scheduler_metrics` log records.

The scheduler records an `automation_tick_enqueued` event with
`published=false` before appending the stream message. It stores the complete
job envelope in that event and marks it published only after Redis accepts the
append. Every scheduler scan replays all unpublished events, even when their
deployment is no longer due. If Redis accepts a message but the database
update fails, the retry may publish a duplicate; the request key and worker
idempotency fences make that safe.

Stream retention uses the consumer group's last-delivered ID and oldest
pending ID. It trims only with a safe `MINID`, so pending and undispatched
messages are not trimmed. A stream with a stuck pending entry or a lagging
consumer group can remain above the configured length target until delivery
catches up. If the group does not exist yet, publication succeeds and trimming
waits for a later worker acknowledgement.

Every server release publishes and pulls both the API and worker images before
either service stops. The worker and API share the application schema.
Deployment waits for Postgres and Redis health, stops both application
services, and takes paired Postgres and Redis backups before running Alembic.
It starts both services only after the migration and waits for their health.
This prevents an API-only or worker-only cutover from starting a service from
an unpublished image or changing queue state during the backup.

The `202608230001` request-key migration is not rolled back with `alembic
downgrade` in production. A downgrade can only rebuild the global request-key
constraint when no cross-account duplicate keys exist. The deployment keeps a
backup immediately before every migration. To roll back to an older image:

1. Identify the backup created immediately before the failed migration.
2. Pull the known-good API and worker image pair before stopping services.
3. Run `ROLLBACK_CONFIRM=ROLLBACK IMAGE_TAG=<old-sha>
   IMAGE_PREFIX=<registry> infra/scripts/rollback.sh <backup.dump>
   <redis-backup.rdb>`.
4. The script stops API, worker, and Redis, waits for Postgres health, restores
   the paired Redis RDB and Postgres backup, and starts the old pair only after
   both data stores are ready. Redis restoration preserves queued Streams,
   pending deliveries, legacy lists, and processing lists for the old worker.

If the pre-migration backup is missing, do not start an older image against the
account-scoped schema. Keep the current release running and resolve the
backup or migration state first.

## Recovery

1. Check Redis stream pending entries for the affected queue and consumer group.
2. Confirm the worker is healthy and the visibility timeout is appropriate for
   the handler duration.
3. Let a healthy worker reclaim expired messages, or restart the worker fleet
   if the consumer group has no active consumers.
4. Inspect `worker_jobs` and the dead-letter stream for terminal failures.
5. Investigate `automation_tick_enqueued` events with `published=false`; the
   scheduler will republish them on its next scan. Malformed events are marked
   `quarantined=true` with a reason so they do not block valid outbox replay.

No worker path performs live trades. Paper execution remains behind the
existing strategy policy and kill-switch guards.
