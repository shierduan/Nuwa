/** 现代化控制台：左侧分组导航 + 右侧面板内容（替代侧栏底部的图标网格） */
import React from "react";
import { createPortal } from "react-dom";
import {
  Activity, BarChart3, Bot, CalendarClock, ChevronRight, Cpu, Database,
  FileText, LayoutDashboard, Puzzle, ScrollText, Search, Settings,
  Shield, Sparkles, X,
} from "lucide-react";
import { useApp, PanelKey } from "../store";
import { StatusPanel, SkillsPanel, SessionsPanel } from "./panels-core";
import {
  MemoryPanel, AnalyticsPanel, CronPanel, LogsPanel,
  AssetsPanel, IntentsPanel, AuditPanel,
} from "./panels-admin";
import { ConfigEditor } from "./ConfigEditor";
import { ModelsPanel } from "./ModelsPanel";

// 控制台内的分区：models 是新增的模型面板，不占 PanelKey（避免影响其他调用点）
type SectionKey = Exclude<PanelKey, "chat" | "center"> | "models";

const SECTIONS: { group: string; items: { key: SectionKey; label: string; desc: string; icon: React.ReactNode }[] }[] = [
  {
    group: "总览",
    items: [
      { key: "status", label: "内核状态", desc: "情绪谱 · 状态向量 · 心跳", icon: <Activity size={16} /> },
      { key: "analytics", label: "用量分析", desc: "Token 与会话统计", icon: <BarChart3 size={16} /> },
    ],
  },
  {
    group: "智能",
    items: [
      { key: "skills", label: "技能管理", desc: "三源合并技能目录", icon: <Puzzle size={16} /> },
      { key: "models", label: "模型路由", desc: "多 API 聚合 · auto 自主选择", icon: <Cpu size={16} /> },
      { key: "memory", label: "记忆皮层", desc: "图增强语义检索", icon: <Database size={16} /> },
      { key: "sessions", label: "会话管理", desc: "持久化会话与搜索", icon: <LayoutDashboard size={16} /> },
    ],
  },
  {
    group: "安全与治理",
    items: [
      { key: "assets", label: "资产与授权", desc: "三类资产 · L0–L3 分级", icon: <Shield size={16} /> },
      { key: "intents", label: "意图提案", desc: "状态 → 提案 → 网关裁决", icon: <Sparkles size={16} /> },
      { key: "audit", label: "执行审计", desc: "技能执行与拦截留痕", icon: <ScrollText size={16} /> },
    ],
  },
  {
    group: "系统",
    items: [
      { key: "cron", label: "定时任务", desc: "周期性自主执行", icon: <CalendarClock size={16} /> },
      { key: "logs", label: "日志查看器", desc: "运行时日志追踪", icon: <FileText size={16} /> },
      { key: "config", label: "配置编辑", desc: "config.yaml 在线编辑", icon: <Settings size={16} /> },
    ],
  },
];

const PANELS: Record<SectionKey, React.FC> = {
  status: StatusPanel,
  skills: SkillsPanel,
  models: ModelsPanel,
  sessions: SessionsPanel,
  memory: MemoryPanel,
  config: ConfigEditor,
  analytics: AnalyticsPanel,
  cron: CronPanel,
  logs: LogsPanel,
  assets: AssetsPanel,
  intents: IntentsPanel,
  audit: AuditPanel,
};

export const SettingsCenter: React.FC = () => {
  const activeDialog = useApp((s) => s.activeDialog);
  const closeDialog = useApp((s) => s.closeDialog);
  const [section, setSection] = React.useState<SectionKey>("status");
  const [query, setQuery] = React.useState("");

  React.useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") closeDialog(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [closeDialog]);

  if (activeDialog !== "center") return null;

  const q = query.trim().toLowerCase();
  const groups = SECTIONS.map((g) => ({
    ...g,
    items: g.items.filter((it) =>
      !q || `${it.label} ${it.desc} ${it.key}`.toLowerCase().includes(q)),
  })).filter((g) => g.items.length);

  const current = SECTIONS.flatMap((g) => g.items).find((it) => it.key === section)!;
  const Panel = PANELS[section];

  return createPortal(
    <div className="dialog-overlay"
      onMouseDown={(e) => { if (e.target === e.currentTarget) closeDialog(); }}>
      <div className="elevated-panel settings-center-panel" role="dialog" aria-modal="true">
        {/* 顶部标题栏 */}
        <header className="flex items-center justify-between gap-3 px-5 py-3.5 shrink-0"
          style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}>
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="flex items-center justify-center rounded-lg"
              style={{ width: 30, height: 30, background: "var(--nwa-accent)" }}>
              <Settings size={16} style={{ color: "var(--nwa-bluish-00)" }} />
            </span>
            <div className="min-w-0">
              <h1 className="text-[15px] font-semibold leading-tight"
                style={{ color: "var(--nwa-label-primary)" }}>控制台</h1>
              <p className="text-[11px] mt-0.5" style={{ color: "var(--nwa-label-caption)" }}>
                系统状态、智能能力与安全治理
              </p>
            </div>
          </div>
          <button className="icon-button" onClick={closeDialog} title="关闭 (Esc)"
            style={{ width: 32, height: 32, borderRadius: "var(--nwa-radius-md)" }}>
            <X size={17} />
          </button>
        </header>

        <div className="flex flex-1 min-h-0">
          {/* 左侧分组导航 */}
          <nav className="shrink-0 overflow-y-auto py-3 px-2"
            style={{ width: 210, borderRight: "0.5px solid var(--nwa-border-l2)", background: "var(--nwa-bg-sidebar)" }}>
            <div className="relative mb-3 px-1">
              <Search size={13} className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                style={{ color: "var(--nwa-label-caption)" }} />
              <input className="field text-[12px]" style={{ paddingLeft: 30, paddingBlock: 5 }}
                placeholder="搜索设置…" value={query} onChange={(e) => setQuery(e.target.value)} />
            </div>
            {groups.map((g) => (
              <div key={g.group} className="mb-2.5">
                <div className="section-title px-2.5 py-1">{g.group}</div>
                {g.items.map((it) => (
                  <button key={it.key}
                    className={`nav-item px-2.5 py-2 w-full text-left ${section === it.key ? "is-active" : ""}`}
                    onClick={() => setSection(it.key)}>
                    <span className="shrink-0" style={{ color: section === it.key ? "var(--nwa-accent)" : "var(--nwa-label-tertiary)" }}>
                      {it.icon}
                    </span>
                    <span className="min-w-0 ml-2.5 flex-1">
                      <span className="block text-[12.5px] truncate"
                        style={{ color: section === it.key ? "var(--nwa-label-primary)" : "var(--nwa-label-secondary)" }}>
                        {it.label}
                      </span>
                      <span className="block text-[10px] truncate mt-px"
                        style={{ color: "var(--nwa-label-caption)" }}>{it.desc}</span>
                    </span>
                    {section === it.key && <ChevronRight size={13} style={{ color: "var(--nwa-accent)" }} />}
                  </button>
                ))}
              </div>
            ))}
            {!groups.length && (
              <p className="text-xs text-center py-6" style={{ color: "var(--nwa-label-caption)" }}>无匹配项</p>
            )}
            <div className="flex items-center gap-1.5 px-2.5 pt-2 mt-2"
              style={{ borderTop: "0.5px solid var(--nwa-border-l1)" }}>
              <Bot size={12} style={{ color: "var(--nwa-label-caption)" }} />
              <span className="text-[10px]" style={{ color: "var(--nwa-label-caption)" }}>Nuwa Console</span>
            </div>
          </nav>

          {/* 右侧内容区 */}
          <div className="flex-1 min-w-0 overflow-y-auto px-5 py-4">
            <Panel />
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
};
