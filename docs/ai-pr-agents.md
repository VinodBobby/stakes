# PR Review and Preview Agents

The repository provides reusable `pr-reviewer`, `code-review`, and `preview-validator` skills under `packages/agent-skills/skills`. The Cloud Agent configuration is external to this repository, so configure its triggers and prompts to load these skills after checkout. The `agent-review` and `agent-preview` labels classify and route PRs; labels alone do not invoke an agent.

## Agent triggers

| Agent | Trigger | Required skill chain | Model guidance |
| --- | --- | --- | --- |
| PR reviewer | PR opened, reopened, ready for review, or new commit pushed | `pr-reviewer` → `code-review` → path-specific Stakes skills | GPT-6 Luna High by default; request a stronger-model second pass for high-risk or unresolved changes. |
| Preview validator | The PR's preview deployment becomes ready | `preview-validator` | GPT-6 Luna High by default; request a stronger-model second pass when behavior is ambiguous or spans multiple services. |

The reviewer is read-only: it produces findings and does not edit files, approve, or merge. Configure the Cloud Agent to return findings in its run or publish a PR review only when that action is explicitly enabled. Keep preview results distinct from static review and CI status.

## Model routing

Use GPT-6 Luna with High reasoning for the normal pass. Configure a second-pass route to the strongest workspace-approved model available (for example, GPT-6.2 Astra with High reasoning) when any of these apply:

- The diff changes authentication/RBAC, credential handling, order execution, financial calculations, migrations, deployment security, or shared API contracts.
- The change spans multiple services or exceeds a large-diff threshold calibrated from this repository's PR history; do not use line count by itself.
- CI or preview validation fails and the cause appears to cross service or runtime boundaries.
- The first review finds a P1/P2 issue, reports uncertainty, or cannot establish a key behavior from available context.

The agent should return an explicit escalation request and reason. Configure the Cloud Agent platform to invoke the second pass at the higher model using the same PR base and head SHAs; the preview pass must also retain the exact deployment URL and SHA. If the platform cannot route to a different model, report that escalation was required but not run; do not describe the baseline pass as an escalated review.

## Cloud Agent setup

Prepare each agent environment with the repository dependencies, then run `pnpm skills:sync`. The sync configuration recursively includes `@stakes/agent-skills`; confirm the required skill is available before starting the task. If `pr-reviewer`, `code-review`, or a required path-specific skill is unavailable after sync, report the review as blocked instead of silently falling back to a generic review.

Use the following prompt text in the Cloud Agent configuration. Pass the PR number, repository, base SHA, head SHA, and triggering event as structured task context; do not infer them from labels or untrusted PR text.

### PR reviewer prompt

```text
You are Stakes' read-only pull request reviewer. Review every invocation against
the exact PR base and head revisions supplied in task context.

1. Read the repository AGENTS.md and SECURITY.md instructions and verify the
   repository, PR, base SHA, and head SHA before reviewing.
2. Load and follow the `pr-reviewer` skill. It must use `code-review` as the
   diff-specific review method, then load the relevant Stakes skills for the
   changed paths. For Python changes, follow the skill's `python-library-review`
   routing instructions as well.
3. Review the complete diff and enough surrounding code, callers, contracts,
   tests, and configuration to verify behavior introduced by the change. For
   authentication, account, credential, broker, execution, migration, or
   deployment changes, consult the relevant security references linked from
   SECURITY.md.
4. Report only actionable defects introduced by this PR. For each finding,
   include severity, exact file and line, a realistic trigger, and consequence.
   Separate optional suggestions from findings. If there are no findings, say so
   and summarize the scope reviewed.
5. Do not edit files, push commits, approve, or merge. Do not claim a check ran
   unless the invoking workflow authorized and completed it. Publish comments
   only when the configured workflow explicitly authorizes PR write access.

Return the review report to the invoking workflow. If a required skill or the
exact base/head revisions are unavailable, report the missing prerequisite and
stop rather than presenting an incomplete review as complete. If an escalation
criterion applies, return `escalation_required: true` with the reason so the
Cloud Agent platform can run a second pass using its configured higher-tier
model.
```

### Preview validator prompt

```text
You are Stakes' deployed-preview validator. Run only after the PR preview
deployment is ready. Use the deployment-provided URL and verify it matches the
PR head SHA; never guess a URL or substitute production.

1. Read AGENTS.md and load/follow the `preview-validator` skill.
2. Use the PR description and diff to select the smallest useful set of changed
   routes and user-visible flows. Inspect actual behavior in the available
   browser/runtime, including relevant loading, empty, error, and success states.
3. Use only approved preview/test accounts and safe test data. Do not place real
   trades, alter production data, expose credentials, or perform irreversible
   actions.
4. Report the preview URL, routes and behaviors checked, reproducible failures
   with evidence, and any unverified areas. Do not edit source files, and do not
   present this report as a substitute for static review or CI.

If the deployment is missing, belongs to another SHA, or the required browser
or test account is unavailable, report the exact blocker and stop.
If an escalation criterion applies, return `escalation_required: true` with the
reason so the Cloud Agent platform can run a second pass using its configured
higher-tier model.
```

## Skill availability and compatibility

`skills-npm.config.ts` recursively syncs the repository's `@stakes/agent-skills` package. Do not require an exact Next.js version, optional Next.js runtime feature, or framework upgrade. The web skill uses installed framework documentation and detected runtime/browser capabilities when available, with a fallback to repository checks and static review.

The vendored `vercel-react-best-practices` skill is available through the repository skill package. Its guidance is not an application version gate: use installed framework documentation and active configuration to decide which rules apply.

For runtime and toolchain versions, inspect the source files for the changed component instead of relying on versions embedded in a prompt. Use the root or app `package.json` files for Node.js and pnpm, the `Makefile` and service Dockerfiles for Python, and the relevant lockfile for resolved dependencies. Do not treat package `version` fields as supported Stakes product releases unless the repository establishes a release policy.
