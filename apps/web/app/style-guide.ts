export const optimusStyleGuide = {
  source: "https://v0-optimus-delta.vercel.app/",
  intent:
    "Warm monochrome operational UI with sharp borders, restrained surfaces, serif display headings, mono labels, and pill controls.",
  color: {
    background: "#fafaf9",
    foreground: "var(--foreground)",
    panel: "#ffffff",
    panelSoft: "#f3f2ee",
    muted: "#5e534a",
    border: "#dad7d0",
    accent: "#e7e4dd",
    destructive: "#e40014",
  },
  typography: {
    body: '"Instrument Sans", Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    display: '"Cormorant Garamond", Georgia, "Times New Roman", serif',
    mono: '"JetBrains Mono", "SFMono-Regular", Consolas, monospace',
    headingWeight: 400,
    labelWeight: 650,
    letterSpacing: "0",
  },
  shape: {
    surfaceRadius: "4px",
    controlRadius: "999px",
    borderWidth: "1px",
  },
  layout: {
    maxContentWidth: "1400px",
    gridLineColor: "color-mix(in srgb, var(--theme-foreground) 5%, transparent)",
    surfaceShadow: "none",
    sectionGap: "18px",
  },
  componentRules: [
    "Use bordered white or soft off-white surfaces; avoid decorative card nesting.",
    "Use serif display type for screen and surface headings.",
    "Use mono uppercase labels for contextual eyebrows and service metadata.",
    "Use rounded pill controls for segmented controls, chips, and primary actions.",
    "Keep status color sparse: green only for healthy state, amber for warnings, red for blocked states.",
    "Prefer fine divider lines and grid structure over heavy shadows.",
  ],
} as const;

export type OptimusStyleGuide = typeof optimusStyleGuide;
