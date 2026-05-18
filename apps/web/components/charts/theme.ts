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
