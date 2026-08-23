# Worker job delivery

Stakes uses Redis Streams consumer groups for worker jobs. The API and the
automation scheduler append an envelope to the stream. A worker reads the
message into its consumer-group pending list, processes it, and acknowledges
the message only after success, terminal failure, retry publication, or dead
letter publication has been accepted.

Delivery is at least once. A worker crash before acknowledgement leaves the
message pending. After `WORKER_VISIBILITY_TIMEOUT_SECONDS`, another worker can
claim it with `XAUTOCLAIM` and run the idempotent job again. Redis locks and the
account-scoped request key reduce concurrent duplicate execution. Handlers must
remain idempotent. The envelope includes a schema version, account context,
idempotency key, attempt count, and correlation ID.

The scheduler records an `automation_tick_enqueued` event with
`published=false` before appending the stream message. It marks the event
published only after Redis accepts the append. A later scheduler scan retries
unpublished events. If Redis accepts a message but the database update fails,
the retry may publish a duplicate; the request key and worker idempotency
fences make that safe.

## Recovery

1. Check Redis stream pending entries for the affected queue and consumer group.
2. Confirm the worker is healthy and the visibility timeout is appropriate for
   the handler duration.
3. Let a healthy worker reclaim expired messages, or restart the worker fleet
   if the consumer group has no active consumers.
4. Inspect `worker_jobs` and the dead-letter stream for terminal failures.
5. Investigate `automation_tick_enqueued` events with `published=false`; the
   scheduler will republish them on its next scan.

No worker path performs live trades. Paper execution remains behind the
existing strategy policy and kill-switch guards.
