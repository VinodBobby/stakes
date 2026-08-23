# Tenant Context Invariant

Every account-scoped request and worker job must carry one authorized account
context. The context is the only approved source for tenant identity after the
API authentication and RBAC seam.

## Invariant

`platform_account_id` identifies the internal platform account. A connected
financial account is a second scope and must belong to that platform account.
The API must validate both scopes before calling an account-scoped service.

Never trust an account ID from a request body, query string, or job payload by
itself. Route account IDs are authoritative for writes. Query and path
connected-account IDs are checked against the resolved platform account.

## API pattern

Account routes use `require_account_context` as a FastAPI dependency. It:

1. Runs after bearer-token authentication.
2. Resolves the user profile and accessible platform account.
3. Validates a connected financial account when the route supplies one.
4. Captures environment, request ID, correlation ID, actor, and roles.
5. Binds the immutable `AccountContext` to the request context.

Application services should accept the resolved context or call
`require_current_account_context()`. They must compare any legacy identifier
at the boundary and use the context's IDs for reads, writes, audit records, and
provider operations.

## Worker pattern

Worker envelopes keep the platform account, actor, environment, and correlation
fields in the envelope context. The worker parser rejects conflicting values
between top-level and nested identity fields. Handlers should use
`envelope.account_context` and validate connected-account identity before
touching account-scoped state.

## Safety requirements

- A denied platform-account membership fails closed with
  `PLATFORM_ACCOUNT_NOT_ALLOWED`.
- A connected account from another platform account fails closed with
  `CONNECTED_ACCOUNT_NOT_ALLOWED`.
- Missing request context is an internal error, not an implicit admin scope.
- Account context is cleared when authentication teardown completes.
- All execution paths remain paper-only in tests and local fixtures. This
  context does not authorize live trades or provider mutations.
