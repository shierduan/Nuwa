/** 应用主布局（dsh 范式）：左侧固定窄侧栏 + 中央聊天主界面 + 控制台设置面板 */
import React from "react";
import { Bot } from "lucide-react";
import { useApp } from "./store";
import { ToastHost } from "./components/ui";
import { Sidebar } from "./components/Sidebar";
import { ChatPanel } from "./components/ChatPanel";
import { SettingsCenter } from "./components/SettingsCenter";

const App: React.FC = () => {
  const refreshStatus = useApp((s) => s.refreshStatus);

  React.useEffect(() => {
    refreshStatus();
    const t = setInterval(refreshStatus, 8000);
    return () => clearInterval(t);
  }, []);

  return (
    <div className="flex h-screen overflow-hidden">
      {/* 左侧固定窄侧栏（Logo / 会话列表 / 控制台入口） */}
      <Sidebar />
      {/* 中央聊天主界面 */}
      <main className="flex-1 min-w-0 flex flex-col overflow-hidden">
        <ChatPanel />
      </main>
      {/* 控制台：分组设置面板 */}
      <SettingsCenter />
      <ToastHost />
    </div>
  );
};

/** Logo 标识导出（空会话状态与侧栏共用） */
export const AppLogo: React.FC<{ size?: number }> = ({ size = 14 }) => (
  <div className="flex items-center justify-center rounded-xl"
    style={{ width: size * 2, height: size * 2, background: "var(--nwa-accent)" }}>
    <Bot size={size} style={{ color: "var(--nwa-bluish-00)" }} />
  </div>
);

export default App;
