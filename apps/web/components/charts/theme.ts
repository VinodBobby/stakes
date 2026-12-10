"use client";

export function getThemeForeground() {
  if (typeof window === "undefined") {
    return "#111111";
  }

  return (
    getComputedStyle(document.documentElement)
      .getPropertyValue("--foreground")
      .trim() || "#111111"
  );
}

export function getThemeColor(variable: string, fallback: string) {
  if (typeof window === "undefined") {
    return fallback;
  }

  const rootStyle = getComputedStyle(document.documentElement);
  let value = rootStyle.getPropertyValue(variable).trim();
  const visited = new Set<string>([variable]);

  while (value.startsWith("var(")) {
    const referencedVariable = value.match(/^var\(\s*(--[\w-]+)/)?.[1];
    if (!referencedVariable || visited.has(referencedVariable)) {
      return fallback;
    }

    visited.add(referencedVariable);
    value = rootStyle.getPropertyValue(referencedVariable).trim();
  }

  return value || fallback;
}

export function getThemeFontFamily() {
  if (typeof window === "undefined") {
    return "Instrument Sans";
  }

  return getComputedStyle(document.body).fontFamily || "Instrument Sans";
}

export function getThemeFontSize(token: "xs" | "sm" | "body") {
  if (typeof window === "undefined") {
    return 0;
  }

  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(`--theme-font-size-${token}`)
    .trim();
  const fontSize = Number.parseFloat(value);

  if (Number.isFinite(fontSize)) {
    return fontSize;
  }

  return Number.parseFloat(getComputedStyle(document.body).fontSize);
}

export function colorWithAlpha(color: string, alpha: number) {
  const hex = color.trim().replace("#", "");
  if (/^[0-9a-fA-F]{6}$/.test(hex)) {
    const red = Number.parseInt(hex.slice(0, 2), 16);
    const green = Number.parseInt(hex.slice(2, 4), 16);
    const blue = Number.parseInt(hex.slice(4, 6), 16);
    return `rgb(${red} ${green} ${blue} / ${alpha}%)`;
  }

  return color;
}
