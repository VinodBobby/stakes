# Cross-service contracts

Stakes uses `packages/contracts/src/index.ts` as the canonical wire-contract
catalog for browser-facing API data and versioned worker envelopes. It contains
the Zod schemas and the TypeScript types consumed by the web client. The API's
Pydantic models are the server-side adapters for the same snake_case wire
fields. Their strict response models reject fields that are not in the API
surface.

## API compatibility

`API_CONTRACT_VERSION` is the public contract version. `apps/web/lib/api.ts`
converts snake_case responses to camelCase and then validates high-risk
responses with the shared schemas. Conversion is not validation. A malformed
response raises `API_CONTRACT_INVALID` and is not treated as retryable.

The API response models use `extra="forbid"` for identity, account, portfolio,
deployment, job, and health boundaries. Additive changes require a matching
shared schema update and compatibility test. A breaking change requires a new
contract version and a rolling deployment plan.

The confidence-history response changed incompatibly in contract version 2.
Deploy the API and web client as one coordinated release. Do not route version 2
web requests to version 1 API instances or version 1 web requests to version 2
API instances; both combinations fail with a contract-version error. Use an
atomic cutover or a maintenance window if the deployment platform cannot keep
the paired versions together.

Requests may omit `x-stakes-contract-version` during a rolling deployment for
legacy-client compatibility. Responses always include the current version, and
the web client rejects missing or unsupported response versions. Omitting the
request header does not make a breaking response safe for an old client.

## Worker compatibility

Worker messages use `WORKER_JOB_SCHEMA_VERSION`. The worker parser validates
the exact snake_case envelope, context, and typed payload before it acquires
execution locks or invokes a handler. Unknown envelope, context, and typed
payload fields fail closed. The `type` field remains a documented legacy alias
during rolling deployment. Unsupported job names and unsupported typed payload
kinds still produce terminal, auditable failures.

Each registered handler declares the schema versions it supports. The consumer
checks that declaration immediately after parsing and before lock acquisition
or handler execution. Workers must accept the current version and may continue
reading the previous version during a rolling deployment. Producers publish
the new version only after all workers can read it. Remove the previous version
in a later release after pending messages are drained.

All job execution remains paper-only or fixture-backed in tests. Contract
validation must not call a live provider.
