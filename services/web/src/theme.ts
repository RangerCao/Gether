/** 主色切换：钴蓝 / 珊瑚 / 薄荷 / 柠檬，选择写入 localStorage。 */

const THEMES = [
  { id: "cobalt", label: "钴蓝" },
  { id: "coral", label: "珊瑚" },
  { id: "mint", label: "薄荷" },
  { id: "lime", label: "柠檬" },
] as const;

type ThemeId = (typeof THEMES)[number]["id"];

const STORAGE_KEY = "gether_theme";
const FALLBACK: ThemeId = "cobalt";

function readStored(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function resolveInitial(): ThemeId {
  const stored = readStored();
  const match = THEMES.find((theme) => theme.id === stored);
  return match?.id ?? FALLBACK;
}

let current: ThemeId = resolveInitial();

function apply(id: ThemeId): void {
  current = id;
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

function mount(): void {
  if (document.querySelector(".theme-switcher")) return;

  const wrap = document.createElement("div");
  wrap.className = "theme-switcher";
  wrap.setAttribute("role", "group");
  wrap.setAttribute("aria-label", "配色主题");

  const label = document.createElement("span");
  label.className = "theme-switcher-label";
  label.textContent = "配色";
  wrap.append(label);

  for (const theme of THEMES) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "theme-swatch";
    button.dataset.theme = theme.id;
    button.title = theme.label;
    button.setAttribute("aria-label", `切换为${theme.label}配色`);
    button.setAttribute("aria-pressed", String(theme.id === current));
    button.addEventListener("click", () => apply(theme.id));
    wrap.append(button);
  }

  const sidebar = document.querySelector(".app-sidebar");
  const footer = sidebar?.querySelector(".sidebar-footer");
  if (sidebar && footer) {
    sidebar.insertBefore(wrap, footer);
  } else {
    wrap.classList.add("floating");
    document.body.append(wrap);
  }
}

apply(current);

let attempts = 0;
function mountWhenReady(): void {
  if (document.querySelector(".theme-switcher")) return;
  const ready = document.querySelector(".app-sidebar .sidebar-footer");
  if (ready || attempts >= 40) {
    mount();
    return;
  }
  attempts += 1;
  window.setTimeout(mountWhenReady, 50);
}

window.setTimeout(mountWhenReady, 0);
