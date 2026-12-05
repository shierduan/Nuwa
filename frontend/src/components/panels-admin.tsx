/** 管理面板 II（Dialog 内容组件）：记忆 / 配置 / 用量分析 / 定时任务 / 日志 */
import React from "react";
import { Clock, Database, Network, Pause, Play, RefreshCw, ScrollText, Search, Shield, Sparkles, Trash2, Zap } from "lucide-react";
import { api, fmtTime, AssetInfo, AuditEntry, IntentInfo, ApprovalInfo, ProactiveMessage } from "../api";
import { Badge, BadgeTone, EmptyState, SettingsCard, Spinner, toast } from "./ui";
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
      const r = await api.put<{ ok: boolean; applied?: string[]; requires_restart?: string[] }>(
        "/api/config", { config: cfg }
      );
      const applied = r.applied?.length ? `已生效: ${r.applied.join(", ")}` : "已写入磁盘";
      toast(r.requires_restart?.length
        ? `${applied}；需重启: ${r.requires_restart.join(", ")}`
        : `${applied}（无需重启）`);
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
        <RefreshCw size={11} /> 心跳/意图阈值/语义场开关立即生效；LLM 与监听地址需重启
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

// ============ 资产与授权 ============
const CATEGORY_LABEL: Record<string, string> = {
  user: "用户资产", agent: "自身资产", delegated: "授权资产",
};

const riskTone = (risk: number): BadgeTone =>
  risk >= 3 ? "red" : risk === 2 ? "amber" : risk === 1 ? "violet" : "green";

export const AssetsPanel: React.FC = () => {
  const [assets, setAssets] = React.useState<AssetInfo[]>([]);
  const [filter, setFilter] = React.useState("all");
  const [busy, setBusy] = React.useState(false);

  const refresh = React.useCallback(async () => {
    setBusy(true);
    try {
      const r = await api.get<{ assets: AssetInfo[]; error?: string }>("/api/assets");
      setAssets(r.assets || []);
      if (r.error) toast(r.error, "err");
    } catch (e: any) { toast(e.message, "err"); }
    setBusy(false);
  }, []);
  React.useEffect(() => { refresh(); }, [refresh]);

  const grant = async (a: AssetInfo) => {
    try {
      await api.post(`/api/assets/${encodeURIComponent(a.id)}/grant`, {
        operations: a.operations?.length ? a.operations : ["read"],
        note: "WebUI 授权",
      });
      toast("授权已生效");
      refresh();
    } catch (e: any) { toast(e.message, "err"); }
  };

  const revoke = async (a: AssetInfo) => {
    try {
      await api.del(`/api/assets/${encodeURIComponent(a.id)}/grant`);
      toast("授权已撤销");
      refresh();
    } catch (e: any) { toast(e.message, "err"); }
  };

  const rows = assets.filter((a) => filter === "all" || a.category === filter);
  return (
    <SettingsCard title="资产与授权" sub="三类资产 · L0–L3 风险分级 · 用户资产默认不可见"
      right={
        <button className="btn btn-secondary" onClick={refresh}>
          <RefreshCw size={14} /> 刷新
        </button>
      }>
      <div className="mb-4">
        <SegmentedControl value={filter} onChange={setFilter} options={[
          { value: "all", label: "全部" },
          { value: "user", label: "用户" },
          { value: "agent", label: "自身" },
          { value: "delegated", label: "已授权" },
        ]} />
      </div>
      {busy ? <div className="flex justify-center py-10"><Spinner /></div> : rows.length ? (
        <div className="space-y-2.5">
          {rows.map((a) => (
            <div key={a.id} className="settings-card" style={{ padding: 14 }}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[13px] font-medium truncate"
                    style={{ color: "var(--nwa-label-primary)" }}>
                    {a.name || a.id}
                  </p>
                  <p className="text-[11px] mt-0.5 truncate"
                    style={{ color: "var(--nwa-label-caption)" }}>{a.id}</p>
                </div>
                <div className="flex gap-1.5 shrink-0">
                  <Badge tone={a.category === "user" ? "red" : a.category === "delegated" ? "acc" : "green"}>
                    {CATEGORY_LABEL[a.category] || a.category}
                  </Badge>
                  <Badge tone={riskTone(a.risk)}>{a.risk_name || `L${a.risk}`}</Badge>
                </div>
              </div>
              {a.description && (
                <p className="text-xs mt-2" style={{ color: "var(--nwa-label-secondary)" }}>
                  {a.description}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-1.5 mt-2.5">
                {(a.operations || []).map((op) => <Badge key={op}>{op}</Badge>)}
                <Badge tone={a.authorized ? "green" : "dim"}>
                  {a.authorized ? "可自主使用" : "不可用 / 需授权"}
                </Badge>
              </div>
              {a.grant && (
                <p className="text-[11px] mt-2" style={{ color: "var(--nwa-label-caption)" }}>
                  授权于 {fmtTime(a.grant.granted_at)}
                  {a.grant.expires_at ? ` · 到期 ${fmtTime(a.grant.expires_at)}` : " · 长期"}
                  {a.grant.note ? ` · ${a.grant.note}` : ""}
                </p>
              )}
              <div className="flex gap-2 mt-3">
                {a.category !== "agent" && !a.authorized && (
                  <button className="btn btn-secondary text-xs" onClick={() => grant(a)}>授予声明操作</button>
                )}
                {a.grant && (
                  <button className="btn btn-secondary text-xs" onClick={() => revoke(a)}>撤销授权</button>
                )}
              </div>
            </div>
          ))}
        </div>
      ) : <EmptyState text="没有匹配的资产" icon={<Shield size={24} />} />}
    </SettingsCard>
  );
};

// ============ 意图提案 ============
const intentTone = (status: string): BadgeTone =>
  status === "allowed" ? "green" : status === "blocked" ? "red"
    : status === "needs_confirmation" ? "amber" : "dim";

export const IntentsPanel: React.FC = () => {
  const [intents, setIntents] = React.useState<IntentInfo[]>([]);
  const [approvals, setApprovals] = React.useState<ApprovalInfo[]>([]);
  const [messages, setMessages] = React.useState<ProactiveMessage[]>([]);
  const [status, setStatus] = React.useState("all");
  const [heartbeat, setHeartbeat] = React.useState<{ enabled: boolean; running: boolean; intent_interval: number; last_intent_time: number } | null>(null);
  const [busy, setBusy] = React.useState(false);

  const refresh = React.useCallback(async () => {
    setBusy(true);
    try {
      const q = status === "all" ? "" : `&status=${encodeURIComponent(status)}`;
      const [ir, ar, mr] = await Promise.all([
        api.get<{ intents: IntentInfo[]; error?: string }>(`/api/intents?limit=50${q}`),
        api.get<{ approvals: ApprovalInfo[]; error?: string }>("/api/approvals?limit=50").catch(() => ({ approvals: [] })),
        api.get<{ messages: ProactiveMessage[] }>("/api/proactive/messages?limit=20").catch(() => ({ messages: [] })),
      ]);
      setIntents(ir.intents || []);
      setApprovals(ar.approvals || []);
      setMessages(mr.messages || []);
      if (ir.error) toast(ir.error, "err");
      try {
        const sr = await api.get<{ kernel?: { heartbeat?: typeof heartbeat } }>("/api/status");
        setHeartbeat(sr.kernel?.heartbeat || null);
      } catch { /* 状态非关键 */ }
    } catch (e: any) { toast(e.message, "err"); }
    setBusy(false);
  }, [status]);

  const decide = async (id: string, approved: boolean) => {
    try {
      const r = await api.post<{ ok: boolean; approval: ApprovalInfo }>(
        `/api/approvals/${encodeURIComponent(id)}/decide`,
        { approved, decided_by: "webui", note: "WebUI 人工裁决" },
      );
      toast(approved
        ? (r.approval.executed ? "已批准并执行" : "已批准但执行失败")
        : "已拒绝");
      refresh();
    } catch (e: any) { toast(e.message, "err"); }
  };
  React.useEffect(() => { refresh(); }, [refresh]);

  const generate = async () => {
    try {
      const r = await api.post<{ intents: IntentInfo[]; executed: boolean }>("/api/intents/generate");
      toast(`已生成 ${r.intents.length} 条提案（未执行）`);
      refresh();
    } catch (e: any) { toast(e.message, "err"); }
  };

  return (
    <SettingsCard title="意图提案" sub="状态 → 提案 → 网关裁决 · 只提案不执行"
      right={
        <div className="flex gap-2">
          <button className="btn btn-secondary" onClick={refresh}><RefreshCw size={14} /> 刷新</button>
          <button className="btn btn-primary" onClick={generate}><Sparkles size={14} /> 生成提案</button>
        </div>
      }>
      {heartbeat && (
        <div className="flex items-center gap-3 mb-4 text-[11px]"
          style={{ color: "var(--nwa-label-caption)" }}>
          <span>心跳 {heartbeat.running ? "运行中" : heartbeat.enabled ? "已启用未运行" : "已关闭"}</span>
          <span>提案间隔 {heartbeat.intent_interval}s</span>
          <span>上次提案 {fmtTime(heartbeat.last_intent_time)}</span>
        </div>
      )}
      {!!approvals.length && (
        <div className="mb-4 settings-card" style={{ padding: 14 }}>
          <p className="text-[13px] font-medium mb-2"
            style={{ color: "var(--nwa-label-primary)" }}>
            待人工确认的 L3 动作（{approvals.length}）
          </p>
          <p className="text-[11px] mb-3" style={{ color: "var(--nwa-label-caption)" }}>
            未批准前不会发送消息；批准与拒绝都会写入审计。
          </p>
          <div className="space-y-2">
            {approvals.map((a) => (
              <div key={a.id} className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs" style={{ color: "var(--nwa-label-secondary)" }}>
                    <Badge tone="red">L{a.risk}</Badge> {a.target} · {a.operation}
                  </p>
                  <p className="text-[11px] mt-1" style={{ color: "var(--nwa-label-primary)" }}>
                    {a.preview}
                  </p>
                  <p className="text-[10.5px] mt-0.5"
                    style={{ color: "var(--nwa-label-caption)" }}>
                    {fmtTime(a.created_at)} · {a.id}
                  </p>
                </div>
                <div className="flex gap-2 shrink-0">
                  <button className="btn btn-secondary text-xs" onClick={() => decide(a.id, false)}>
                    拒绝
                  </button>
                  <button className="btn btn-primary text-xs" onClick={() => decide(a.id, true)}>
                    批准并发送
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      {!!messages.length && (
        <div className="mb-4 settings-card" style={{ padding: 14 }}>
          <p className="text-[13px] font-medium mb-2"
            style={{ color: "var(--nwa-label-primary)" }}>
            已发送的主动消息（最近 {messages.length} 条）
          </p>
          {messages.slice(0, 5).map((m, i) => (
            <div key={`${m.ts}-${i}`} className="flex gap-3 text-[11px] mb-1.5">
              <span className="shrink-0" style={{ color: "var(--nwa-label-caption)" }}>
                {fmtTime(m.ts)}
              </span>
              <span style={{ color: "var(--nwa-label-secondary)" }}>{m.text}</span>
            </div>
          ))}
        </div>
      )}
      <div className="mb-4">
        <SegmentedControl value={status} onChange={setStatus} options={[
          { value: "all", label: "全部" },
          { value: "proposed", label: "待裁决" },
          { value: "allowed", label: "已获准" },
          { value: "needs_confirmation", label: "待确认" },
          { value: "blocked", label: "已拦截" },
        ]} />
      </div>
      {busy ? <div className="flex justify-center py-10"><Spinner /></div> : intents.length ? (
        <div className="space-y-2.5">
          {intents.map((it) => (
            <div key={it.id} className="settings-card" style={{ padding: 14 }}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[13px] font-medium"
                    style={{ color: "var(--nwa-label-primary)" }}>
                    {it.type === "social" ? "沟通意图" : it.type === "explore" ? "探索意图" : it.type}
                  </p>
                  <p className="text-xs mt-1" style={{ color: "var(--nwa-label-secondary)" }}>
                    {it.goal}
                  </p>
                </div>
                <div className="flex gap-1.5 shrink-0">
                  <Badge tone={riskTone(it.risk_estimate)}>{it.risk_name || `L${it.risk_estimate}`}</Badge>
                  <Badge tone={intentTone(it.status)}>{it.status}</Badge>
                </div>
              </div>
              <p className="text-[11px] mt-2" style={{ color: "var(--nwa-label-caption)" }}>
                理由：{it.reason}
              </p>
              <div className="flex flex-wrap gap-1.5 mt-2">
                {(it.required_assets || []).map((r, i) => (
                  <Badge key={`${r.asset_id}-${i}`}>{r.asset_id} · {r.operation}</Badge>
                ))}
                {Object.entries(it.evidence || {}).map(([k, v]) => (
                  <Badge key={k} tone="acc">{k} {typeof v === "number" ? v.toFixed(2) : v}</Badge>
                ))}
              </div>
              {!!it.decisions?.length && (
                <p className="text-[11px] mt-2" style={{ color: "var(--nwa-label-caption)" }}>
                  裁决：{it.decisions.map((d) => String(d.reason || d.decision || d)).join("；")}
                </p>
              )}
              <p className="text-[10.5px] mt-2" style={{ color: "var(--nwa-label-caption)" }}>
                {fmtTime(it.created_at)} · 仅提案，未执行
              </p>
            </div>
          ))}
        </div>
      ) : <EmptyState text="暂无意图提案（心跳会按间隔自动生成）" icon={<Sparkles size={24} />} />}
    </SettingsCard>
  );
};

// ============ 执行审计 ============
const outcomeTone = (outcome: string): BadgeTone =>
  outcome === "success" ? "green" : outcome === "blocked" ? "red"
    : outcome === "failed" || outcome === "error" ? "amber" : "dim";

export const AuditPanel: React.FC = () => {
  const [entries, setEntries] = React.useState<AuditEntry[]>([]);
  const [busy, setBusy] = React.useState(false);
  const [source, setSource] = React.useState("all");

  const refresh = React.useCallback(async () => {
    setBusy(true);
    try {
      const r = await api.get<{ entries: AuditEntry[]; error?: string }>("/api/audit?limit=100");
      setEntries(r.entries || []);
      if (r.error) toast(r.error, "err");
    } catch (e: any) { toast(e.message, "err"); }
    setBusy(false);
  }, []);
  React.useEffect(() => { refresh(); }, [refresh]);

  const rows = entries.filter((e) => source === "all" || e.trigger_source === source);
  return (
    <SettingsCard title="执行审计" sub="所有技能执行尝试（含被拦截的）都留痕"
      right={
        <button className="btn btn-secondary" onClick={refresh}><RefreshCw size={14} /> 刷新</button>
      }>
      <div className="mb-4">
        <SegmentedControl value={source} onChange={setSource} options={[
          { value: "all", label: "全部" },
          { value: "user", label: "用户" },
          { value: "cron", label: "定时任务" },
          { value: "proactive", label: "主动" },
        ]} />
      </div>
      {busy ? <div className="flex justify-center py-10"><Spinner /></div> : rows.length ? (
        <div className="space-y-2">
          {rows.map((e, i) => (
            <div key={`${e.ts}-${i}`} className="settings-card" style={{ padding: 12 }}>
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0 flex flex-wrap items-center gap-1.5">
                  <Badge tone={outcomeTone(e.outcome)}>{e.outcome}</Badge>
                  <Badge>{e.trigger_source}</Badge>
                  <span className="text-[13px] truncate"
                    style={{ color: "var(--nwa-label-primary)" }}>{e.skill}</span>
                </div>
                <span className="text-[11px] shrink-0"
                  style={{ color: "var(--nwa-label-caption)" }}>{fmtTime(e.ts)}</span>
              </div>
              {e.query && (
                <p className="text-[11px] mt-1.5 truncate"
                  style={{ color: "var(--nwa-label-secondary)" }}>查询：{e.query}</p>
              )}
              {e.detail && (
                <p className="text-[11px] mt-1" style={{ color: "var(--nwa-label-caption)" }}>
                  {e.detail}
                </p>
              )}
            </div>
          ))}
        </div>
      ) : <EmptyState text="暂无审计记录" icon={<ScrollText size={24} />} />}
    </SettingsCard>
  );
};
