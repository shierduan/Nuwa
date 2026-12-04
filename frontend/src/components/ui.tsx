/** 基础 UI 组件（dsh 设计语言：settings-card / elevated-panel Dialog / 暗底 Toast） */
import React from "react";
import { createPortal } from "react-dom";
import { AlertCircle, CheckCircle2, Loader2, X } from "lucide-react";

/* ============ 设置卡片（R20 + layer-2 + 发丝线 l4） ============ */
export const SettingsCard: React.FC<
  React.HTMLAttributes<HTMLDivElement> & { title?: string; sub?: string; right?: React.ReactNode }
> = ({ title, sub, right, children, className = "", ...rest }) => (
  <div className={`settings-card animate-fade-up ${className}`} {...rest}>
    {(title || right) && (
      <div className="flex items-center justify-between mb-4">
        <div className="min-w-0">
          {title && <h2 className="text-[15px] font-semibold text-[var(--nwa-label-primary)]">{title}</h2>}
          {sub && <p className="text-xs text-[var(--nwa-label-tertiary)] mt-0.5 truncate">{sub}</p>}
        </div>
        {right}
      </div>
    )}
    {children}
  </div>
);

/** 兼容旧导出名 */
export const Card = SettingsCard;

/* ============ chip 徽标 ============ */
export type BadgeTone = "acc" | "green" | "amber" | "red" | "violet" | "dim";
export const Badge: React.FC<{ tone?: BadgeTone; children: React.ReactNode }> = ({ tone = "dim", children }) => {
  const tones: Record<BadgeTone, string> = {
    acc: "chip chip-accent",
    green: "chip",
    amber: "chip",
    red: "chip",
    violet: "chip",
    dim: "chip",
  };
  const fg: Record<BadgeTone, string> = {
    acc: "var(--nwa-accent)",
    green: "var(--nwa-green-500)",
    amber: "var(--nwa-amber-600)",
    red: "var(--nwa-red-600)",
    violet: "var(--nwa-violet-600)",
    dim: "var(--nwa-label-secondary)",
  };
  return <span className={`${tones[tone]}`} style={{ color: fg[tone] }}>{children}</span>;
};

export const Spinner: React.FC<{ className?: string; size?: number }> = ({ className = "", size = 18 }) => (
  <Loader2 className={`animate-spin ${className}`} size={size}
    style={{ color: "var(--nwa-accent)" }} />
);

export const EmptyState: React.FC<{ icon?: React.ReactNode; text: string }> = ({ icon, text }) => (
  <div className="flex flex-col items-center justify-center py-14 gap-3"
    style={{ color: "var(--nwa-label-caption)" }}>
    {icon}
    <p className="text-sm">{text}</p>
  </div>
);

/* ============ 模态对话框（dsh 范式：遮罩不模糊 + elevated-panel R28） ============ */
export const Dialog: React.FC<{
  title: string;
  sub?: string;
  icon?: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}> = ({ title, sub, icon, onClose, children }) => {
  // Esc 关闭
  React.useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  return createPortal(
    <div className="dialog-overlay"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="dialog-panel elevated-panel" role="dialog" aria-modal="true">
        {/* 标题行（发丝线分割） */}
        <header className="flex items-center justify-between gap-3 px-6 py-4 shrink-0"
          style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}>
          <div className="flex items-center gap-2.5 min-w-0">
            {icon && <span style={{ color: "var(--nwa-accent)" }}>{icon}</span>}
            <div className="min-w-0">
              <h1 className="text-[15px] font-semibold truncate"
                style={{ color: "var(--nwa-label-primary)" }}>{title}</h1>
              {sub && <p className="text-xs mt-0.5 truncate"
                style={{ color: "var(--nwa-label-tertiary)" }}>{sub}</p>}
            </div>
          </div>
          <button className="icon-button" onClick={onClose} title="关闭 (Esc)"
            style={{ width: 32, height: 32, borderRadius: "var(--nwa-radius-md)" }}>
            <X size={17} />
          </button>
        </header>
        {/* 内容区滚动 */}
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </div>
    </div>,
    document.body,
  );
};

/* ============ 轻量 toast 通知 ============ */
let toastFn: ((msg: string, tone?: "ok" | "err") => void) | null = null;
export function toast(msg: string, tone: "ok" | "err" = "ok") { toastFn?.(msg, tone); }

export const ToastHost: React.FC = () => {
  const [items, setItems] = React.useState<{ id: number; msg: string; tone: "ok" | "err" }[]>([]);
  React.useEffect(() => {
    toastFn = (msg, tone = "ok") => {
      const id = Date.now() + Math.random();
      setItems((xs) => [...xs, { id, msg, tone }]);
      setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), 2600);
    };
    return () => { toastFn = null; };
  }, []);
  return (
    <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 flex flex-col gap-2 items-center">
      {items.map((t) => (
        <div key={t.id} className="toast">
          {t.tone === "ok"
            ? <CheckCircle2 size={16} style={{ color: "var(--nwa-green-500)" }} />
            : <AlertCircle size={16} style={{ color: "var(--nwa-red-500)" }} />}
          {t.msg}
        </div>
      ))}
    </div>
  );
};

/* ============ 进度条（令牌配色：默认 accent） ============ */
export const Meter: React.FC<{ label: string; value: number; color?: string }> = ({
  label, value, color = "var(--nwa-accent)",
}) => (
  <div className="flex items-center gap-2.5">
    <span className="w-16 shrink-0 text-xs truncate"
      style={{ color: "var(--nwa-label-secondary)" }}>{label}</span>
    <div className="flex-1 h-1.5 rounded-full overflow-hidden"
      style={{ background: "var(--nwa-layer-3)" }}>
      <div className="h-full rounded-full transition-all duration-500"
        style={{ width: `${Math.min(100, Math.max(0, value * 100))}%`, background: color }} />
    </div>
    <span className="w-9 text-right text-[11px] tabular-nums"
      style={{ color: "var(--nwa-label-caption)" }}>{(value * 100).toFixed(0)}%</span>
  </div>
);

/* ============ 状态点 ============ */
export const StatusDot: React.FC<{ ok: boolean; className?: string }> = ({ ok, className = "" }) => (
  <span className={`inline-block w-2 h-2 rounded-full shrink-0 ${ok ? "animate-pulse-soft" : ""} ${className}`}
    style={{ background: ok ? "var(--nwa-green-500)" : "var(--nwa-red-500)" }} />
);

/* ============ 轻量 Markdown 渲染（代码块 / 粗体 / 行内代码 / 列表） ============ */
export function renderMarkdown(text: string): React.ReactNode {
  const blocks = text.split(/```/);
  return blocks.map((block, i) => {
    if (i % 2 === 1) {
      const nl = block.indexOf("\n");
      const lang = nl > -1 ? block.slice(0, nl).trim() : "";
      const code = nl > -1 ? block.slice(nl + 1) : block;
      return (
        <pre key={i} className="my-2 p-3.5 overflow-x-auto code-block">
          {lang && (
            <div className="text-[10px] mb-1.5 uppercase tracking-wider"
              style={{ color: "var(--nwa-label-caption)" }}>{lang}</div>
          )}
          <code className="whitespace-pre">{code}</code>
        </pre>
      );
    }
    const lines = block.split("\n");
    return (
      <React.Fragment key={i}>
        {lines.map((line, j) => {
          const html = line
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
            .replace(/`([^`]+)`/g,
              '<code class="code-inline">$1</code>');
          const isList = /^\s*[-*]\s+/.test(line);
          return isList
            ? (
              <div key={j} className="flex gap-2">
                <span style={{ color: "var(--nwa-accent)" }}>•</span>
                <span dangerouslySetInnerHTML={{ __html: html.replace(/^\s*[-*]\s+/, "") }} />
              </div>
            )
            : <p key={j} dangerouslySetInnerHTML={{ __html: html || "&nbsp;" }} />;
        })}
      </React.Fragment>
    );
  });
}
