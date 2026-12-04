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
    { sessionId, message, systemInstruction, signal, onEvent }: {
      sessionId: string | null;
      message: string;
      systemInstruction?: string | null;
      signal?: AbortSignal;
      onEvent: (type: string, data: any) => void;
    },
  ): Promise<void> {
    return fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Auth-Token": TOKEN() },
      body: JSON.stringify({ session_id: sessionId, message, system_instruction: systemInstruction ?? null }),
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
export interface StatusData {
  kernel: {
    available: boolean; llm_available: boolean; model: string; base_url: string;
    project: string; uptime_seconds?: number; uptime_hint?: string;
    last_interaction_timestamp?: number; state: {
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
