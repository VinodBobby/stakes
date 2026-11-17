# STAKES-71: research workspace actions

[Story](https://app.plane.so/one-stakes/projects/0e9a128c-2587-4f7b-a63d-476557fa4fbf/issues/?workItem=STAKES-71): save and edit strategy drafts, clearly block unavailable generation, and run supported backtests from the workspace.

On 2026-11-17 the implementation was prepared on `vinod/STAKES-71-research-workspace-k7p2`. Drafts store the original manual intake in the existing policy JSON; draft revisions preserve the author, validate the strategy, use an optimistic version check, and record an audit event. Older drafts reconstruct their effective settings and identify this in the editor. Manual requests cannot claim AI generation. Proposal generation is not configured and is visibly blocked.

The Backtest Lab submits the existing synchronous API route. It permits daily, current single-stock policies, exposes costs and data settings, and links to saved results. The engine models one entry and one exit. Hourly and two-stock configurations remain disabled; broader simulation is tracked in [STAKES-73](https://app.plane.so/one-stakes/projects/0e9a128c-2587-4f7b-a63d-476557fa4fbf/issues/?workItem=STAKES-73).

A local demo browser run created and edited a draft, ran a backtest, and opened the trades and charts. The disposable integration suite covers Postgres draft persistence and the stale-write guard. Real provider credentials and production identity were not exercised. The demo store is in memory; persistent deployments require the existing Postgres-backed stores.
