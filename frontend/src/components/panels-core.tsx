/** 管理面板 I（Dialog 内容组件）：状态 / 技能 / 会话 */
import React from "react";
import { Activity, Boxes, RefreshCw, Search, Trash2 } from "lucide-react";
import { api, SkillInfo, SessionInfo, SRC_LABEL, fmtTime } from "../api";
import { useApp } from "../store";
import { Badge, EmptyState, Meter, SettingsCard, Spinner, toast } from "./ui";
import { RadarChart } from "./charts";

// ============ 状态（内核 / 技能 / 生理 + 情绪雷达 + 驱动力 + 最近会话） ============
export const StatusPanel: React.FC = () => {
  const status = useApp((s) => s.status);
  const refresh = useApp((s) => s.refreshStatus);
  const [busy, setBusy] = React.useState(false);

  const reload = async () => { setBusy(true); await refresh(); setBusy(false); };
  React.useEffect(() => {
    reload();
    const t = setInterval(reload, 6000);
    return () => clearInterval(t);
  }, []);

  if (!status) return <div className="flex justify-center py-16"><Spinner /></div>;
  const k = status.kernel;
  const st = k?.state;

  return (
    <div className="space-y-4">
      {/* 内核 / 技能注册表 / 生理状态 三卡 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <SettingsCard>
          <div className="mb-4">
            <h3 className="text-sm font-semibold" style={{ color: "var(--nwa-label-primary)" }}>内核</h3>
            <p className="text-xs mt-0.5" style={{ color: "var(--nwa-label-tertiary)" }}>
              {k?.available ? "运行中" : "不可用"}
            </p>
          </div>
          <div className="space-y-2 text-sm">
            <div className="flex justify-between items-center">
              <span style={{ color: "var(--nwa-label-secondary)" }}>LLM</span>
              {k?.llm_available ? <Badge tone="green">已连接</Badge> : <Badge tone="red">未连接</Badge>}
            </div>
            <div className="flex justify-between items-center">
              <span style={{ color: "var(--nwa-label-secondary)" }}>模型</span>
              <span className="text-xs code-inline" style={{ background: "var(--nwa-code-bg)", padding: "1px 6px", borderRadius: "var(--nwa-radius-xs)" }}>
                {k?.model || "-"}
              </span>
            </div>
            <div className="flex justify-between items-center">
              <span style={{ color: "var(--nwa-label-secondary)" }}>项目</span>
              <span className="text-xs" style={{ color: "var(--nwa-label-primary)" }}>{k?.project || "-"}</span>
            </div>
            <div className="flex justify-between items-center">
              <span style={{ color: "var(--nwa-label-secondary)" }}>运行时长</span>
              <span className="text-xs tabular-nums" style={{ color: "var(--nwa-label-primary)" }}>
                {k?.uptime_hint || "-"}
              </span>
            </div>
          </div>
        </SettingsCard>

        <SettingsCard>
          <div className="mb-4">
            <h3 className="text-sm font-semibold" style={{ color: "var(--nwa-label-primary)" }}>技能注册表</h3>
            <p className="text-xs mt-0.5" style={{ color: "var(--nwa-label-tertiary)" }}>
              {status.skills?.available ? "就绪" : "不可用"}
            </p>
          </div>
          {status.skills?.available && (
            <div className="space-y-2 text-sm">
              <div className="flex justify-between">
                <span style={{ color: "var(--nwa-label-secondary)" }}>已注册</span>
                <span className="font-semibold tabular-nums" style={{ color: "var(--nwa-label-primary)" }}>
                  {status.skills.total}
                </span>
              </div>
              <div className="flex justify-between">
                <span style={{ color: "var(--nwa-label-secondary)" }}>启用中</span>
                <span className="font-semibold tabular-nums" style={{ color: "var(--nwa-green-500)" }}>
                  {status.skills.enabled}
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5 pt-1">
                {Object.entries(status.skills.sources).map(([src, n]) => (
                  <Badge key={src} tone="dim">{SRC_LABEL[src] || src} × {n}</Badge>
                ))}
              </div>
            </div>
          )}
        </SettingsCard>

        <SettingsCard>
          <div className="mb-4">
            <h3 className="text-sm font-semibold" style={{ color: "var(--nwa-label-primary)" }}>生理状态</h3>
            <p className="text-xs mt-0.5" style={{ color: "var(--nwa-label-tertiary)" }}>生物节律模拟</p>
          </div>
          {st && (
            <div className="space-y-2.5">
              <Meter label="精力" value={st.energy} color="var(--nwa-green-500)" />
              <Meter label="熵值" value={st.system_entropy} color="var(--nwa-amber-500)" />
              <Meter label="亲密度" value={st.rapport} />
            </div>
          )}
        </SettingsCard>
      </div>

      {/* 情绪雷达 + 驱动力 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <SettingsCard title="情绪谱 (8 维)" sub="17 维状态向量 · PID 调制 · 黎曼语义场演化">
          {st?.emotional_spectrum
            ? <RadarChart data={st.emotional_spectrum} />
            : <EmptyState text="暂无情绪数据" icon={<Activity size={24} />} />}
        </SettingsCard>
        <SettingsCard title="驱动力系统" sub="社交饥渴 / 好奇心 / 能量代谢">
          {st?.drives ? (
            <div className="space-y-2.5 pt-2">
              {Object.entries(st.drives).map(([k2, v]) => <Meter key={k2} label={k2} value={v} />)}
            </div>
          ) : <EmptyState text="暂无驱动力数据" icon={<Activity size={24} />} />}
        </SettingsCard>
      </div>

      {/* 最近会话（发丝线行） */}
      <SettingsCard
        title="最近会话"
        right={
          <button className="btn btn-ghost" onClick={reload} disabled={busy} style={{ height: 30, padding: "0 10px", fontSize: 13 }}>
            <RefreshCw size={14} className={busy ? "animate-spin" : ""} /> 刷新
          </button>
        }>
        {(status.sessions?.recent || []).slice(0, 8).map((s) => (
          <div key={s.id} className="table-row flex items-center justify-between py-2 text-sm">
            <span className="truncate" style={{ color: "var(--nwa-label-primary)" }}>{s.title}</span>
            <span className="text-xs shrink-0 ml-3 tabular-nums" style={{ color: "var(--nwa-label-caption)" }}>
              {s.message_count} 条 · {fmtTime(s.updated_at)}
            </span>
          </div>
        ))}
        {!(status.sessions?.recent || []).length && (
          <EmptyState text="暂无会话记录" />
        )}
      </SettingsCard>
    </div>
  );
};

// ============ 技能 ============
export const SkillsPanel: React.FC = () => {
  const [skills, setSkills] = React.useState<SkillInfo[]>([]);
  const [dirs, setDirs] = React.useState<string[]>([]);
  const [conflicts, setConflicts] = React.useState<any[]>([]);
  const [loadErrors, setLoadErrors] = React.useState<{ path: string; stage: string; error: string }[]>([]);
  const [detail, setDetail] = React.useState<any>(null);
  const [loading, setLoading] = React.useState(true);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const r = await api.get<{
        skills: SkillInfo[]; dirs: string[]; conflicts: any[];
        errors?: { path: string; stage: string; error: string }[];
      }>("/api/skills");
      setSkills(r.skills); setDirs(r.dirs); setConflicts(r.conflicts || []);
      setLoadErrors(r.errors || []);
    } catch (e: any) { toast(e.message, "err"); }
    setLoading(false);
  }, []);
  React.useEffect(() => { load(); }, [load]);

  const toggle = async (s: SkillInfo) => {
    await api.put(`/api/skills/${s.name}/toggle?enabled=${!s.enabled}`);
    toast(`${s.name} 已${s.enabled ? "停用" : "启用"}`);
    load();
  };
  const view = async (name: string) => {
    setDetail(await api.get(`/api/skills/${encodeURIComponent(name)}`));
  };
  const rescan = async () => {
    const r = await api.post<{ total: number }>("/api/skills/reload");
    toast(`重扫描完成: ${r.total} 个技能`);
    load();
  };

  return (
    <div className="space-y-4">
      {/* 技能目录 */}
      <SettingsCard
        title="技能管理"
        sub="兼容 Agent Skills (SKILL.md) · dsh 技能包 · Python AgentSkill 三源合并"
        right={
          <button className="btn btn-secondary" onClick={rescan} style={{ height: 30, padding: "0 12px", fontSize: 13 }}>
            <RefreshCw size={14} /> 重新扫描
          </button>
        }>
        {loading ? <div className="flex justify-center py-10"><Spinner /></div> : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {skills.map((s) => (
              <div key={s.name}
                className="group settings-card p-4 cursor-pointer transition-colors"
                style={{ padding: 14 }}
                onMouseEnter={(e) => { e.currentTarget.style.borderColor = "var(--nwa-border-l4)"; }}
                onMouseLeave={(e) => { e.currentTarget.style.borderColor = "var(--nwa-border-l2)"; }}
                onClick={() => view(s.name)}>
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-sm font-semibold truncate" style={{ color: "var(--nwa-label-primary)" }}>{s.name}</h3>
                  <Badge tone={s.enabled ? "green" : "dim"}>{s.enabled ? "启用" : "停用"}</Badge>
                </div>
                <p className="text-xs mt-2 line-clamp-2 leading-relaxed"
                  style={{ color: "var(--nwa-label-tertiary)" }}>{s.description}</p>
                <div className="flex items-center justify-between mt-3">
                  <Badge tone="acc">{SRC_LABEL[s.source] || s.source}</Badge>
                  <div className="flex gap-1">
                    <button className="btn btn-ghost" style={{ height: 26, padding: "0 8px", fontSize: 12 }}
                      onClick={(e) => { e.stopPropagation(); view(s.name); }}>详情</button>
                    <button className="btn btn-ghost" style={{ height: 26, padding: "0 8px", fontSize: 12 }}
                      onClick={(e) => { e.stopPropagation(); toggle(s); }}>
                      {s.enabled ? "停用" : "启用"}
                    </button>
                  </div>
                </div>
              </div>
            ))}
            {!skills.length && <EmptyState text="未发现技能" icon={<Boxes size={24} />} />}
          </div>
        )}
        <div className="mt-4 space-y-1">
          {dirs.map((d) => (
            <p key={d} className="text-[11px] truncate"
              style={{ fontFamily: "var(--nwa-font-mono)", color: "var(--nwa-label-caption)" }}>📁 {d}</p>
          ))}
          {conflicts.length > 0 && (
            <p className="text-[11px] pt-1" style={{ color: "var(--nwa-amber-600)" }}>
              ⚠ 同名冲突（先到先得）: {conflicts.map((c) => c.name).join(", ")}
            </p>
          )}
        </div>
      </SettingsCard>

      {/* 加载失败的技能：此前这些失败只写后端日志，面板不可见 */}
      {loadErrors.length > 0 && (
        <SettingsCard title="加载失败的技能" sub={`${loadErrors.length} 个技能未能注册`}>
          <div className="space-y-2">
            {loadErrors.map((e, i) => (
              <div key={`${e.path}-${i}`} className="p-3 rounded-lg"
                style={{ background: "var(--nwa-red-50, rgba(239,68,68,0.08))", border: "1px solid var(--nwa-border-l2)" }}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium truncate"
                    style={{ fontFamily: "var(--nwa-font-mono)", color: "var(--nwa-label-primary)" }}>{e.path}</span>
                  <Badge tone="red">{e.stage}</Badge>
                </div>
                <p className="text-[11px] mt-1 break-all" style={{ color: "var(--nwa-red-600)" }}>{e.error}</p>
              </div>
            ))}
          </div>
        </SettingsCard>
      )}

      {/* 技能详情 */}
      {detail && (
        <SettingsCard title={detail.name} sub={detail.description}
          right={
            <button className="btn btn-ghost" onClick={() => setDetail(null)} style={{ height: 30, fontSize: 13 }}>
              关闭
            </button>
          }>
          <div className="flex gap-2 mb-3 flex-wrap">
            <Badge tone="acc">{SRC_LABEL[detail.source] || detail.source}</Badge>
            {detail.version && <Badge tone="dim">v{detail.version}</Badge>}
            {detail.metadata?.plugin && <Badge tone="violet">plugin: {detail.metadata.plugin}</Badge>}
          </div>
          {detail.path && (
            <p className="text-xs mb-3 truncate"
              style={{ fontFamily: "var(--nwa-font-mono)", color: "var(--nwa-label-caption)" }}>
              {detail.path}
            </p>
          )}
          <pre className="code-block p-4 whitespace-pre-wrap max-h-[42vh] overflow-auto">{detail.body || "（无正文）"}</pre>
        </SettingsCard>
      )}
    </div>
  );
};

// ============ 会话 ============
export const SessionsPanel: React.FC = () => {
  const [q, setQ] = React.useState("");
  const [rows, setRows] = React.useState<(SessionInfo & { session_title?: string; tokens?: number; created_at?: number; content?: string })[]>([]);
  const [mode, setMode] = React.useState<"sessions" | "search">("sessions");

  const load = React.useCallback(async () => {
    if (q.trim()) {
      setMode("search");
      const r = await api.get<{ results: any[] }>(`/api/search?query=${encodeURIComponent(q)}`);
      setRows(r.results);
    } else {
      setMode("sessions");
      const r = await api.get<{ sessions: SessionInfo[] }>("/api/sessions?limit=200");
      setRows(r.sessions);
    }
  }, [q]);
  React.useEffect(() => { const t = setTimeout(load, 200); return () => clearTimeout(t); }, [load]);

  const del = async (id: string) => {
    await api.del(`/api/sessions/${id}`);
    toast("已删除");
    load();
  };

  return (
    <SettingsCard title="会话管理" sub="SQLite (SQLModel 异步 ORM) 存储 · 全文搜索">
      <div className="relative mb-4">
        <Search size={15} className="absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none"
          style={{ color: "var(--nwa-label-caption)" }} />
        <input className="field" style={{ paddingLeft: 34 }}
          placeholder="全文搜索消息内容…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs" style={{ color: "var(--nwa-label-tertiary)" }}>
            <th className="py-2.5 pr-3 font-medium" style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}>
              {mode === "search" ? "命中消息" : "标题"}
            </th>
            <th className="py-2.5 pr-3 font-medium" style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}>来源</th>
            <th className="py-2.5 pr-3 font-medium" style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}>消息/Token</th>
            <th className="py-2.5 pr-3 font-medium" style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}>时间</th>
            <th className="py-2.5 w-16" style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={`${r.id}-${i}`} className="table-row">
              <td className="py-2.5 pr-3 max-w-[280px] truncate" style={{ color: "var(--nwa-label-primary)" }}>
                {mode === "search" ? r.content : r.title}
              </td>
              <td className="py-2.5 pr-3"><Badge tone="dim">{r.source || "web"}</Badge></td>
              <td className="py-2.5 pr-3 tabular-nums" style={{ color: "var(--nwa-label-secondary)" }}>
                {mode === "search" ? (r.tokens ?? "-") : `${r.message_count} / ${r.total_tokens}`}
              </td>
              <td className="py-2.5 pr-3 text-xs" style={{ color: "var(--nwa-label-caption)" }}>
                {fmtTime(mode === "search" ? r.created_at : r.updated_at)}
              </td>
              <td className="py-2.5">
                <button className="btn btn-danger" style={{ height: 28, width: 28, padding: 0 }}
                  onClick={() => del(r.id)} title="删除">
                  <Trash2 size={14} />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <EmptyState text="无记录" icon={<Search size={24} />} />}
    </SettingsCard>
  );
};
