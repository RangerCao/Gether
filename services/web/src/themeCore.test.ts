import { beforeEach, describe, expect, it } from "vitest";
import {
  applyTheme,
  currentTheme,
  FALLBACK_THEME,
  resolveTheme,
  STORAGE_KEY,
  THEMES,
} from "./themeCore";

describe("theme core", () => {
  beforeEach(() => {
    document.documentElement.removeAttribute("data-theme");
    window.localStorage.clear();
  });

  it("resolves known themes and falls back to cobalt", () => {
    expect(resolveTheme("lime")).toBe("lime");
    expect(resolveTheme("coral")).toBe("coral");
    expect(resolveTheme("unknown")).toBe(FALLBACK_THEME);
    expect(resolveTheme(null)).toBe(FALLBACK_THEME);
    expect(THEMES).toHaveLength(4);
  });

  it("applies theme to html and persists it", () => {
    applyTheme("mint");
    expect(document.documentElement.dataset.theme).toBe("mint");
    expect(window.localStorage.getItem(STORAGE_KEY)).toBe("mint");
    expect(currentTheme()).toBe("mint");
  });

  it("updates aria-pressed on swatches", () => {
    const button = document.createElement("button");
    button.className = "theme-swatch";
    button.dataset.theme = "coral";
    document.body.append(button);

    applyTheme("coral");
    expect(button.getAttribute("aria-pressed")).toBe("true");

    applyTheme("lime");
    expect(button.getAttribute("aria-pressed")).toBe("false");
    button.remove();
  });
});
