/** 多模型注册配置编辑器：可视化增删 provider / 模型，指定 owner（agent/user） */
import React from "react";
import { Cpu, Loader2, Plus, RefreshCw, Server, Trash2, Zap } from "lucide-react";
import { api } from "../api";
import { Badge, SettingsCard, toast } from "./ui";

interface Provider {
  id: string; base_url: string; api_key: string; models: string[]; note?: string;
  auto_discover?: boolean; auto_discovered?: boolean;
}
interface DiscoverResponse {
  ok: boolean; models: string[]; count: number; error?: string;
}
interface Model {
  id: string; provider_id: string; owner: "agent" | "user";
  capability: string; cost_hint?: string; enabled: boolean;
}

export const ModelConfigEditor: React.FC<{
  config: Record<string, any>;
  onChange: (next: Record<string, any>) => void;
  showSecrets?: boolean;
}> = ({ config, onChange, showSecrets = false }) => {
  const providers: Provider[] = config.model_providers || [];
  const models: Model[] = config.models || [];
  const autoMode = String(config.llm_model_name || "").toLowerCase() === "auto";

  const setField = (key: string, value: any) => onChange({ ...config, [key]: value });
  const setProviders = (next: Provider[]) => onChange({ ...config, model_providers: next });
  const setModels = (next: Model[]) => onChange({ ...config, models: next });

  const addProvider = () => setProviders([...providers, {
    id: `provider-${providers.length + 1}`, base_url: "", api_key: "", models: [], note: "",
  }]);
  const updateProvider = (i: number, patch: Partial<Provider>) =>
    setProviders(providers.map((p, idx) => idx === i ? { ...p, ...patch } : p));
  const removeProvider = (i: number) => setProviders(providers.filter((_, idx) => idx !== i));

  const addModel = () => setModels([...models, {
    id: "", provider_id: providers[0]?.id || "default", owner: "agent",
    capability: "", cost_hint: "", enabled: true,
  }]);
  const updateModel = (i: number, patch: Partial<Model>) =>
    setModels(models.map((m, idx) => idx === i ? { ...m, ...patch } : m));
  const removeModel = (i: number) => setModels(models.filter((_, idx) => idx !== i));

  const [discovering, setDiscovering] = React.useState<Record<number, boolean>>({});
  const [discoveringAll, setDiscoveringAll] = React.useState(false);

  const sniff = async (p: Provider): Promise<DiscoverResponse> => {
    if (!p.base_url?.trim()) return { ok: false, models: [], count: 0 };
    const r = await api.post<DiscoverResponse>("/api/models/discover", {
      base_url: p.base_url, api_key: p.api_key, provider_id: p.id,
    });
    return r;
  };

  const discoverProvider = async (i: number) => {
    const p = providers[i];
    if (!p.base_url?.trim()) { toast("请先填写 API 地址", "err"); return; }
    setDiscovering((prev) => ({ ...prev, [i]: true }));
    try {
      const r = await sniff(p);
      if (!r.ok || !r.models.length) {
        toast((r as DiscoverResponse).error || "端点未返回模型", "err");
        return;
      }
      updateProvider(i, { models: r.models });
      toast(`嗅探到 ${r.count} 个模型，保存后立即生效`);
    } catch (e: any) { toast(`嗅探失败: ${e.message}`, "err"); }
    finally { setDiscovering((prev) => ({ ...prev, [i]: false })); }
  };

  const discoverAll = async () => {
    if (!providers.length) { toast("请先添加端点", "err"); return; }
    setDiscoveringAll(true);
    try {
      const next = [...providers];
      let total = 0;
      let failed = 0;
      for (let i = 0; i < next.length; i++) {
        if (!next[i].base_url?.trim()) { failed++; continue; }
        try {
          const r = await sniff(next[i]);
          if (r.ok && r.models.length) {
            next[i] = { ...next[i], models: r.models };
            total += r.models.length;
          } else { failed++; }
        } catch { failed++; }
      }
      setProviders(next);
      toast(`嗅探完成：${total} 个模型${failed ? `，${failed} 个端点失败` : ""}`);
    } finally { setDiscoveringAll(false); }
  };

  return (
    <SettingsCard title="模型路由与注册" sub="单模型连接 / 多 API 聚合 · owner 决定归属（agent 自主 / user 需授权）"
      right={<Badge tone={autoMode ? "acc" : "dim"}>{autoMode ? "auto 自主选模型" : "指定模型"}</Badge>}>
      <div className="space-y-5">
        {/* 连接与生成参数：原独立「大模型」分组，已合并至此 */}
        <div>
          <div className="flex items-center gap-1.5 mb-2">
            <Server size={13} style={{ color: "var(--nwa-accent)" }} />
            <span className="section-title">连接与生成参数</span>
            <span className="text-[10px]" style={{ color: "var(--nwa-green-600)" }}>保存后立即生效</span>
          </div>
          <div className="grid grid-cols-2 gap-2.5">
            <div className="col-span-2">
              <label className="block text-[11px] mb-1" style={{ color: "var(--nwa-label-secondary)" }}>
                API 地址（OpenAI 兼容端点）
              </label>
              <input className="field text-[11.5px] w-full" placeholder="https://api.example.com/v1"
                value={config.llm_base_url || ""}
                onChange={(e) => setField("llm_base_url", e.target.value)} />
            </div>
            <div className="col-span-2">
              <label className="block text-[11px] mb-1" style={{ color: "var(--nwa-label-secondary)" }}>
                API 密钥
                <span className="ml-1.5" style={{ color: "var(--nwa-label-caption)" }}>
                  也可用 NUWA_LLM_API_KEY 环境变量注入
                </span>
              </label>
              <input className="field text-[11.5px] w-full" autoComplete="off"
                type={showSecrets ? "text" : "password"}
                placeholder={!showSecrets && config.llm_api_key ? "••••••••" : "留空则使用环境变量"}
                value={config.llm_api_key || ""}
                onChange={(e) => setField("llm_api_key", e.target.value)} />
            </div>
            <div>
              <label className="block text-[11px] mb-1" style={{ color: "var(--nwa-label-secondary)" }}>温度</label>
              <input className="field text-[11.5px] w-full" type="number" min={0} max={2} step={0.1}
                value={config.llm_temperature ?? 0.7}
                onChange={(e) => setField("llm_temperature", e.target.value === "" ? "" : Number(e.target.value))} />
            </div>
            <div>
              <label className="block text-[11px] mb-1" style={{ color: "var(--nwa-label-secondary)" }}>最大 Token</label>
              <input className="field text-[11.5px] w-full" type="number" min={256} step={256}
                value={config.llm_max_tokens ?? 512}
                onChange={(e) => setField("llm_max_tokens", e.target.value === "" ? "" : Number(e.target.value))} />
            </div>
          </div>
        </div>

        {/* 路由模式 */}
        <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] gap-3 items-center">
          <div>
            <label className="text-[12.5px]" style={{ color: "var(--nwa-label-primary)" }}>
              路由模式<span className="ml-1.5 text-[10px]" style={{ color: "var(--nwa-green-600)" }}>立即生效</span>
            </label>
            <p className="text-[10.5px] mt-0.5" style={{ color: "var(--nwa-label-caption)" }}>
              auto = Nuwa 自主选择；具体模型 ID = 固定调用
            </p>
          </div>
          <input className="field text-[12.5px] w-full" value={config.llm_model_name || ""}
            placeholder="auto 或模型 ID"
            onChange={(e) => onChange({ ...config, llm_model_name: e.target.value })} />
        </div>

        {/* Provider 列表 */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <span className="section-title">API 端点（providers）</span>
            <div className="flex items-center gap-1.5">
              <button className="btn btn-secondary" style={{ height: 26, fontSize: 11 }}
                disabled={discoveringAll || !providers.length} onClick={discoverAll}>
                {discoveringAll ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />} 嗅探全部
              </button>
              <button className="btn btn-secondary" style={{ height: 26, fontSize: 11 }} onClick={addProvider}>
                <Plus size={12} /> 添加端点
              </button>
            </div>
          </div>
          {!providers.length ? (
            <p className="text-[11px] py-2" style={{ color: "var(--nwa-label-caption)" }}>
              未配置端点时走单模型模式（使用上方「连接与生成参数」中的 API 地址 / 密钥）
            </p>
          ) : (
            <p className="text-[11px] pb-2" style={{ color: "var(--nwa-label-caption)" }}>
              点击「嗅探」自动拉取 OpenAI 兼容 <code className="code-inline">/models</code> 目录；结果填入表单，保存后立即生效并持久化。
            </p>
          )}
          <div className="space-y-2.5">
            {providers.map((p, i) => (
              <div key={i} className="rounded-lg p-3 space-y-2" style={{ background: "var(--nwa-layer-2)" }}>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <Cpu size={13} className="shrink-0" style={{ color: "var(--nwa-accent)" }} />
                    <span className="text-[12px] font-medium truncate" style={{ color: "var(--nwa-label-primary)" }}>
                      {p.id || `端点 ${i + 1}`}
                    </span>
                    {p.auto_discovered && <Badge tone="acc">已嗅探</Badge>}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button className="btn btn-secondary" style={{ height: 24, fontSize: 10.5 }}
                      disabled={!!discovering[i] || !p.base_url?.trim()}
                      onClick={() => discoverProvider(i)}>
                      {discovering[i] ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />} 嗅探
                    </button>
                    <button className="icon-button" title="删除端点" onClick={() => removeProvider(i)}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <input className="field text-[11.5px]" placeholder="ID（如 kilo）" value={p.id}
                    onChange={(e) => updateProvider(i, { id: e.target.value })} />
                  <input className="field text-[11.5px]" placeholder="备注" value={p.note || ""}
                    onChange={(e) => updateProvider(i, { note: e.target.value })} />
                  <input className="field text-[11.5px] col-span-2" placeholder="Base URL" value={p.base_url}
                    onChange={(e) => updateProvider(i, { base_url: e.target.value })} />
                  <input className="field text-[11.5px] col-span-2" type="password" placeholder="API Key" value={p.api_key}
                    onChange={(e) => updateProvider(i, { api_key: e.target.value })} />
                  <input className="field text-[11.5px] col-span-2" placeholder="模型 ID（逗号分隔，可留空自动嗅探）"
                    value={(p.models || []).join(", ")}
                    onChange={(e) => updateProvider(i, {
                      models: e.target.value.split(",").map((s) => s.trim()).filter(Boolean),
                    })} />
                  <label className="flex items-center gap-2 text-[11px] col-span-2"
                    style={{ color: "var(--nwa-label-secondary)" }}>
                    <input type="checkbox" checked={p.auto_discover !== false}
                      onChange={(e) => updateProvider(i, { auto_discover: e.target.checked })} />
                    启动时自动嗅探（仅在模型列表为空时补全）
                  </label>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* 模型列表 */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <span className="section-title">模型归属（models）</span>
            <button className="btn btn-secondary" style={{ height: 26, fontSize: 11 }} onClick={addModel}>
              <Plus size={12} /> 添加模型
            </button>
          </div>
          {!models.length && (
            <p className="text-[11px] py-2" style={{ color: "var(--nwa-label-caption)" }}>
              未显式声明时，provider 里的模型默认归 agent 自主使用；嗅探到的模型也是 agent 资产
            </p>
          )}
          <div className="space-y-2.5">
            {models.map((m, i) => (
              <div key={i} className="rounded-lg p-3 space-y-2" style={{ background: "var(--nwa-layer-2)" }}>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <Zap size={13} style={{ color: "var(--nwa-accent)" }} />
                    <span className="text-[12px] font-medium truncate" style={{ color: "var(--nwa-label-primary)" }}>
                      {m.id || `模型 ${i + 1}`}
                    </span>
                    <Badge tone={m.owner === "user" ? "amber" : "green"}>
                      {m.owner === "user" ? "user 需授权" : "agent 自主"}
                    </Badge>
                  </div>
                  <button className="icon-button" title="删除模型" onClick={() => removeModel(i)}>
                    <Trash2 size={13} />
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <input className="field text-[11.5px] col-span-2" placeholder="模型 ID" value={m.id}
                    onChange={(e) => updateModel(i, { id: e.target.value })} />
                  <select className="field text-[11.5px]" value={m.provider_id}
                    onChange={(e) => updateModel(i, { provider_id: e.target.value })}>
                    {providers.map((p) => <option key={p.id} value={p.id}>{p.id}</option>)}
                  </select>
                  <select className="field text-[11.5px]" value={m.owner}
                    onChange={(e) => updateModel(i, { owner: e.target.value as "agent" | "user" })}>
                    <option value="agent">agent（Nuwa 资产，自主调用）</option>
                    <option value="user">user（用户资产，需授权）</option>
                  </select>
                  <input className="field text-[11.5px] col-span-2" placeholder="能力描述（auto 决策依据）"
                    value={m.capability} onChange={(e) => updateModel(i, { capability: e.target.value })} />
                  <input className="field text-[11.5px]" placeholder="成本提示（如 免费）"
                    value={m.cost_hint || ""} onChange={(e) => updateModel(i, { cost_hint: e.target.value })} />
                  <label className="flex items-center gap-2 text-[11.5px]"
                    style={{ color: "var(--nwa-label-secondary)" }}>
                    <input type="checkbox" checked={m.enabled}
                      onChange={(e) => updateModel(i, { enabled: e.target.checked })} />
                    启用
                  </label>
                </div>
              </div>
            ))}
          </div>
        </div>

        <p className="text-[10.5px] leading-relaxed" style={{ color: "var(--nwa-label-caption)" }}>
          修改后点击顶部「保存」，模型连接、路由模式与注册清单立即生效；嗅探结果也需保存才会持久化。计费模块暂未接入，调用会记录模型与 token 到审计日志。
        </p>
      </div>
    </SettingsCard>
  );
};
