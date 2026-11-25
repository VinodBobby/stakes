# Repository agent instructions

- For every code change, use the `ponytail` skill. Keep the solution simple and preserve required validation, safety, and accessibility.
- The Ponytail skill source is `packages/agent-skills/skills/ponytail/SKILL.md`; read that copy directly if it is missing from the skill catalog. `skills-npm.config.ts` already syncs the `@stakes/agent-skills` package recursively.
- Before every code push, use `code-review` to review the complete diff against its base and resolve actionable findings. For each Python change review, consult `python-library-review` to scope whether a package audit applies; use its `code-review` route for diff-specific findings and follow the Python-specific checks.
- The review skill copies are `packages/agent-skills/skills/code-review/SKILL.md` and `packages/agent-skills/skills/python-library-review/SKILL.md`; read them directly if they are missing from the skill catalog. Their sources are [code-review](https://github.com/VinodBobby/skills/blob/main/skills/code-review/SKILL.md) and [python-library-review](https://github.com/VinodBobby/skills/blob/main/skills/python-library-review/SKILL.md).
- For UI or UX work, use the `product-ui` skill. Reuse the existing components, theme tokens, and rules in `apps/web/app/style-guide.ts`.
- For the web app or shared frontend contracts, also use `stakes-web-nextjs`. For React or Next.js component work, use `vercel:react-best-practices`.
- For Figma implementation, use the applicable Figma design-to-code skill before reading design context.
