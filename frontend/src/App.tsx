/** 应用主布局（dsh 范式）：左侧固定窄侧栏 + 中央聊天主界面 + 管理面板模态对话框 */
import React from "react";
import {
  Activity, BarChart3, Bot, CalendarClock, Database, FileText,
  LayoutDashboard, Puzzle, ScrollText, Settings, Shield, Sparkles,
} from "lucide-react";
import { useApp, PanelKey } from "./store";
import { Dialog, ToastHost } from "./components/ui";
import { Sidebar } from "./components/Sidebar";
import { ChatPanel } from "./components/ChatPanel";
import { StatusPanel, SkillsPanel, SessionsPanel } from "./components/panels-core";
import {
  MemoryPanel, ConfigPanel, AnalyticsPanel, CronPanel, LogsPanel,
  AssetsPanel, IntentsPanel, AuditPanel,
} from "./components/panels-admin";

/** 各管理面板对话框的标题 / 副标题 / 图标 */
const DIALOG_META: Record<Exclude<PanelKey, "chat">, { title: string; sub?: string; icon: React.ReactNode }> = {
  status: {
    title: "内核状态", sub: "8 维情绪谱 · 17 维状态向量 · 生理状态",
    icon: <Activity size={17} />,
  },
  skills: { title: "技能管理", sub: "三源合并技能目录", icon: <Puzzle size={17} /> },
  sessions: { title: "会话管理", sub: "持久化会话与全文搜索", icon: <LayoutDashboard size={17} /> },
  memory: { title: "记忆皮层", sub: "图增强语义检索", icon: <Database size={17} /> },
  config: { title: "配置编辑", icon: <Settings size={17} /> },
  analytics: { title: "用量分析", sub: "Token 与会话统计", icon: <BarChart3 size={17} /> },
  cron: { title: "定时任务", sub: "周期性自主执行", icon: <CalendarClock size={17} /> },
  logs: { title: "日志查看器", sub: "运行时日志追踪", icon: <FileText size={17} /> },
  assets: { title: "资产与授权", sub: "三类资产 · L0–L3 风险分级", icon: <Shield size={17} /> },
  intents: { title: "意图提案", sub: "状态 → 提案 → 网关裁决（不执行）", icon: <Sparkles size={17} /> },
  audit: { title: "执行审计", sub: "技能执行尝试与拦截留痕", icon: <ScrollText size={17} /> },
};

const DIALOG_PANELS: Record<Exclude<PanelKey, "chat">, React.FC> = {
  status: StatusPanel,
  skills: SkillsPanel,
  sessions: SessionsPanel,
  memory: MemoryPanel,
  config: ConfigPanel,
  analytics: AnalyticsPanel,
  cron: CronPanel,
  logs: LogsPanel,
  assets: AssetsPanel,
  intents: IntentsPanel,
  audit: AuditPanel,
};

/** 模态对话框宿主：管理面板不是独立页面，而是侧栏图标触发的 Dialog */
const DialogHost: React.FC = () => {
  const activeDialog = useApp((s) => s.activeDialog);
  const closeDialog = useApp((s) => s.closeDialog);
  if (!activeDialog || activeDialog === "chat") return null;
  const meta = DIALOG_META[activeDialog];
  const Panel = DIALOG_PANELS[activeDialog];
  return (
    <Dialog title={meta.title} sub={meta.sub} icon={meta.icon} onClose={closeDialog}>
      <Panel />
    </Dialog>
  );
};

const App: React.FC = () => {
  const refreshStatus = useApp((s) => s.refreshStatus);

  React.useEffect(() => {
    refreshStatus();
    const t = setInterval(refreshStatus, 8000);
    return () => clearInterval(t);
  }, []);

  return (
    <div className="flex h-screen overflow-hidden">
      {/* 左侧固定窄侧栏（Logo / 会话列表 / 功能图标行） */}
      <Sidebar />
      {/* 中央聊天主界面 */}
      <main className="flex-1 min-w-0 flex flex-col overflow-hidden">
        <ChatPanel />
      </main>
      {/* 管理面板模态对话框 */}
      <DialogHost />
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
