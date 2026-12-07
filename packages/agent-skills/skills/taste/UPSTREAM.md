# Taste skill source

This repository vendors the upstream `SKILL.md`, its reference documents, and the MIT license from [Leonxlnx/taste-skill](https://github.com/Leonxlnx/taste-skill) at commit `952435f63acece7d2fcb4b4d3c1786c1c43603e0` (taste skill 2.5.1).

The upstream repository also includes a large standalone starter kit, assets, and browser-check scripts. Those are not copied here; use the skill's design guidance with this app's existing React/Next.js components, theme tokens, and `apps/web/app/style-guide.ts`. Do not assume the upstream scripts or assets are present.

## Theme-first implementation

Use Taste for the visual review and direction; use `apps/web/app/style-guide.ts` as the implementation source of truth. Before adding or changing styles, check `optimusStyleGuide`, `optimusThemeCssVariables`, existing CSS custom properties, and shared components. Reuse those tokens for color, typography, spacing, sizing, shape, and surfaces whenever a matching role exists.

When a reusable value or component role is missing, add it to `optimusStyleGuide`, expose it through `optimusThemeCssVariables`, and consume the resulting CSS variable. Do not duplicate a theme value as a local literal. A truly one-off value may stay local when it has no reusable semantic role; keep that exception narrow and explain why it does not belong in the shared theme. Do not add tokens solely to hide an isolated literal.
