export const THEMES = [
  { id: "cobalt", label: "钴蓝" },
  { id: "coral", label: "珊瑚" },
  { id: "mint", label: "薄荷" },
  { id: "lime", label: "柠檬" },
] as const;

export type ThemeId = (typeof THEMES)[number]["id"];

export const STORAGE_KEY = "gether_theme";
export const FALLBACK_THEME: ThemeId = "cobalt";

export function resolveTheme(stored: string | null): ThemeId {
  return THEMES.find((theme) => theme.id === stored)?.id ?? FALLBACK_THEME;
}

export function applyTheme(id: ThemeId): void {
  document.documentElement.dataset.theme = id;
  try {
    window.localStorage.setItem(STORAGE_KEY, id);
  } catch {
    // 隐私模式下写不进去也不影响本次切换
  }
  document.querySelectorAll<HTMLButtonElement>(".theme-swatch").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.theme === id));
  });
}

export function currentTheme(): ThemeId {
  const stored = document.documentElement.dataset.theme;
  return resolveTheme(stored ?? null);
}
