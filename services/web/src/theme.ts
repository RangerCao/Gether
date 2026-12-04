/** 主色切换：钴蓝 / 珊瑚 / 薄荷 / 柠檬，选择写入 localStorage。 */
import { applyTheme, currentTheme, resolveTheme, STORAGE_KEY, THEMES, type ThemeId } from "./themeCore";

function readStored(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

let current: ThemeId = resolveTheme(readStored());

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
    button.addEventListener("click", () => {
      current = theme.id;
      applyTheme(theme.id);
    });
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

applyTheme(current);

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

export { currentTheme };
