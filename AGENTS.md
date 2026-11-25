# Repository agent instructions

- For every code change, use the `ponytail` skill. Keep the solution simple and preserve required validation, safety, and accessibility.
- The Ponytail skill source is `packages/agent-skills/skills/ponytail/SKILL.md`; read that copy directly if it is missing from the skill catalog. `skills-npm.config.ts` already syncs the `@stakes/agent-skills` package recursively.
- For UI or UX work, use the `product-ui` skill. Reuse the existing components, theme tokens, and rules in `apps/web/app/style-guide.ts`.
- For the web app or shared frontend contracts, also use `stakes-web-nextjs`. For React or Next.js component work, use `vercel:react-best-practices`.
- For Figma implementation, use the applicable Figma design-to-code skill before reading design context.
