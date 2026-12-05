/** 聊天主界面（dsh 范式）：标题行 + 消息流（用户淡蓝气泡 / assistant 平铺） + 浮动 composer */
import React from "react";
import { Bot, Cpu, Send } from "lucide-react";
import { api, MessageInfo } from "../api";
import { useApp } from "../store";
import { modelParamText } from "./ModelsPanel";
import { renderMarkdown, StatusDot } from "./ui";

/** 对话台模型选择：auto 交给 Nuwa 自主决策，或指定已注册模型（每次请求独立生效） */
interface ChatModelInfo {
  id: string; provider_id: string; owner: string; capability: string; enabled: boolean;
  metadata?: {
    context_length?: number; max_output_length?: number;
    input_modalities?: string[]; output_modalities?: string[];
  };
}
interface ChatModelsResponse {
  configured: boolean; models: ChatModelInfo[]; auto_mode: boolean;
  current: string; last_used: string;
}
const CHAT_MODEL_KEY = "nuwa_chat_model";

function readSavedModel(): string {
  try { return localStorage.getItem(CHAT_MODEL_KEY) || "auto"; }
  catch { return "auto"; }
}

/** 用户消息：淡蓝气泡 R20 右对齐；assistant：无气泡平铺 */
const MessageRow: React.FC<{ m: MessageInfo; streaming?: boolean }> = ({ m, streaming = false }) => {
  const mine = m.role === "user";
  if (mine) {
    return (
      <div className="flex justify-end animate-fade-up">
        <div className="user-bubble max-w-[75%]">{m.content}</div>
      </div>
    );
  }
  return (
    <div className="animate-fade-up max-w-[780px]">
      <div className="text-[14px] leading-[1.8]" style={{ color: "var(--nwa-label-primary)" }}>
        {m.content
          ? renderMarkdown(m.content)
          : <span className="shimmer-text text-[13px]">女娲思考中…</span>}
        {streaming && m.content && <span className="stream-cursor">▍</span>}
      </div>
      {m.thought && (
        <p className="mt-2 text-xs italic" style={{ color: "var(--nwa-label-caption)" }}>
          💭 {m.thought}
        </p>
      )}
      {m.skill && (
        <div className="tool-card">
          <span className="tool-icon"><Bot size={11} /></span>
          <span>技能 · {m.skill}</span>
        </div>
      )}
    </div>
  );
};

export const ChatPanel: React.FC = () => {
  const current = useApp((s) => s.currentSession);
  const setCurrent = useApp((s) => s.setCurrentSession);
  const refreshStatus = useApp((s) => s.refreshStatus);
  const status = useApp((s) => s.status);

  const [messages, setMessages] = React.useState<MessageInfo[]>([]);
  const [title, setTitle] = React.useState("");
  const [input, setInput] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [live, setLive] = React.useState<MessageInfo | null>(null);
  const abortRef = React.useRef<AbortController | null>(null);
  const scrollRef = React.useRef<HTMLDivElement>(null);
  const llmOk = !!status?.kernel?.llm_available;

  const [models, setModels] = React.useState<ChatModelInfo[]>([]);
  const [modelConfigured, setModelConfigured] = React.useState(false);
  const [selectedModel, setSelectedModel] = React.useState(readSavedModel);
  const [usedModel, setUsedModel] = React.useState("");

  const refreshModels = React.useCallback(async () => {
    try {
      const r = await api.get<ChatModelsResponse>("/api/models");
      setModels((r.models || []).filter((m) => m.enabled));
      setModelConfigured(!!r.configured);
      setUsedModel(r.last_used || "");
      // 保存的选择已失效（模型被删/禁用）时回退到 auto
      if (selectedModel !== "auto" && !(r.models || []).some((m) => m.id === selectedModel && m.enabled)) {
        setSelectedModel("auto");
      }
    } catch { /* 模型目录非关键数据，离线时沿用上次选择 */ }
  }, [selectedModel]);
  React.useEffect(() => { refreshModels(); }, [refreshModels]);

  const changeModel = (value: string) => {
    setSelectedModel(value);
    try { localStorage.setItem(CHAT_MODEL_KEY, value); } catch { /* 忽略 */ }
  };

  const toBottom = () => {
    requestAnimationFrame(() => {
      const el = scrollRef.current;
      if (el) el.scrollTop = el.scrollHeight;
    });
  };

  React.useEffect(() => {
    if (!current) { setMessages([]); setTitle(""); return; }
    api.get<MessageInfo & { messages: MessageInfo[]; title?: string }>(`/api/sessions/${current}`)
      .then((s) => {
        setMessages(s.messages || []);
        setTitle(s.title || "");
        toBottom();
      })
      .catch(() => setMessages([]));
  }, [current]);

  const send = async () => {
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setBusy(true);
    setMessages((ms) => [...ms, { role: "user", content: text }]);
    setLive({ role: "assistant", content: "" });
    toBottom();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let acc = "";
    try {
      await api.chatStream({
        sessionId: current, message: text, signal: ctrl.signal,
        model: selectedModel || "auto",
        onEvent: (type, data) => {
          if (type === "meta") {
            setCurrent(data.session_id);
            if (data.title) setTitle(data.title);
            if (data.model) setUsedModel(data.model);
          } else if (type === "delta") {
            acc += data.text;
            setLive({ role: "assistant", content: acc });
            toBottom();
          } else if (type === "skill_loaded") {
            setLive((l) => l ? { ...l, skill: data.skill } : l);
          } else if (type === "done") {
            setMessages((ms) => [...ms, { role: "assistant", content: data.reply }]);
            if (data.model) setUsedModel(data.model);
            setLive(null); toBottom();
          } else if (type === "error") {
            setMessages((ms) => [...ms, { role: "assistant", content: `⚠️ ${data.message}` }]);
            setLive(null);
          }
        },
      });
    } catch (e: any) {
      if (e.name !== "AbortError") {
        setMessages((ms) => [...ms, { role: "assistant", content: `⚠️ 连接失败: ${e.message}` }]);
        setLive(null);
      }
    }
    setBusy(false);
    refreshStatus();
  };

  React.useEffect(() => () => abortRef.current?.abort(), []);

  const empty = !messages.length && !live;
  const displayTitle = title || (current ? "会话" : "新对话");

  return (
    <div className="flex flex-col h-full min-w-0" style={{ background: "var(--nwa-bg-base)" }}>
      {/* 顶部：当前会话标题 + LLM 状态点（dsh：无传统 header） */}
      <div className="h-12 shrink-0 flex items-center justify-between px-6"
        style={{ borderBottom: "0.5px solid var(--nwa-border-l1)" }}>
        <span className="text-[13px] font-medium truncate max-w-[60%]"
          style={{ color: "var(--nwa-label-secondary)" }}>
          {displayTitle}
        </span>
        <div className="flex items-center gap-2 shrink-0">
          {modelConfigured && (
            <div className="flex items-center gap-1.5" title={
              selectedModel === "auto"
                ? "每次对话由 Nuwa 自主选择模型"
                : `固定调用 ${selectedModel}${usedModel ? ` · 上次实际使用 ${usedModel}` : ""}`
            }>
              <Cpu size={13} style={{ color: "var(--nwa-accent)" }} />
              <select
                className="field text-[11px] py-1 px-2"
                style={{ width: 172, height: 28, cursor: "pointer" }}
                value={selectedModel}
                onChange={(e) => changeModel(e.target.value)}
                disabled={busy}
                aria-label="选择对话模型">
                <option value="auto">auto · 自主选择</option>
                {models.map((m) => (
                  <option key={m.id} value={m.id} title={modelParamText(m) || m.capability}>
                    {m.id}{m.owner === "user" ? " · 用户资产" : ""}
                  </option>
                ))}
              </select>
            </div>
          )}
          <StatusDot ok={llmOk} />
          <span className="text-[11px]" style={{ color: "var(--nwa-label-tertiary)" }}>
            {llmOk ? "LLM 在线" : "LLM 离线"}
          </span>
        </div>
      </div>

      {/* 消息流 */}
      <div ref={scrollRef} className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
        {empty && (
          /* 空会话：居中 Logo + 引导文案（dsh 空白页风格，克制） */
          <div className="flex flex-col items-center justify-center h-full gap-4 text-center">
            <div className="flex items-center justify-center w-14 h-14 rounded-2xl"
              style={{ background: "var(--nwa-accent)" }}>
              <Bot size={26} style={{ color: "var(--nwa-bluish-00)" }} />
            </div>
            <div>
              <h2 className="text-[16px] font-semibold" style={{ color: "var(--nwa-label-primary)" }}>
                与女娲对话
              </h2>
              <p className="text-[13px] mt-1.5 max-w-md" style={{ color: "var(--nwa-label-tertiary)" }}>
                情绪 · 记忆 · 技能已就绪。系统提示携带技能目录，
                回复中的 <code className="chip">&lt;skill&gt;技能名&lt;/skill&gt;</code> 会自动加载技能全文。
              </p>
            </div>
          </div>
        )}
        {messages.map((m, i) => <MessageRow key={i} m={m} />)}
        {live && (
          <MessageRow m={{ role: "assistant", content: live.content, skill: live.skill }} streaming />
        )}
      </div>

      {/* 底部 composer：浮动卡片（elevated R28，focus 时 focus-ring） */}
      <div className="shrink-0 px-6 pb-4 pt-1">
        <div className="floating-card flex items-end gap-2 p-3 max-w-[860px] mx-auto w-full">
          <textarea
            className="flex-1 bg-transparent outline-none resize-none text-[14px] leading-relaxed
              max-h-40 py-1.5 px-1.5 border-0"
            style={{ color: "var(--nwa-label-primary)" }}
            rows={1}
            placeholder="输入消息，Enter 发送，Shift+Enter 换行"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
            }}
          />
          <button
            className="btn btn-primary shrink-0"
            style={{ width: 40, height: 36, padding: 0, borderRadius: "var(--nwa-radius-md)" }}
            disabled={busy || !input.trim()}
            onClick={send}
            title="发送">
            <Send size={16} />
          </button>
        </div>
        <p className="text-[11px] text-center mt-2" style={{ color: "var(--nwa-label-caption)" }}>
          内容由 AI 生成，请注意甄别
        </p>
      </div>
    </div>
  );
};
