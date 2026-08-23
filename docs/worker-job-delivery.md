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
claim it with `XAUTOCLAIM` and run the idempotent job again. Redis lock leases
are renewed and fenced with a per-delivery token; `WORKER_LOCK_TTL_SECONDS`
must exceed the visibility timeout. Redis locks and the account-scoped request
key reduce concurrent duplicate execution. Handlers must remain idempotent.
The envelope includes a supported schema version, account context,
idempotency key, explicit attempt count, and correlation ID. Unsupported schema
versions fail closed.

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

Worker-only releases publish and pull the API image as a migration image because
the worker and API share the application schema. Deployment stops the worker
before running Alembic, then starts it again after the migration. This prevents
old workers from using the pre-migration request-key conflict contract.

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
