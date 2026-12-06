# PR Review and Preview Agents

The repository provides the reusable `pr-reviewer` and `preview-validator` skills under `packages/agent-skills/skills`. The Cloud Agent configuration is external to this repository; configure it to load the repository skills after checkout and map the labels below to the corresponding agent prompts.

## Agent triggers

| Agent | Trigger | Skill | Model guidance |
| --- | --- | --- | --- |
| PR reviewer | PR opened, reopened, or updated | `pr-reviewer` | Luna 6 High by default. Escalate for authentication/RBAC, credentials, execution safety, migrations, cross-service contracts, broad changes, or unresolved high-severity findings. |
| Preview validator | PR preview deployment becomes ready | `preview-validator` | Luna 6 High by default. Escalate when the change crosses multiple services or the preview behavior is ambiguous. |

Configure the reviewer to produce findings without modifying source files; choose whether the Cloud Agent reports them in its run or publishes them as a PR review. Keep preview results distinct from static review and CI status. Labels classify the PR; they do not start an agent unless the Cloud Agent configuration maps them to a trigger.

## Skill availability

`skills-npm.config.ts` recursively syncs the repository's `@stakes/agent-skills` package. Run `pnpm skills:sync` in each Cloud Agent environment before its first task so the repository skills are available there. Do not require an exact Next.js version, optional Next.js runtime feature, or framework upgrade. The web skill uses installed framework documentation and detected runtime/browser capabilities when available, with a fallback to the repository's checks and static review.

The vendored `vercel-react-best-practices` skill is available through the repository skill package. Its guidance is not an application version gate: use installed framework documentation and active configuration to decide which rules apply.
