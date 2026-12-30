import type { Metadata } from "next";
import "./globals.css";
import {StudioNavigation} from "../features/navigation/StudioNavigation";
import {GenerationTaskProvider} from "../features/generation-tasks/GenerationTaskProvider";
import {GenerationTaskCenter} from "../features/generation-tasks/GenerationTaskCenter";

const themeBootstrap = `(() => {
  try {
    const savedTheme = window.localStorage.getItem("game-ai-agent-theme");
    const theme = savedTheme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
  } catch {
    document.documentElement.dataset.theme = "light";
    document.documentElement.style.colorScheme = "light";
  }
})();`;

export const metadata: Metadata = {
  title: "角色设计台 | 游戏 AI 工作台",
  description: "面向角色策划的中文角色方案设计台。",
};

export default function RootLayout({children}: Readonly<{children: React.ReactNode}>) {
  return (
    <html lang="zh-CN" data-theme="light" suppressHydrationWarning>
      <head>
        <script id="theme-bootstrap" dangerouslySetInnerHTML={{__html: themeBootstrap}} />
      </head>
      <body>
        <GenerationTaskProvider>
          <a className="studio-skip-link" href="#studio-content">跳到工作区内容</a>
          <div className="app-frame">
            <aside className="app-sidebar" aria-label="主要导航">
              <GenerationTaskCenter />
              <StudioNavigation />
            </aside>
            <div id="studio-content" className="app-main" tabIndex={-1}>{children}</div>
          </div>
        </GenerationTaskProvider>
      </body>
    </html>
  );
}
