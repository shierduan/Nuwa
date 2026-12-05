/** 结构化配置编辑器：分组表单代替裸 YAML；保留高级源码编辑入口 */
import React from "react";
import {
  AlertTriangle, Check, ChevronDown, Code2, Eye, EyeOff, Info,
  RotateCcw, Save, Server, Settings2, Shield,
} from "lucide-react";
import { api } from "../api";
import { SettingsCard, toast } from "./ui";
import { ModelConfigEditor } from "./ModelConfigEditor";

type Config = Record<string, any>;

type Field = {
  key: string;
  label: string;
  type: "text" | "password" | "number" | "bool" | "select";
  hint?: string;
  options?: { value: string; label: string }[];
  sensitive?: boolean;
  restart?: boolean;
  min?: number;
  max?: number;
  step?: number;
};

type Group = {
  id: string;
  title: string;
  sub: string;
  icon: React.ReactNode;
  fields: Field[];
};

const GROUPS: Group[] = [
  {
    id: "llm", title: "大模型", sub: "模型连接与生成参数 · 修改需重启", icon: <Settings2 size={16} />,
    fields: [
      { key: "llm_base_url", label: "API 地址", type: "text", hint: "OpenAI 兼容端点", restart: true },
      { key: "llm_api_key", label: "API 密钥", type: "password", sensitive: true, hint: "也可用 NUWA_LLM_API_KEY 环境变量注入", restart: true },
      { key: "llm_temperature", label: "温度", type: "number", min: 0, max: 2, step: 0.1, restart: true },
      { key: "llm_max_tokens", label: "最大 Token", type: "number", min: 256, step: 256, restart: true },
    ],
  },
  {
    id: "proactive", title: "主动行为", sub: "心跳 · 意图 · 驱动力阈值 · 即时生效", icon: <Server size={16} />,
    fields: [
      { key: "enable_heartbeat", label: "启用心跳", type: "bool", hint: "关闭后不再自动推进生理与意图提案" },
      { key: "intent_interval", label: "意图间隔（秒）", type: "number", min: 5, step: 5, hint: "心跳生成意图提案的周期" },
      { key: "social_hunger_threshold", label: "社交饥饿阈值", type: "number", min: 0, max: 1, step: 0.05 },
      { key: "active_trigger_probability", label: "主动触发概率", type: "number", min: 0, max: 1, step: 0.05 },
      { key: "active_dialogue_cooldown", label: "对话冷却（秒）", type: "number", min: 0, step: 5 },
    ],
  },
  {
    id: "cognitive", title: "认知与记忆", sub: "记忆检索 · 梦境巩固 · 语义场", icon: <Settings2 size={16} />,
    fields: [
      { key: "enable_semantic_field", label: "黎曼语义场", type: "bool", hint: "惊奇门控与语义演化分析" },
      { key: "memory_ttl_days", label: "记忆保留（天）", type: "number", min: 1, step: 1, restart: true },
      { key: "memory_max_retrieval", label: "最大召回条数", type: "number", min: 1, step: 1, restart: true },
      { key: "memory_emotion_weight", label: "情绪权重", type: "number", min: 0, max: 1, step: 0.05, restart: true },
      { key: "dream_interval", label: "梦境间隔（秒）", type: "number", min: 60, step: 60, restart: true },
      { key: "dream_batch_size", label: "梦境批处理量", type: "number", min: 1, step: 100, restart: true },
    ],
  },
  {
    id: "system", title: "系统与服务", sub: "监听地址 · 日志 · 存储路径 · 修改需重启", icon: <Server size={16} />,
    fields: [
      { key: "server.host", label: "监听地址", type: "text", hint: "0.0.0.0 允许外部访问", restart: true },
      { key: "server.port", label: "监听端口", type: "number", min: 1, max: 65535, restart: true },
      { key: "server.auth_token", label: "访问令牌", type: "password", sensitive: true, hint: "公网部署必填；客户端用 X-Auth-Token", restart: true },
      { key: "log_level", label: "日志级别", type: "select", options: [
        { value: "DEBUG", label: "DEBUG" }, { value: "INFO", label: "INFO" },
        { value: "WARNING", label: "WARNING" }, { value: "ERROR", label: "ERROR" },
      ], restart: true },
      { key: "project_name", label: "项目名", type: "text", restart: true },
      { key: "data_dir", label: "数据目录", type: "text", restart: true },
      { key: "enable_debug_mode", label: "调试模式", type: "bool", restart: true },
    ],
  },
  {
    id: "bio", title: "生物节律", sub: "能量恢复与消耗 · 修改需重启", icon: <Settings2 size={16} />,
    fields: [
      { key: "energy_recovery_rate", label: "恢复速率", type: "number", min: 0, step: 0.0001, restart: true },
      { key: "energy_consumption_base", label: "基础消耗", type: "number", min: 0, step: 0.01, restart: true },
      { key: "energy_critical_threshold", label: "临界阈值", type: "number", min: 0, max: 1, step: 0.01, restart: true },
    ],
  },
  {
    id: "cache", title: "缓存与性能", sub: "缓存开关与容量 · 修改需重启", icon: <Settings2 size={16} />,
    fields: [
      { key: "cache_enabled", label: "启用缓存", type: "bool", restart: true },
      { key: "cache_ttl", label: "缓存 TTL（秒）", type: "number", min: 0, step: 30, restart: true },
      { key: "cache_vector_maxsize", label: "向量缓存上限", type: "number", min: 1, step: 100, restart: true },
      { key: "cache_response_maxsize", label: "响应缓存上限", type: "number", min: 1, step: 10, restart: true },
    ],
  },
  {
    id: "channel", title: "消息渠道", sub: "飞书 / 钉钉 / 企微 · 敏感值不回显", icon: <Shield size={16} />,
    fields: [
      { key: "channels.feishu.enabled", label: "启用飞书", type: "bool", restart: true },
      { key: "channels.feishu.appId", label: "飞书 App ID", type: "text", restart: true },
      { key: "channels.feishu.appSecret", label: "飞书 App Secret", type: "password", sensitive: true, restart: true },
      { key: "channels.feishu.domain", label: "域名", type: "select", options: [
        { value: "feishu", label: "飞书（国内）" }, { value: "lark", label: "Lark（国际）" },
      ], restart: true },
    ],
  },
];

function getPath(obj: any, path: string): any {
  return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}
function writePath(obj: any, path: string, value: any): void {
  const keys = path.split(".");
  let cur = obj;
  for (let i = 0; i < keys.length - 1; i++) {
    if (typeof cur[keys[i]] !== "object" || cur[keys[i]] === null) cur[keys[i]] = {};
    cur = cur[keys[i]];
  }
  cur[keys[keys.length - 1]] = value;
}

export const ConfigEditor: React.FC = () => {
  const [config, setConfig] = React.useState<Config>({});
  const [path, setPath] = React.useState("");
  const [dirty, setDirty] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [showSecrets, setShowSecrets] = React.useState(false);
  const [advanced, setAdvanced] = React.useState(false);
  const [yamlText, setYamlText] = React.useState("");
  const [result, setResult] = React.useState<{ applied: string[]; requires_restart: string[] } | null>(null);

  React.useEffect(() => {
    api.get<{ config: Config; path: string }>("/api/config").then((r) => {
      setConfig(r.config || {});
      setPath(r.path || "");
      setYamlText(JSON.stringify(r.config || {}, null, 2));
    }).catch((e) => toast(`读取配置失败: ${e.message}`, "err"));
  }, []);

  const update = (field: Field, value: any) => {
    setConfig((prev) => {
      const next = { ...prev };
      writePath(next, field.key, value);
      return next;
    });
    setDirty(true);
    setResult(null);
  };

  const save = async () => {
    let payload: Config;
    if (advanced) {
      try { payload = JSON.parse(yamlText); }
      catch (e: any) { toast(`JSON 解析失败: ${e.message}`, "err"); return; }
    } else {
      payload = config;
    }
    setSaving(true);
    try {
      const r = await api.put<{ ok: boolean; applied?: string[]; requires_restart?: string[] }>(
        "/api/config", { config: payload });
      setResult({ applied: r.applied || [], requires_restart: r.requires_restart || [] });
      setConfig(payload);
      setDirty(false);
      toast(r.requires_restart?.length
        ? `已保存；${r.requires_restart.length} 项需重启生效`
        : "已保存并生效");
    } catch (e: any) { toast(`保存失败: ${e.message}`, "err"); }
    setSaving(false);
  };

  const reset = () => {
    api.get<{ config: Config }>("/api/config").then((r) => {
      setConfig(r.config || {});
      setYamlText(JSON.stringify(r.config || {}, null, 2));
      setDirty(false);
      setResult(null);
      toast("已还原未保存的修改");
    });
  };

  return (
    <div className="space-y-4">
      {/* 保存栏 */}
      <div className="flex items-center justify-between gap-3 px-4 py-3 rounded-xl"
        style={{ background: "var(--nwa-layer-1)", border: "0.5px solid var(--nwa-border-l2)" }}>
        <div className="flex items-center gap-2 min-w-0">
          <span className="inline-block w-2 h-2 rounded-full shrink-0"
            style={{ background: dirty ? "var(--nwa-amber-500)" : "var(--nwa-green-500)" }} />
          <span className="text-[12px] truncate" style={{ color: "var(--nwa-label-secondary)" }}>
            {dirty ? "有未保存的修改" : "配置已同步"}
          </span>
          <span className="text-[10px] truncate hidden md:inline" style={{ color: "var(--nwa-label-caption)" }}>
            {path}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button className="btn btn-secondary" onClick={reset} disabled={!dirty} title="放弃修改">
            <RotateCcw size={13} /> 还原
          </button>
          <button className="btn btn-secondary" onClick={() => setShowSecrets((v) => !v)} title="显示/隐藏敏感值">
            {showSecrets ? <EyeOff size={13} /> : <Eye size={13} />}
          </button>
          <button className="btn btn-primary" onClick={save} disabled={!dirty || saving} style={{ height: 30, fontSize: 13 }}>
            <Save size={13} /> {saving ? "保存中…" : "保存"}
          </button>
        </div>
      </div>

      {/* 保存结果 */}
      {result && (
        <div className="px-4 py-3 rounded-xl text-[12px] space-y-1"
          style={{ background: "var(--nwa-layer-1)", border: "0.5px solid var(--nwa-border-l2)" }}>
          {result.applied.length > 0 && (
            <div className="flex items-start gap-2" style={{ color: "var(--nwa-green-600)" }}>
              <Check size={14} className="mt-0.5 shrink-0" />
              <span>已生效：{result.applied.join("、")}</span>
            </div>
          )}
          {result.requires_restart.length > 0 && (
            <div className="flex items-start gap-2" style={{ color: "var(--nwa-amber-600)" }}>
              <AlertTriangle size={14} className="mt-0.5 shrink-0" />
              <span>需重启生效：{result.requires_restart.join("、")}</span>
            </div>
          )}
        </div>
      )}

      {/* 多模型注册（结构化编辑） */}
      <ModelConfigEditor config={config} onChange={(next) => { setConfig(next); setDirty(true); setResult(null); }} />

      {/* 分组表单 */}
      {GROUPS.map((g) => (
        <SettingsCard key={g.id} title={g.title} sub={g.sub}
          right={<span style={{ color: "var(--nwa-accent)" }}>{g.icon}</span>}>
          <div className="space-y-3.5">
            {g.fields.map((f) => {
              const val = getPath(config, f.key);
              const inputId = `cfg-${f.key.replace(/\./g, "-")}`;
              return (
                <div key={f.key} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] gap-3 items-start">
                  <div className="pt-1.5 min-w-0">
                    <label htmlFor={inputId} className="text-[12.5px] block"
                      style={{ color: "var(--nwa-label-primary)" }}>
                      {f.label}
                      {f.restart && <span className="ml-1.5 text-[10px]"
                        style={{ color: "var(--nwa-amber-600)" }}>重启</span>}
                    </label>
                    {f.hint && <p className="text-[10.5px] mt-0.5 leading-snug"
                      style={{ color: "var(--nwa-label-caption)" }}>{f.hint}</p>}
                  </div>
                  <div className="min-w-0">
                    {f.type === "bool" ? (
                      <button id={inputId} role="switch" aria-checked={!!val}
                        onClick={() => update(f, !val)}
                        className="relative inline-flex items-center rounded-full transition-colors"
                        style={{ width: 38, height: 21, background: val ? "var(--nwa-accent)" : "var(--nwa-layer-3)" }}>
                        <span className="absolute rounded-full bg-white transition-transform"
                          style={{ width: 15, height: 15, left: 3, transform: val ? "translateX(17px)" : "none" }} />
                      </button>
                    ) : f.type === "select" ? (
                      <select id={inputId} className="field text-[12.5px] w-full"
                        value={val ?? ""} onChange={(e) => update(f, e.target.value)}>
                        {(f.options || []).map((o) => (
                          <option key={o.value} value={o.value}>{o.label}</option>
                        ))}
                      </select>
                    ) : (
                      <input id={inputId} className="field text-[12.5px] w-full"
                        type={f.type === "password" && !showSecrets ? "password" : f.type === "number" ? "number" : "text"}
                        min={f.min} max={f.max} step={f.step}
                        value={val ?? ""}
                        placeholder={f.sensitive && !showSecrets && val ? "••••••••" : ""}
                        onChange={(e) => update(f, f.type === "number"
                          ? (e.target.value === "" ? "" : Number(e.target.value))
                          : e.target.value)} />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </SettingsCard>
      ))}

      {/* 高级：源码编辑 */}
      <SettingsCard title="高级" sub="直接编辑配置源码（JSON 格式），谨慎使用"
        right={<Code2 size={16} style={{ color: "var(--nwa-label-caption)" }} />}>
        <button className="flex items-center gap-1.5 text-[12px] mb-3"
          style={{ color: "var(--nwa-label-secondary)" }}
          onClick={() => setAdvanced((v) => !v)}>
          <ChevronDown size={14} style={{ transform: advanced ? "rotate(180deg)" : "none" }} />
          {advanced ? "收起源码编辑" : "展开源码编辑"}
        </button>
        {advanced && (
          <>
            <textarea className="w-full h-[40vh] code-block p-3 outline-none resize-none border-0"
              style={{ boxShadow: "var(--nwa-focus-ring)" }} spellCheck={false}
              value={yamlText}
              onChange={(e) => { setYamlText(e.target.value); setDirty(true); setResult(null); }} />
            <p className="text-[11px] mt-2 flex items-center gap-1.5"
              style={{ color: "var(--nwa-label-caption)" }}>
              <Info size={12} /> 源码编辑会覆盖上方表单的所有修改；保存时以源码为准
            </p>
          </>
        )}
      </SettingsCard>
    </div>
  );
};
