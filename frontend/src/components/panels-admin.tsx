/** 管理面板 II（Dialog 内容组件）：记忆 / 配置 / 用量分析 / 定时任务 / 日志 */
import React from "react";
import { Clock, Database, Network, Pause, Play, RefreshCw, Search, Trash2, Zap } from "lucide-react";
import { api, fmtTime } from "../api";
import { Badge, EmptyState, SettingsCard, Spinner, toast } from "./ui";
import { BarChart } from "./charts";
import { MemoryGraph } from "./MemoryGraph";

// ============ 分段控件（dsh 风格：R12 外层 + R8 分段） ============
const SegmentedControl: React.FC<{
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: React.ReactNode }[];
}> = ({ value, onChange, options }) => (
  <div
    className="inline-flex items-center self-start shrink-0"
    style={{
      padding: 3,
      borderRadius: "var(--nwa-radius-md)",
      background: "var(--nwa-layer-3)",
      border: "0.5px solid var(--nwa-border-l2)",
    }}
  >
    {options.map((o) => {
      const active = o.value === value;
      return (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          className="inline-flex items-center gap-1.5 text-[13px]"
          style={{
            padding: "6px 14px",
            borderRadius: "var(--nwa-radius-sm)",
            fontWeight: active ? 600 : 500,
            color: active ? "var(--nwa-label-primary)" : "var(--nwa-label-secondary)",
            background: active ? "var(--nwa-layer-1)" : "transparent",
            boxShadow: active ? "var(--nwa-elevation-soft)" : "none",
            border: "none",
            cursor: "pointer",
            transition: "all var(--nwa-dur-fast) var(--nwa-ease)",
          }}
        >
          {o.label}
        </button>
      );
    })}
  </div>
);

// ============ 语义检索（保留原有列表逻辑） ============
const MemorySearch: React.FC = () => {
  const [q, setQ] = React.useState("");
  const [items, setItems] = React.useState<any[]>([]);
  const [busy, setBusy] = React.useState(false);

  const search = async () => {
    setBusy(true);
    try {
      const r = await api.get<{ memories: any[] }>(`/api/memory?query=${encodeURIComponent(q)}&top_k=15`);
      setItems(r.memories);
    } catch (e: any) { toast(e.message, "err"); }
    setBusy(false);
  };

  return (
    <SettingsCard title="图增强语义检索" sub="情绪加权 · 时间感知">
      <div className="flex gap-2 mb-4">
        <div className="relative flex-1">
          <Search size={15} className="absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none"
            style={{ color: "var(--nwa-label-caption)" }} />
          <input className="field" style={{ paddingLeft: 34 }}
            placeholder="语义检索记忆…" value={q}
            onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} />
        </div>
        <button className="btn btn-primary" onClick={search} disabled={busy}>检索</button>
      </div>
      {busy ? <div className="flex justify-center py-10"><Spinner /></div> : (
        <div className="space-y-2.5">
          {items.map((m, i) => (
            <div key={i} className="settings-card" style={{ padding: 14 }}>
              <p className="text-sm leading-relaxed" style={{ color: "var(--nwa-label-primary)" }}>
                {m.text || m.content}
              </p>
              <div className="flex items-center gap-3 mt-2 text-[11px]" style={{ color: "var(--nwa-label-caption)" }}>
                <span>重要度 {m.importance ?? "-"}</span>
                <span>{fmtTime(m.timestamp || m.created_at)}</span>
                {m.emotion && <Badge tone="acc">{typeof m.emotion === "string" ? m.emotion : "情绪标记"}</Badge>}
              </div>
            </div>
          ))}
          {!items.length && <EmptyState text="输入检索词开始语义搜索" icon={<Database size={24} />} />}
        </div>
      )}
    </SettingsCard>
  );
};

// ============ 记忆（图谱 + 检索 双模式） ============
export const MemoryPanel: React.FC = () => {
  const [tab, setTab] = React.useState<"graph" | "search">("graph");

  return (
    <div className="flex flex-col gap-3">
      <SegmentedControl
        value={tab}
        onChange={(v) => setTab(v as "graph" | "search")}
        options={[
          { value: "graph", label: <><Network size={14} /> 记忆图谱</> },
          { value: "search", label: <><Search size={14} /> 语义检索</> },
        ]}
      />
      {tab === "graph" ? (
        <div style={{ height: "min(55vh, 560px)", minHeight: 420 }}>
          <MemoryGraph />
        </div>
      ) : (
        <MemorySearch />
      )}
    </div>
  );
};

// ============ 配置 ============
export const ConfigPanel: React.FC = () => {
  const [text, setText] = React.useState("");
  const [path, setPath] = React.useState("");
  const [dirty, setDirty] = React.useState(false);

  React.useEffect(() => {
    api.get<{ config: any; path: string }>("/api/config").then((r) => {
      setText(JSON.stringify(r.config, null, 2));
      setPath(r.path);
    });
  }, []);

  const save = async () => {
    try {
      const cfg = JSON.parse(text);
      await api.put("/api/config", { config: cfg });
      toast("配置已保存（重启服务后生效）");
      setDirty(false);
    } catch (e: any) { toast(`保存失败: ${e.message}`, "err"); }
  };

  return (
    <SettingsCard title="配置编辑" sub={path}
      right={
        <button className="btn btn-primary" onClick={save} disabled={!dirty} style={{ height: 30, fontSize: 13 }}>
          保存
        </button>
      }>
      <textarea
        className="w-full h-[52vh] code-block p-4 outline-none resize-none border-0"
        style={{ boxShadow: "var(--nwa-focus-ring)" }}
        spellCheck={false}
        value={text}
        onChange={(e) => { setText(e.target.value); setDirty(true); }}
      />
      <p className="text-[11px] mt-2 flex items-center gap-1.5" style={{ color: "var(--nwa-label-caption)" }}>
        <RefreshCw size={11} /> 修改后需重启服务生效
      </p>
    </SettingsCard>
  );
};

// ============ 用量分析 ============
export const AnalyticsPanel: React.FC = () => {
  const [days, setDays] = React.useState(30);
  const [data, setData] = React.useState<any>(null);

  React.useEffect(() => {
    api.get(`/api/analytics?days=${days}`).then(setData);
  }, [days]);

  if (!data) return <div className="flex justify-center py-16"><Spinner /></div>;

  const stats = [
    { label: "总 Token", value: data.total_tokens, color: "var(--nwa-accent)" },
    { label: "消息数", value: data.total_messages, color: "var(--nwa-green-500)" },
    { label: "会话数", value: data.sessions, color: "var(--nwa-amber-600)" },
  ];

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-4">
        {stats.map((s) => (
          <SettingsCard key={s.label}>
            <p className="text-xs mb-1" style={{ color: "var(--nwa-label-tertiary)" }}>{s.label}</p>
            <p className="text-2xl font-bold tabular-nums" style={{ color: s.color }}>{s.value}</p>
          </SettingsCard>
        ))}
      </div>
      <SettingsCard title="每日 Token 趋势"
        right={
          <select className="field w-auto text-xs" style={{ height: 30, paddingBlock: 4 }}
            value={days} onChange={(e) => setDays(+e.target.value)}>
            <option value={7}>近 7 天</option>
            <option value={30}>近 30 天</option>
            <option value={90}>近 90 天</option>
          </select>
        }>
        <BarChart data={data.daily} />
      </SettingsCard>
    </div>
  );
};

// ============ 定时任务 ============
export const CronPanel: React.FC = () => {
  const [jobs, setJobs] = React.useState<any[]>([]);
  const [name, setName] = React.useState("");
  const [prompt, setPrompt] = React.useState("");
  const [interval, setInterval] = React.useState(3600);
  const [running, setRunning] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    const r = await api.get<{ jobs: any[] }>("/api/cron");
    setJobs(r.jobs);
  }, []);
  React.useEffect(() => { load(); }, [load]);

  const add = async () => {
    if (!name.trim() || !prompt.trim()) { toast("请填写任务名称与提示词", "err"); return; }
    await api.post("/api/cron", { name, prompt, interval_seconds: Math.max(60, interval) });
    setName(""); setPrompt("");
    toast("任务已创建");
    load();
  };
  const toggle = async (j: any) => { await api.put(`/api/cron/${j.id}?enabled=${!j.enabled}`); load(); };
  const del = async (id: string) => { await api.del(`/api/cron/${id}`); toast("已删除"); load(); };
  const run = async (id: string) => {
    setRunning(id);
    try {
      await api.post(`/api/cron/${id}/run`);
      toast("任务已执行");
    } catch (e: any) { toast(e.message, "err"); }
    setRunning(null);
    load();
  };

  return (
    <div className="space-y-4">
      <SettingsCard title="创建定时任务">
        <div className="flex gap-2 mb-3">
          <input className="field" placeholder="任务名称" value={name} onChange={(e) => setName(e.target.value)} />
          <input className="field w-36" type="number" min={60} title="间隔（秒）" value={interval}
            onChange={(e) => setInterval(+e.target.value)} />
          <button className="btn btn-primary shrink-0" onClick={add}>添加</button>
        </div>
        <textarea className="field h-20 resize-none" placeholder="任务提示词（每轮由内核执行）"
          value={prompt} onChange={(e) => setPrompt(e.target.value)} />
      </SettingsCard>
      <SettingsCard title="任务列表">
        <div className="space-y-2.5">
          {jobs.map((j) => (
            <div key={j.id} className="settings-card flex items-start justify-between gap-3" style={{ padding: 14 }}>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-semibold" style={{ color: "var(--nwa-label-primary)" }}>{j.name}</h3>
                  {j.enabled ? <Badge tone="green">运行中</Badge> : <Badge tone="dim">已暂停</Badge>}
                </div>
                <p className="text-xs mt-1 truncate" style={{ color: "var(--nwa-label-tertiary)" }}>{j.prompt}</p>
                <p className="text-[11px] mt-1 flex items-center gap-1" style={{ color: "var(--nwa-label-caption)" }}>
                  <Clock size={11} /> 每 {Math.round(j.interval_seconds / 60)} 分钟
                  {j.last_result && <span className="truncate">· 上次: {String(j.last_result).slice(0, 40)}</span>}
                </p>
              </div>
              <div className="flex gap-1 shrink-0">
                <button className="btn btn-secondary" style={{ height: 28, width: 28, padding: 0 }}
                  title="立即执行" disabled={running === j.id} onClick={() => run(j.id)}>
                  {running === j.id ? <Spinner size={13} /> : <Zap size={13} />}
                </button>
                <button className="btn btn-secondary" style={{ height: 28, width: 28, padding: 0 }}
                  title={j.enabled ? "暂停" : "启用"} onClick={() => toggle(j)}>
                  {j.enabled ? <Pause size={13} /> : <Play size={13} />}
                </button>
                <button className="btn btn-danger" style={{ height: 28, width: 28, padding: 0 }}
                  title="删除" onClick={() => del(j.id)}>
                  <Trash2 size={13} />
                </button>
              </div>
            </div>
          ))}
          {!jobs.length && <EmptyState text="暂无定时任务" icon={<Clock size={24} />} />}
        </div>
      </SettingsCard>
    </div>
  );
};

// ============ 日志 ============
export const LogsPanel: React.FC = () => {
  const [files, setFiles] = React.useState<string[]>([]);
  const [file, setFile] = React.useState("nuwa.log");
  const [level, setLevel] = React.useState("ALL");
  const [lines, setLines] = React.useState<string[]>([]);
  const [auto, setAuto] = React.useState(false);
  const viewRef = React.useRef<HTMLPreElement>(null);

  React.useEffect(() => {
    api.get<{ files: string[] }>("/api/logs/files").then((r) => {
      setFiles(r.files.length ? r.files : ["nuwa.log"]);
      setFile(r.files[0] || "nuwa.log");
    });
  }, []);

  const refresh = React.useCallback(async () => {
    const r = await api.get<{ lines: string[] }>(
      `/api/logs?file=${encodeURIComponent(file)}&level=${level}&lines=300&tail=true`);
    setLines(r.lines || []);
  }, [file, level]);
  React.useEffect(() => { refresh(); }, [refresh]);
  React.useEffect(() => {
    if (!auto) return;
    const t = setInterval(refresh, 4000);
    return () => clearInterval(t);
  }, [auto, refresh]);

  React.useEffect(() => {
    const el = viewRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines]);

  return (
    <SettingsCard title="日志查看器" sub="按级别过滤 · 实时追踪"
      right={
        <label className="flex items-center gap-2 text-xs cursor-pointer"
          style={{ color: "var(--nwa-label-secondary)" }}>
          <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)}
            style={{ accentColor: "var(--nwa-accent)" }} />
          实时刷新
        </label>
      }>
      <div className="flex gap-2 mb-3">
        <select className="field w-auto text-xs" value={file} onChange={(e) => setFile(e.target.value)}>
          {files.map((f) => <option key={f}>{f}</option>)}
        </select>
        <select className="field w-auto text-xs" value={level} onChange={(e) => setLevel(e.target.value)}>
          {["ALL", "INFO", "WARNING", "ERROR"].map((l) => <option key={l}>{l}</option>)}
        </select>
      </div>
      <pre ref={viewRef} className="code-block p-4 h-[52vh] overflow-auto whitespace-pre-wrap">
        {lines.map((ln, i) => (
          <div key={i} style={{
            color: ln.includes("| ERROR |") ? "var(--nwa-red-500)"
              : ln.includes("| WARNING |") ? "var(--nwa-amber-500)"
              : "var(--nwa-label-secondary)",
          }}>
            {ln}
          </div>
        ))}
        {!lines.length && <span style={{ color: "var(--nwa-label-caption)" }}>（暂无日志）</span>}
      </pre>
    </SettingsCard>
  );
};
