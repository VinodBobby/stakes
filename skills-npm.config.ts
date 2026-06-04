import { defineConfig } from 'skills-npm'

export default defineConfig({
  source: 'package.json',
  agents: ['codex'],
  recursive: true,
  gitignore: true,
  yes: true,
  include: ['@stakes/agent-skills'],
})
