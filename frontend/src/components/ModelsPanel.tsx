/** 模型注册与聚合调用面板：provider 状态、模型清单、owner、auto 决策结果 */
import React from "react";
import { Cpu, Loader2, RefreshCw, Sparkles, Wifi, WifiOff } from "lucide-react";
import { api } from "../api";
import { Badge, EmptyState, SettingsCard, Spinner, toast } from "./ui";

interface ModelInfo {
  id: string; provider_id: string; owner: string; capability: string;
  cost_hint: string; enabled: boolean;
  metadata?: {
    context_length?: number; max_output_length?: number;
    input_modalities?: string[]; output_modalities?: string[];
    owned_by?: string; businesses?: string[]; created?: number;
  };
}
/** 浏览器可读的模型参数摘要 */
export function modelParamText(m: Pick<ModelInfo, "metadata">): string {
  const md = m.metadata || {};
  const parts: string[] = [];
  if (md.context_length) parts.push(`上下文 ${md.context_length.toLocaleString()}`);
  if (md.max_output_length) parts.push(`输出上限 ${md.max_output_length.toLocaleString()}`);
  if (md.input_modalities?.length) parts.push(`输入 ${md.input_modalities.join("/")}`);
  return parts.join(" · ");
}
interface ProviderInfo {
  id: string; base_url: string; models: string[]; note: string; available: boolean;
  auto_discover?: boolean; auto_discovered?: boolean;
}
interface DiscoverReport {
  ok: boolean; enabled?: boolean; providers: { id: string; count: number; added: number }[];
  added: number; errors?: string[]; error?: string;
}
interface ModelsResponse {
  configured: boolean; models: ModelInfo[]; providers: ProviderInfo[];
  auto_mode: boolean; current: string; last_used: string; error?: string;
}

export const ModelsPanel: React.FC = () => {
  const [data, setData] = React.useState<ModelsResponse | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [discovering, setDiscovering] = React.useState(false);

  const refresh = React.useCallback(async () => {
    setBusy(true);
    try {
      const r = await api.get<ModelsResponse>("/api/models");
      setData(r);
      if (r.error) toast(r.error, "err");
    } catch (e: any) { toast(e.message, "err"); }
    setBusy(false);
  }, []);
  React.useEffect(() => { refresh(); }, [refresh]);

  const discover = async () => {
    setDiscovering(true);
    try {
      const r = await api.post<DiscoverReport>("/api/models/refresh", { force: true });
      if (!r.ok) {
        toast(r.error || r.errors?.join("；") || "嗅探失败", "err");
        return;
      }
      toast(r.added ? `嗅探完成，新增 ${r.added} 个模型` : "嗅探完成，无新增模型");
      await refresh();
    } catch (e: any) { toast(`嗅探失败: ${e.message}`, "err"); }
    finally { setDiscovering(false); }
  };

  if (busy && !data) return <div className="flex justify-center py-16"><Spinner /></div>;

  return (
    <div className="space-y-4">
      <SettingsCard title="模型路由" sub="多 API 聚合 · auto 自主选模型 · 调用经能力网关"
        right={
          <div className="flex items-center gap-1.5">
            <button className="btn btn-secondary" disabled={discovering} onClick={discover}>
              {discovering ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} 嗅探模型
            </button>
            <button className="btn btn-secondary" onClick={refresh}><RefreshCw size={13} /> 刷新</button>
          </div>
        }>
        {!data?.configured ? (
          <div className="py-4 space-y-2">
            <p className="text-[13px]" style={{ color: "var(--nwa-label-primary)" }}>尚未注册模型端点</p>
            <p className="text-xs leading-relaxed" style={{ color: "var(--nwa-label-tertiary)" }}>
              在「配置编辑 → 模型路由与注册」中添加 API 端点并嗅探模型，或手动注册模型 ID；
              路由模式设为 <code className="code-inline">auto</code> 让 Nuwa 自己挑模型。
              未注册任何模型时对话不可用（单模型直连已移除）。
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-3 gap-3">
            <div className="rounded-lg p-3" style={{ background: "var(--nwa-layer-2)" }}>
              <p className="text-[11px]" style={{ color: "var(--nwa-label-caption)" }}>路由模式</p>
              <p className="text-[13px] font-medium mt-1 flex items-center gap-1.5"
                style={{ color: "var(--nwa-label-primary)" }}>
                <Sparkles size={13} style={{ color: "var(--nwa-accent)" }} />
                {data?.auto_mode ? "auto 自主选择" : "指定模型"}
              </p>
            </div>
            <div className="rounded-lg p-3" style={{ background: "var(--nwa-layer-2)" }}>
              <p className="text-[11px]" style={{ color: "var(--nwa-label-caption)" }}>配置模型</p>
              <p className="text-[13px] font-medium mt-1 truncate" style={{ color: "var(--nwa-label-primary)" }}>
                {data?.current}
              </p>
            </div>
            <div className="rounded-lg p-3" style={{ background: "var(--nwa-layer-2)" }}>
              <p className="text-[11px]" style={{ color: "var(--nwa-label-caption)" }}>最近使用</p>
              <p className="text-[13px] font-medium mt-1 truncate" style={{ color: "var(--nwa-label-primary)" }}>
                {data?.last_used || "—"}
              </p>
            </div>
          </div>
        )}
      </SettingsCard>

      {!!data?.providers.length && (
        <SettingsCard title="API 端点" sub="多 provider 聚合，逐个检测可用性">
          <div className="space-y-2.5">
            {data.providers.map((p) => (
              <div key={p.id} className="rounded-lg p-3" style={{ background: "var(--nwa-layer-2)" }}>
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2 min-w-0">
                    <Cpu size={14} style={{ color: "var(--nwa-accent)" }} />
                    <span className="text-[13px] font-medium" style={{ color: "var(--nwa-label-primary)" }}>{p.id}</span>
                    <span className="text-[11px] truncate" style={{ color: "var(--nwa-label-caption)" }}>{p.base_url}</span>
                    {p.auto_discovered && <Badge tone="acc">已嗅探</Badge>}
                  </div>
                  {p.available
                    ? <Badge tone="green"><span className="inline-flex items-center gap-1"><Wifi size={11} /> 可用</span></Badge>
                    : <Badge tone="red"><span className="inline-flex items-center gap-1"><WifiOff size={11} /> 不可用</span></Badge>}
                </div>
                {p.note && <p className="text-[11px] mt-1.5" style={{ color: "var(--nwa-label-tertiary)" }}>{p.note}</p>}
                <p className="text-[10.5px] mt-1" style={{ color: "var(--nwa-label-caption)" }}>
                  模型：{p.models.join("、") || "未声明"}
                </p>
              </div>
            ))}
          </div>
        </SettingsCard>
      )}

      <SettingsCard title="已注册模型" sub="owner=agent 自主调用；owner=user 需明确授权 read/execute">
        {!data?.models.length ? (
          <EmptyState text="尚未注册模型" />
        ) : (
          <div className="space-y-2.5">
            {data.models.map((m) => (
              <div key={m.id} className="rounded-lg p-3" style={{ background: "var(--nwa-layer-2)" }}>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-[13px] font-medium truncate" style={{ color: "var(--nwa-label-primary)" }}>{m.id}</p>
                    <p className="text-[11px] mt-0.5" style={{ color: "var(--nwa-label-caption)" }}>
                      provider={m.provider_id}{m.cost_hint ? ` · ${m.cost_hint}` : ""}
                    </p>
                  </div>
                  <div className="flex gap-1.5 shrink-0">
                    <Badge tone={m.owner === "user" ? "amber" : "green"}>
                      {m.owner === "user" ? "用户资产（需授权）" : "Nuwa 资产（自主）"}
                    </Badge>
                    <Badge tone={m.enabled ? "acc" : "dim"}>{m.enabled ? "启用" : "停用"}</Badge>
                  </div>
                </div>
                {m.capability && (
                  <p className="text-[11px] mt-2" style={{ color: "var(--nwa-label-secondary)" }}>{m.capability}</p>
                )}
                {modelParamText(m) && (
                  <p className="text-[10.5px] mt-1" style={{ color: "var(--nwa-label-caption)" }}>
                    {modelParamText(m)}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
      </SettingsCard>

      <p className="text-[11px] leading-relaxed" style={{ color: "var(--nwa-label-caption)" }}>
        点击「嗅探模型」会从已配置端点拉取 <code className="code-inline">/models</code> 目录及模型参数（上下文/输出上限/模态），本次运行生效，写入配置需到「配置编辑」保存。
        每次调用（含 auto 决策）都经能力网关裁决并写入审计；审计记录选中模型与 token 估计。计费对接模块暂未接入。
      </p>
    </div>
  );
};
