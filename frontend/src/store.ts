/** 全局状态（zustand） */
import { create } from "zustand";
import { api, StatusData, SkillInfo } from "./api";

export type PanelKey =
  | "chat" | "center" | "status" | "skills" | "sessions"
  | "memory" | "config" | "analytics" | "cron" | "logs"
  | "assets" | "intents" | "audit";

export type Theme = "light" | "dark";

const THEME_STORAGE_KEY = "nuwa_theme";

/** 读取持久化主题，默认浅色（dsh 默认浅色模式） */
function readInitialTheme(): Theme {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch { /* 隐私模式等场景，忽略 */ }
  return "light";
}

/** 将主题写入 html data-theme 并持久化 */
function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem(THEME_STORAGE_KEY, theme); } catch { /* 忽略 */ }
}

const initialTheme = readInitialTheme();
// 模块加载即生效，避免首屏闪烁（main.tsx 同步导入本文件）
applyTheme(initialTheme);

interface AppState {
  panel: PanelKey;
  setPanel: (p: PanelKey) => void;

  /** 管理面板改为模态对话框驱动：null = 全部关闭 */
  activeDialog: PanelKey | null;
  openDialog: (p: PanelKey) => void;
  closeDialog: () => void;

  /** dsh 主题（html data-theme + localStorage 持久化） */
  theme: Theme;
  toggleTheme: () => void;

  currentSession: string | null;
  setCurrentSession: (id: string | null) => void;

  status: StatusData | null;
  skills: SkillInfo[];
  refreshStatus: () => Promise<void>;
}

export const useApp = create<AppState>((set, get) => ({
  panel: "chat",
  setPanel: (p) => set({ panel: p }),

  activeDialog: null,
  openDialog: (p) => set({ activeDialog: p }),
  closeDialog: () => set({ activeDialog: null }),

  theme: initialTheme,
  toggleTheme: () => {
    const next: Theme = get().theme === "dark" ? "light" : "dark";
    applyTheme(next);
    set({ theme: next });
  },

  currentSession: null,
  setCurrentSession: (id) => set({ currentSession: id }),

  status: null,
  skills: [],
  refreshStatus: async () => {
    try {
      const status = await api.get<StatusData>("/api/status");
      set({ status });
      if (status.skills?.available) {
        const r = await api.get<{ skills: SkillInfo[] }>("/api/skills");
        set({ skills: r.skills });
      }
    } catch { /* 非关键数据，静默 */ }
  },
}));
