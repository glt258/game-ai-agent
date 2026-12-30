"use client";

import {useEffect, useState} from "react";

type Theme = "light" | "dark";

const THEME_STORAGE_KEY = "game-ai-agent-theme";

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>("light");
  const [themeReady, setThemeReady] = useState(false);
  const [storageError, setStorageError] = useState(false);

  useEffect(() => {
    setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
    setThemeReady(true);
    try {
      window.localStorage.getItem(THEME_STORAGE_KEY);
    } catch {
      setStorageError(true);
    }
  }, []);

  function toggleTheme() {
    const nextTheme: Theme = theme === "light" ? "dark" : "light";
    const root = document.documentElement;
    root.dataset.theme = nextTheme;
    root.style.colorScheme = nextTheme;
    setTheme(nextTheme);

    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, nextTheme);
      setStorageError(false);
    } catch {
      setStorageError(true);
    }
  }

  const nextThemeLabel = theme === "light" ? "深色模式" : "亮色模式";
  const buttonLabel = themeReady ? nextThemeLabel : "切换主题";

  return (
    <div className="theme-control">
      <button
        className="theme-toggle"
        type="button"
        aria-label={themeReady ? `切换到${buttonLabel}` : buttonLabel}
        aria-pressed={themeReady ? theme === "dark" : undefined}
        onClick={toggleTheme}
      >
        {buttonLabel}
      </button>
      {storageError && <small role="alert">主题已切换，但浏览器无法保存主题偏好。</small>}
    </div>
  );
}
