/** dsh 式侧栏：Logo 区 → 会话列表（nav-item + accent 指示条） → 底部控制台入口 + 主题切换 */
import React from "react";
import {
  Bot, ChevronRight, MessageSquarePlus, Moon, Search, Settings, Sun, Trash2,
} from "lucide-react";
import { api, SessionInfo, fmtTime } from "../api";
import { useApp } from "../store";
import { toast } from "./ui";

export const Sidebar: React.FC = () => {
  const current = useApp((s) => s.currentSession);
  const setCurrent = useApp((s) => s.setCurrentSession);
  const openDialog = useApp((s) => s.openDialog);
  const theme = useApp((s) => s.theme);
  const toggleTheme = useApp((s) => s.toggleTheme);
  const status = useApp((s) => s.status);

  const [sessions, setSessions] = React.useState<SessionInfo[]>([]);
  const [q, setQ] = React.useState("");
  const llmOk = !!status?.kernel?.llm_available;

  const load = React.useCallback(async () => {
    try {
      const r = await api.get<{ sessions: SessionInfo[] }>(
        `/api/sessions?limit=50${q ? `&search=${encodeURIComponent(q)}` : ""}`);
      setSessions(r.sessions);
    } catch { /* 静默 */ }
  }, [q]);

  React.useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  const newSession = async () => {
    const s = await api.post<SessionInfo>("/api/sessions");
    setCurrent(s.id);
    load();
  };

  const del = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    await api.del(`/api/sessions/${id}`);
    if (current === id) setCurrent(null);
    toast("会话已删除");
    load();
  };

  return (
    <aside className="w-[260px] shrink-0 hidden lg:flex flex-col overflow-hidden"
      style={{ background: "var(--nwa-bg-sidebar)" }}>
      {/* Logo 区 */}
      <div className="flex items-center gap-2.5 px-4 pt-5 pb-3 shrink-0">
        <div className="flex items-center justify-center w-8 h-8 shrink-0 rounded-xl"
          style={{ background: "var(--nwa-accent)" }}>
          <Bot size={17} style={{ color: "var(--nwa-bluish-00)" }} />
        </div>
        <div className="min-w-0">
          <span className="text-[15px] font-semibold block leading-tight"
            style={{ color: "var(--nwa-label-primary)" }}>女娲</span>
          <span className="text-[11px] block leading-tight"
            style={{ color: "var(--nwa-label-caption)" }}>Nuwa Agent</span>
        </div>
      </div>

      {/* 新会话 */}
      <div className="px-3 pb-2 shrink-0">
        <button className="btn btn-secondary w-full" onClick={newSession}>
          <MessageSquarePlus size={15} /> 新会话
        </button>
      </div>

      {/* 会话搜索 */}
      <div className="px-3 pb-2 shrink-0">
        <div className="relative">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
            style={{ color: "var(--nwa-label-caption)" }} />
          <input className="field text-[13px]" style={{ paddingLeft: 32, paddingBlock: 6 }}
            placeholder="搜索会话…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>

      {/* 会话列表 */}
      <nav className="flex-1 overflow-y-auto px-3 py-1 space-y-0.5 min-h-0">
        {sessions.map((s) => (
          <div key={s.id}
            onClick={() => setCurrent(s.id)}
            className={`nav-item group px-3 py-2 ${current === s.id ? "is-active" : ""}`}>
            <div className="min-w-0 flex-1">
              <p className="text-[13px] truncate"
                style={{ color: current === s.id ? "var(--nwa-label-primary)" : "var(--nwa-label-secondary)" }}>
                {s.title}
              </p>
              <p className="text-[10.5px] mt-0.5" style={{ color: "var(--nwa-label-caption)" }}>
                {fmtTime(s.updated_at)} · {s.message_count} 条
              </p>
            </div>
            <button onClick={(e) => del(e, s.id)}
              className="opacity-0 group-hover:opacity-100 transition-opacity"
              style={{ color: "var(--nwa-label-caption)" }}
              title="删除会话">
              <Trash2 size={14} />
            </button>
          </div>
        ))}
        {!sessions.length && (
          <p className="text-xs text-center py-6" style={{ color: "var(--nwa-label-caption)" }}>暂无会话</p>
        )}
      </nav>

      {/* 底部：统一控制台入口（打开分组设置面板） */}
      <div className="shrink-0 px-3 pt-2" style={{ borderTop: "0.5px solid var(--nwa-border-l1)" }}>
        <button className="nav-item w-full px-3 py-2.5 mb-1" onClick={() => openDialog("center")}
          title="打开控制台">
          <span className="shrink-0 flex items-center justify-center rounded-lg"
            style={{ width: 26, height: 26, background: "var(--nwa-layer-3)" }}>
            <Settings size={15} style={{ color: "var(--nwa-accent)" }} />
          </span>
          <span className="min-w-0 ml-2.5 flex-1 text-left">
            <span className="block text-[13px]" style={{ color: "var(--nwa-label-primary)" }}>控制台</span>
            <span className="block text-[10px] mt-0.5" style={{ color: "var(--nwa-label-caption)" }}>
              状态 · 技能 · 安全 · 系统
            </span>
          </span>
          <ChevronRight size={15} style={{ color: "var(--nwa-label-caption)" }} />
        </button>

        {/* 状态 + 主题切换行 */}
        <div className="flex items-center justify-between px-1 pb-3 pt-1">
          <div className="flex items-center gap-1.5 min-w-0" title={llmOk ? "LLM 在线" : "LLM 离线"}>
            <span className="inline-block w-2 h-2 rounded-full shrink-0"
              style={{ background: llmOk ? "var(--nwa-green-500)" : "var(--nwa-red-500)" }} />
            <span className="text-[11px] truncate" style={{ color: "var(--nwa-label-tertiary)" }}>
              {llmOk ? "LLM 在线" : "LLM 离线"}
            </span>
          </div>
          <button className="icon-button" onClick={toggleTheme}
            title={theme === "dark" ? "切换到浅色" : "切换到深色"}>
            {theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
          </button>
        </div>
      </div>
    </aside>
  );
};
