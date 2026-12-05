/** API 客户端：REST + SSE */

const TOKEN = () => localStorage.getItem("nuwa_token") || "";

async function request<T>(path: string, opts: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", "X-Auth-Token": TOKEN(), ...(opts.headers || {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* noop */ }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json();
}

export const api = {
  get: <T>(p: string) => request<T>(p),
  post: <T>(p: string, body?: unknown) =>
    request<T>(p, { method: "POST", body: body ? JSON.stringify(body) : undefined }),
  put: <T>(p: string, body?: unknown) => request<T>(p, { method: "PUT", body: JSON.stringify(body) }),
  del: <T>(p: string) => request<T>(p, { method: "DELETE" }),

  /** SSE 流式对话 */
  chatStream(
    { sessionId, message, systemInstruction, model, signal, onEvent }: {
      sessionId: string | null;
      message: string;
      systemInstruction?: string | null;
      model?: string | null;
      signal?: AbortSignal;
      onEvent: (type: string, data: any) => void;
    },
  ): Promise<void> {
    return fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Auth-Token": TOKEN() },
      body: JSON.stringify({
        session_id: sessionId, message,
        system_instruction: systemInstruction ?? null,
        model: model || null,
      }),
      signal,
    }).then(async (res) => {
      if (!res.ok || !res.body) throw new Error(`SSE 连接失败 (${res.status})`);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx: number;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const frame = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          let type = "message", data = "";
          for (const line of frame.split("\n")) {
            if (line.startsWith("event: ")) type = line.slice(7).trim();
            else if (line.startsWith("data: ")) data += line.slice(6);
          }
          if (data) { try { onEvent(type, JSON.parse(data)); } catch { /* noop */ } }
        }
      }
    });
  },
};

export interface SessionInfo {
  id: string; title: string; source: string; model: string;
  created_at: number; updated_at: number; message_count: number; total_tokens: number;
}
export interface MessageInfo {
  id?: number; session_id?: string; role: string; content: string;
  thought?: string; skill?: string; tokens?: number; created_at?: number;
}
export interface SkillInfo {
  name: string; description: string; source: string; version?: string; enabled: boolean;
}
/** 资产清单项（/api/assets） */
export interface AssetInfo {
  id: string; name: string; category: "user" | "agent" | "delegated";
  description?: string; risk: number; risk_name: string;
  operations: string[]; resource?: string;
  authorized: boolean; grant?: {
    asset_id: string; operations: string[]; scope: string[];
    expires_at: number | null; granted_at: number; note: string; revoked: boolean;
  } | null;
}
/** 技能执行审计（/api/audit） */
export interface AuditEntry {
  ts: number; trigger_source: string; skill: string;
  query: string; outcome: string; detail: string;
}
/** 已发送的主动消息（/api/proactive/messages） */
export interface ProactiveMessage {
  ts: number; channel: string; text: string;
}
/** L3 人工审批（/api/approvals） */
export interface ApprovalInfo {
  id: string; intent_id: string; intent_type: string;
  target: string; operation: string; preview: string; risk: number;
  created_at: number; status: string;
  decided_at?: number | null; decided_by?: string; decision_note?: string;
  executed_at?: number | null; execution_detail?: string;
  executed?: boolean;
}
/** 意图提案 + 网关裁决（/api/intents） */
export interface IntentInfo {
  id: string; type: string; goal: string; reason: string;
  required_assets: { asset_id: string; operation: string; reason?: string }[];
  risk_estimate: number; risk_name: string;
  evidence: Record<string, number>; created_at: number;
  status: string; decisions: Record<string, unknown>[];
}
export interface StatusData {
  kernel: {
    available: boolean; llm_available: boolean; model: string; base_url: string;
    project: string; uptime_seconds?: number; uptime_hint?: string;
    last_interaction_timestamp?: number;
    heartbeat?: { enabled: boolean; running: boolean; intent_interval: number; last_intent_time: number };
    state: {
      energy: number; system_entropy: number; rapport: number;
      drives: Record<string, number>; emotional_spectrum: Record<string, number>;
    } | null;
  } | null;
  skills: { available: boolean; total: number; enabled: number; sources: Record<string, number> } | null;
  sessions?: { recent?: SessionInfo[] };
}

export function fmtTime(ts?: number): string {
  return ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false }) : "-";
}

export const SRC_LABEL: Record<string, string> = { skill_md: "SKILL.md", dsh_plugin: "dsh 插件", agent_skill: "Python" };
