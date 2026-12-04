/**
 * MemoryGraph — 「娜迦式」可视化记忆图谱（Canvas 2D 自写力导向，零新依赖）
 *
 * 物理模型：Fruchterman-Reingold 简化版
 *   - 节点间斥力  ∝ k² / d
 *   - 相邻边引力  ∝ d² / k（按 weight 加权）
 *   - 向心力      轻微拉向画布中心，避免孤立簇飞散
 *   - 温度线性冷却：每帧位移上限随迭代次数衰减，~340 帧后趋于稳定并停止渲染
 *
 * 只做只读渲染 + 线性命中检测（节点数量少，无需空间网格）。
 * 组件卸载时取消 requestAnimationFrame 与全部监听。
 */
import React, { useEffect, useRef, useState } from "react";
import { Clock, Database, GitBranch, RefreshCw, RotateCcw, Search, X } from "lucide-react";
import { api, fmtTime } from "../api";
import { Badge, Spinner, toast } from "./ui";

/* ============ 契约类型 ============ */
export interface GraphNode {
  id: string;
  text: string;
  importance: number;
  memory_type: string;
  emotions: Record<string, number>;
  timestamp: number;
  access_count: number;
  community: number;
}
export interface GraphEdge {
  source: string;
  target: string;
  weight: number;
  relation_type: string;
}
export interface Community {
  id: number;
  size: number;
  label: string;
}
export interface GraphStats {
  nodes: number;
  edges: number;
  communities: number;
}
interface GraphResponse {
  available: boolean;
  reason?: string;
  nodes?: GraphNode[];
  edges?: GraphEdge[];
  communities?: Community[];
  stats?: GraphStats;
}
interface TrajectoryEvent {
  timestamp: number;
  event: string;
  text: string;
}
interface TrajectoryResponse {
  trajectory: TrajectoryEvent[];
}

/* ============ 内部模拟结构 ============ */
interface SimNode extends GraphNode {
  x: number;
  y: number;
  dx: number;
  dy: number;
  r: number;
  pinned: boolean;
  dragging: boolean;
}
interface SimEdge {
  a: SimNode;
  b: SimNode;
  weight: number;
  relation_type: string;
}

/* ============ 与 dsh 令牌一致的画布色板（Canvas 不解析 CSS 变量，故用同值十六进制） ============ */
// deepseek 蓝系 / 薄荷 / 琥珀 / 紫 / 珊瑚
const COMMUNITY_COLORS = [
  "#4176E6", // --nwa-ds-500
  "#22C55E", // --nwa-green-500
  "#F59E0B", // --nwa-amber-500
  "#7C3AED", // --nwa-violet-600
  "#EF4444", // --nwa-red-500
  "#4D93F8", // --nwa-blue-450
  "#A78BFA", // --nwa-violet-400
  "#DD8629", // --nwa-amber-600
];
const FONT = '-apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';

const clamp01 = (v: number) => Math.max(0, Math.min(1, v));

/** 时间新旧 → 透明度（>30 天明显变淡） */
function timeAlpha(ts: number, nowSec: number): number {
  if (!ts) return 1;
  const days = (nowSec - ts) / 86400;
  if (days <= 7) return 1;
  if (days >= 30) return 0.4;
  return 1 - ((days - 7) / 23) * 0.6;
}

/** 圆角矩形路径（避免依赖 ctx.roundRect 的 lib 版本差异） */
function roundRectPath(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

function deriveCommunities(nodes: SimNode[]): Community[] {
  const m = new Map<number, number>();
  for (const n of nodes) m.set(n.community, (m.get(n.community) || 0) + 1);
  return [...m.entries()].sort((a, b) => a[0] - b[0]).map(([id, size]) => ({
    id,
    size,
    label: `记忆簇 ${id}`,
  }));
}

/* ============ 主组件 ============ */
export const MemoryGraph: React.FC = () => {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  /* ---- 模拟状态（用 ref，避免高频更新触发重渲染） ---- */
  const nodesRef = useRef<SimNode[]>([]);
  const edgesRef = useRef<SimEdge[]>([]);
  const viewRef = useRef({ scale: 1, tx: 0, ty: 0 });
  const simRef = useRef({ iter: 0, total: 340, running: false, w: 0, h: 0 });
  const hoverRef = useRef<string | null>(null);
  const dragRef = useRef<{ id: string; moved: boolean; sx: number; sy: number } | null>(null);
  const panRef = useRef<{ sx: number; sy: number; tx: number; ty: number } | null>(null);
  const needsDrawRef = useRef(true);
  const rafRef = useRef<number | null>(null);
  const hasLayoutRef = useRef(false);

  /* ---- UI 状态 ---- */
  const [loading, setLoading] = useState(true);
  const [available, setAvailable] = useState(true);
  const [reason, setReason] = useState<string | undefined>(undefined);
  const [communities, setCommunities] = useState<Community[]>([]);
  const [stats, setStats] = useState<GraphStats | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [search, setSearch] = useState("");
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const hiddenRef = useRef<Set<number>>(hidden);
  hiddenRef.current = hidden;
  const [traj, setTraj] = useState<TrajectoryEvent[] | null>(null);
  const [trajBusy, setTrajBusy] = useState(false);

  /* ============ 布局 & 物理 ============ */
  const resetLayout = () => {
    const sim = simRef.current;
    const nodes = nodesRef.current;
    if (!sim.w || !sim.h || !nodes.length) return;
    const cx = sim.w / 2;
    const cy = sim.h / 2;
    const R = Math.min(sim.w, sim.h) * 0.32;
    nodes.forEach((nd, i) => {
      const ang = (Math.PI * 2 * i) / nodes.length + Math.random() * 0.6;
      const rad = R * (0.3 + Math.random() * 0.7);
      nd.x = cx + Math.cos(ang) * rad;
      nd.y = cy + Math.sin(ang) * rad;
      nd.dx = 0;
      nd.dy = 0;
      nd.pinned = false;
      nd.dragging = false;
    });
    sim.iter = 0;
    sim.running = true;
    viewRef.current = { scale: 1, tx: 0, ty: 0 };
    needsDrawRef.current = true;
  };

  const maybeInitLayout = () => {
    const sim = simRef.current;
    if (sim.w > 0 && sim.h > 0 && nodesRef.current.length > 0 && !hasLayoutRef.current) {
      hasLayoutRef.current = true;
      resetLayout();
    }
  };

  /** 单帧物理迭代 */
  const step = () => {
    const sim = simRef.current;
    const nodes = nodesRef.current;
    const edges = edgesRef.current;
    const n = nodes.length;
    if (!n) {
      sim.running = false;
      return;
    }
    sim.iter += 1;
    const progress = Math.min(1, sim.iter / sim.total);
    const k = Math.sqrt((sim.w * sim.h) / Math.max(n, 1)) * 0.55;
    const temp = Math.max(sim.w, sim.h) * 0.09 * (1 - progress) + 0.5; // 线性冷却

    for (const nd of nodes) {
      nd.dx = 0;
      nd.dy = 0;
    }

    // 斥力（库仑式，O(n²)）
    for (let i = 0; i < n; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < n; j++) {
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) {
          d2 = 1;
          dx = Math.random() - 0.5;
          dy = Math.random() - 0.5;
        }
        const d = Math.sqrt(d2);
        const f = (k * k) / d;
        const ux = dx / d;
        const uy = dy / d;
        a.dx += ux * f;
        a.dy += uy * f;
        b.dx -= ux * f;
        b.dy -= uy * f;
      }
    }

    // 边弹簧（胡克式，weight 加权）
    for (const e of edges) {
      const a = e.a;
      const b = e.b;
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = ((d * d) / k) * (0.5 + clamp01(e.weight) * 0.5);
      const ux = dx / d;
      const uy = dy / d;
      a.dx -= ux * f;
      a.dy -= uy * f;
      b.dx += ux * f;
      b.dy += uy * f;
    }

    // 向心力
    const cx = sim.w / 2;
    const cy = sim.h / 2;
    for (const nd of nodes) {
      nd.dx += (cx - nd.x) * 0.03;
      nd.dy += (cy - nd.y) * 0.03;
    }

    // 温度限制位移 + 边界约束
    for (const nd of nodes) {
      if (nd.pinned || nd.dragging) continue;
      const d = Math.sqrt(nd.dx * nd.dx + nd.dy * nd.dy) || 1;
      const stepLen = Math.min(d, temp);
      nd.x += (nd.dx / d) * stepLen;
      nd.y += (nd.dy / d) * stepLen;
      const m = 10;
      if (nd.x < m) nd.x = m;
      if (nd.x > sim.w - m) nd.x = sim.w - m;
      if (nd.y < m) nd.y = m;
      if (nd.y > sim.h - m) nd.y = sim.h - m;
    }

    if (sim.iter >= sim.total) sim.running = false;
  };

  /* ============ 绘制 ============ */
  const draw = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const sim = simRef.current;
    const w = sim.w;
    const h = sim.h;
    if (!w || !h) return;

    const dpr = window.devicePixelRatio || 1;
    const pw = Math.round(w * dpr);
    const ph = Math.round(h * dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const { scale, tx, ty } = viewRef.current;
    const accentRGB = isDark ? "122,170,255" : "65,118,230";
    const strokeRGB = isDark ? "255,255,255" : "0,0,0";
    const strokeA = isDark ? 0.22 : 0.16;
    const edgeRGB = isDark ? "255,255,255" : "0,0,0";
    const edgeA0 = isDark ? 0.16 : 0.12;

    ctx.save();
    ctx.translate(tx, ty);
    ctx.scale(scale, scale);

    const nodes = nodesRef.current;
    const edges = edgesRef.current;
    const hover = hoverRef.current;
    const q = search.trim().toLowerCase();
    const hiddenSet = hidden;
    const nowSec = Date.now() / 1000;

    /* ---- 边 ---- */
    for (const e of edges) {
      if (hiddenSet.has(e.a.community) || hiddenSet.has(e.b.community)) continue;
      const incident = !!hover && (e.a.id === hover || e.b.id === hover);
      let alpha = edgeA0 + clamp01(e.weight) * 0.16;
      let rgb = edgeRGB;
      let lw = 0.5 + clamp01(e.weight) * 1.0;
      if (q) {
        const am = e.a.text.toLowerCase().includes(q);
        const bm = e.b.text.toLowerCase().includes(q);
        if (!am && !bm) alpha *= 0.08;
      }
      if (hover) {
        if (incident) {
          alpha = 0.9;
          rgb = accentRGB;
          lw += 0.6;
        } else {
          alpha *= 0.06;
        }
      }
      ctx.beginPath();
      ctx.moveTo(e.a.x, e.a.y);
      ctx.lineTo(e.b.x, e.b.y);
      ctx.lineWidth = lw / scale;
      ctx.strokeStyle = `rgba(${rgb},${alpha})`;
      ctx.stroke();
    }

    /* ---- 节点 ---- */
    for (const nd of nodes) {
      if (hiddenSet.has(nd.community)) continue;
      const isHover = nd.id === hover;
      const isMatch = !q || nd.text.toLowerCase().includes(q);
      let alpha = timeAlpha(nd.timestamp, nowSec);
      if (q && !isMatch) alpha *= 0.1;
      const r = nd.r * (isHover ? 1.25 : 1);
      const color = COMMUNITY_COLORS[((nd.community % COMMUNITY_COLORS.length) + COMMUNITY_COLORS.length) % COMMUNITY_COLORS.length];

      ctx.globalAlpha = alpha;
      ctx.beginPath();
      ctx.arc(nd.x, nd.y, r, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();

      // 描边 0.5px（屏幕恒定）；命中/悬停时用 accent 加粗高亮
      const emphasized = isHover || (!!q && isMatch);
      ctx.lineWidth = (emphasized ? 1.5 : 0.5) / scale;
      ctx.strokeStyle = emphasized ? `rgba(${accentRGB},0.95)` : `rgba(${strokeRGB},${strokeA})`;
      ctx.stroke();

      // 固定标记（虚线环）
      if (nd.pinned) {
        ctx.globalAlpha = 1;
        ctx.beginPath();
        ctx.arc(nd.x, nd.y, nd.r + 4 / scale, 0, Math.PI * 2);
        ctx.setLineDash([3 / scale, 3 / scale]);
        ctx.lineWidth = 1 / scale;
        ctx.strokeStyle = `rgba(${accentRGB},0.8)`;
        ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.globalAlpha = 1;
    }

    /* ---- hover 文本标签 ---- */
    if (hover) {
      const nd = nodes.find((x) => x.id === hover);
      if (nd) {
        const fs = 12 / scale;
        ctx.font = `${fs}px ${FONT}`;
        const label = nd.text.length > 28 ? nd.text.slice(0, 28) + "…" : nd.text;
        const tw = ctx.measureText(label).width;
        const padX = 6 / scale;
        const padY = 4 / scale;
        const bw = tw + padX * 2;
        const bh = fs + padY * 2;
        const bx = nd.x - bw / 2;
        const by = nd.y - nd.r - 10 / scale - bh;

        ctx.globalAlpha = 1;
        roundRectPath(ctx, bx, by, bw, bh, 6 / scale);
        ctx.fillStyle = isDark ? "rgba(44,44,46,0.96)" : "rgba(255,255,255,0.98)";
        ctx.fill();
        ctx.lineWidth = 0.5 / scale;
        ctx.strokeStyle = isDark ? "rgba(255,255,255,0.16)" : "rgba(0,0,0,0.12)";
        ctx.stroke();

        ctx.fillStyle = isDark ? "rgb(245,246,247)" : "rgb(15,17,21)";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(label, nd.x, by + bh / 2);
      }
    }

    ctx.restore();
  };

  /* 每帧通过 ref 调用最新闭包 */
  const renderRef = useRef(draw);
  const stepRef = useRef(step);
  renderRef.current = draw;
  stepRef.current = step;

  /* ============ 尺寸测量 ============ */
  const updateSize = () => {
    const el = wrapRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const sim = simRef.current;
    sim.w = Math.max(1, Math.round(rect.width));
    sim.h = Math.max(1, Math.round(rect.height));
    maybeInitLayout();
    needsDrawRef.current = true;
  };

  /* ============ 数据加载 ============ */
  const load = async () => {
    setLoading(true);
    setAvailable(true);
    setReason(undefined);
    setSelected(null);
    setTraj(null);
    try {
      const r = await api.get<GraphResponse>("/api/memory/graph?limit=300");
      if (!r.available) {
        nodesRef.current = [];
        edgesRef.current = [];
        hasLayoutRef.current = false;
        setCommunities([]);
        setStats(null);
        setAvailable(false);
        setReason(r.reason || "后端未提供图谱数据");
        needsDrawRef.current = true;
        return;
      }
      const rawNodes = r.nodes || [];
      const rawEdges = r.edges || [];
      const simNodes: SimNode[] = rawNodes.map((n) => ({
        id: n.id,
        text: n.text || "",
        importance: Number(n.importance) || 0,
        memory_type: n.memory_type || "raw",
        emotions: n.emotions || {},
        timestamp: Number(n.timestamp) || 0,
        access_count: Number(n.access_count) || 0,
        community: Number(n.community) || 0,
        x: 0,
        y: 0,
        dx: 0,
        dy: 0,
        r: 6 + clamp01(Number(n.importance) || 0) * 16,
        pinned: false,
        dragging: false,
      }));
      const byId = new Map(simNodes.map((n) => [n.id, n]));
      const simEdges: SimEdge[] = [];
      for (const e of rawEdges) {
        const a = byId.get(e.source);
        const b = byId.get(e.target);
        if (!a || !b || a === b) continue;
        simEdges.push({
          a,
          b,
          weight: Number(e.weight) || 0.5,
          relation_type: e.relation_type || "similarity",
        });
      }
      nodesRef.current = simNodes;
      edgesRef.current = simEdges;
      setCommunities(r.communities && r.communities.length ? r.communities : deriveCommunities(simNodes));
      setStats(
        r.stats || {
          nodes: simNodes.length,
          edges: simEdges.length,
          communities: (r.communities || []).length,
        },
      );
      hasLayoutRef.current = false;
      maybeInitLayout();
      needsDrawRef.current = true;
    } catch (e: any) {
      setAvailable(false);
      setReason(e?.message || "加载记忆图失败");
    } finally {
      setLoading(false);
    }
  };

  /* ============ 生命周期：RAF 循环 + 事件绑定 ============ */
  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;

    const ro = new ResizeObserver(() => updateSize());
    ro.observe(wrap);
    updateSize();

    // 常驻 RAF：仅在运行模拟或标记脏时绘制，其余帧空转（近零开销）
    const frame = () => {
      rafRef.current = requestAnimationFrame(frame);
      if (simRef.current.running) stepRef.current();
      if (simRef.current.running || needsDrawRef.current) {
        renderRef.current();
        needsDrawRef.current = false;
      }
    };
    rafRef.current = requestAnimationFrame(frame);

    /* ---- 命中检测 ---- */
    const hitTest = (clientX: number, clientY: number): SimNode | null => {
      const rect = canvas.getBoundingClientRect();
      const sx = clientX - rect.left;
      const sy = clientY - rect.top;
      const { scale, tx, ty } = viewRef.current;
      const wx = (sx - tx) / scale;
      const wy = (sy - ty) / scale;
      let best: SimNode | null = null;
      let bestD = Infinity;
      for (const n of nodesRef.current) {
        if (hiddenRef.current.has(n.community)) continue;
        const dx = n.x - wx;
        const dy = n.y - wy;
        const d = Math.sqrt(dx * dx + dy * dy);
        if (d <= n.r + 4 / scale && d < bestD) {
          best = n;
          bestD = d;
        }
      }
      return best;
    };

    const onDown = (e: MouseEvent) => {
      if (e.button !== 0) return;
      const hit = hitTest(e.clientX, e.clientY);
      if (hit) {
        dragRef.current = { id: hit.id, moved: false, sx: e.clientX, sy: e.clientY };
        hit.dragging = true;
        canvas.style.cursor = "grabbing";
        // 拖动时唤醒模拟让邻居跟随重排
        const sim = simRef.current;
        if (!sim.running) {
          sim.iter = Math.min(sim.iter, Math.floor(sim.total * 0.4));
          sim.running = true;
        }
      } else {
        panRef.current = { sx: e.clientX, sy: e.clientY, tx: viewRef.current.tx, ty: viewRef.current.ty };
        canvas.style.cursor = "grabbing";
      }
    };

    const onMoveWin = (e: MouseEvent) => {
      const drag = dragRef.current;
      if (drag) {
        const nd = nodesRef.current.find((n) => n.id === drag.id);
        if (nd) {
          const rect = canvas.getBoundingClientRect();
          const { scale, tx, ty } = viewRef.current;
          nd.x = (e.clientX - rect.left - tx) / scale;
          nd.y = (e.clientY - rect.top - ty) / scale;
        }
        if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 4) drag.moved = true;
        needsDrawRef.current = true;
        return;
      }
      const pan = panRef.current;
      if (pan) {
        viewRef.current.tx = pan.tx + (e.clientX - pan.sx);
        viewRef.current.ty = pan.ty + (e.clientY - pan.sy);
        needsDrawRef.current = true;
        return;
      }
      // hover 检测（仅当指针位于画布内）
      const rect = canvas.getBoundingClientRect();
      const inside =
        e.clientX >= rect.left && e.clientX <= rect.right && e.clientY >= rect.top && e.clientY <= rect.bottom;
      const hit = inside ? hitTest(e.clientX, e.clientY) : null;
      const id = hit ? hit.id : null;
      if (id !== hoverRef.current) {
        hoverRef.current = id;
        needsDrawRef.current = true;
        canvas.style.cursor = hit ? "pointer" : "grab";
      }
    };

    const onUp = (e: MouseEvent) => {
      const drag = dragRef.current;
      if (drag) {
        const nd = nodesRef.current.find((n) => n.id === drag.id);
        if (nd) nd.dragging = false;
        if (!drag.moved && nd) {
          setSelected(nd);
          setTraj(null);
        }
        dragRef.current = null;
      }
      panRef.current = null;
      canvas.style.cursor = hoverRef.current ? "pointer" : "grab";
      needsDrawRef.current = true;
      // 保留 e 参数避免未使用告警
      void e;
    };

    const onLeave = () => {
      if (hoverRef.current !== null) {
        hoverRef.current = null;
        needsDrawRef.current = true;
      }
    };

    const onDbl = (e: MouseEvent) => {
      const hit = hitTest(e.clientX, e.clientY);
      if (hit) {
        hit.pinned = !hit.pinned;
        needsDrawRef.current = true;
      }
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const sx = e.clientX - rect.left;
      const sy = e.clientY - rect.top;
      const view = viewRef.current;
      const wx = (sx - view.tx) / view.scale;
      const wy = (sy - view.ty) / view.scale;
      let ns = view.scale * Math.exp(-e.deltaY * 0.0012);
      ns = Math.max(0.3, Math.min(3, ns));
      view.scale = ns;
      view.tx = sx - wx * ns;
      view.ty = sy - wy * ns;
      needsDrawRef.current = true;
    };

    canvas.addEventListener("mousedown", onDown);
    canvas.addEventListener("mouseleave", onLeave);
    canvas.addEventListener("dblclick", onDbl);
    canvas.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("mousemove", onMoveWin);
    window.addEventListener("mouseup", onUp);

    return () => {
      if (rafRef.current != null) cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
      ro.disconnect();
      canvas.removeEventListener("mousedown", onDown);
      canvas.removeEventListener("mouseleave", onLeave);
      canvas.removeEventListener("dblclick", onDbl);
      canvas.removeEventListener("wheel", onWheel);
      window.removeEventListener("mousemove", onMoveWin);
      window.removeEventListener("mouseup", onUp);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* 首次挂载拉取数据 */
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* 搜索 / 过滤 / 选择变化时请求重绘 */
  useEffect(() => {
    needsDrawRef.current = true;
  }, [search, hidden, selected]);

  /* ============ 交互动作 ============ */
  const toggleCommunity = (id: number) => {
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const relayout = () => {
    hasLayoutRef.current = true;
    resetLayout();
  };

  const loadTraj = async () => {
    if (!selected) return;
    setTrajBusy(true);
    try {
      const r = await api.get<TrajectoryResponse>(
        `/api/memory/${encodeURIComponent(selected.id)}/trajectory`,
      );
      setTraj(r.trajectory || []);
    } catch (e: any) {
      toast(e?.message || "加载轨迹失败", "err");
      setTraj([]);
    } finally {
      setTrajBusy(false);
    }
  };

  const emotions = selected
    ? Object.entries(selected.emotions || {})
        .filter(([, v]) => Number(v) > 0)
        .sort((a, b) => Number(b[1]) - Number(a[1]))
        .slice(0, 6)
    : [];

  const isEmpty = !loading && (!available || (stats ? stats.nodes === 0 : true));

  /* ============ 渲染 ============ */
  return (
    <div className="flex flex-col h-full gap-2">
      {/* ===== 顶部工具条 ===== */}
      <div className="flex items-center gap-2 flex-wrap shrink-0">
        <div className="relative shrink-0" style={{ width: 180 }}>
          <Search
            size={14}
            className="absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
            style={{ color: "var(--nwa-label-caption)" }}
          />
          <input
            className="field"
            style={{ paddingLeft: 30, height: 32, fontSize: 13 }}
            placeholder="搜索记忆…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        {/* 社区图例（可点击过滤） */}
        <div className="flex items-center gap-1.5 flex-wrap flex-1 min-w-0">
          {communities.map((c) => {
            const off = hidden.has(c.id);
            return (
              <button
                key={c.id}
                className="chip"
                onClick={() => toggleCommunity(c.id)}
                title={`${c.label} · ${c.size} 节点`}
                style={{
                  cursor: "pointer",
                  opacity: off ? 0.4 : 1,
                  textDecoration: off ? "line-through" : "none",
                }}
              >
                <span
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: 99,
                    background: COMMUNITY_COLORS[((c.id % COMMUNITY_COLORS.length) + COMMUNITY_COLORS.length) % COMMUNITY_COLORS.length],
                  }}
                />
                {c.label}
              </button>
            );
          })}
        </div>

        {stats && (
          <span className="chip shrink-0 tabular-nums">
            {stats.nodes} 节点 · {stats.edges} 边 · {stats.communities} 簇
          </span>
        )}
        <button className="icon-button shrink-0" title="重新布局" onClick={relayout}>
          <RotateCcw size={15} />
        </button>
        <button
          className="icon-button shrink-0"
          title="刷新"
          onClick={load}
          disabled={loading}
        >
          <RefreshCw size={15} className={loading ? "animate-spin" : ""} />
        </button>
      </div>

      {/* ===== 画布区 ===== */}
      <div
        ref={wrapRef}
        className="relative flex-1 min-h-0 overflow-hidden"
        style={{
          background: "var(--nwa-layer-2)",
          border: "0.5px solid var(--nwa-border-l4)",
          borderRadius: "var(--nwa-radius-lg)",
        }}
      >
        <canvas ref={canvasRef} className="absolute inset-0 w-full h-full block" style={{ cursor: "grab" }} />

        {loading && (
          <div
            className="absolute inset-0 flex items-center justify-center"
            style={{ background: "var(--nwa-layer-2)" }}
          >
            <Spinner />
          </div>
        )}

        {isEmpty && (
          <div
            className="absolute inset-0 flex flex-col items-center justify-center gap-3 px-8 text-center"
            style={{ background: "var(--nwa-layer-2)" }}
          >
            <Database size={28} style={{ color: "var(--nwa-label-caption)" }} />
            <p className="text-sm" style={{ color: "var(--nwa-label-secondary)" }}>
              暂无记忆图数据
            </p>
            {reason && (
              <p className="text-xs" style={{ color: "var(--nwa-label-caption)" }}>
                {reason}
              </p>
            )}
          </div>
        )}

        {/* 操作提示 */}
        {!loading && !isEmpty && (
          <div
            className="absolute left-3 bottom-3 chip pointer-events-none select-none"
            style={{ opacity: 0.85 }}
          >
            拖拽平移 · 滚轮缩放 · 双击固定
          </div>
        )}

        {/* ===== 节点详情卡 ===== */}
        {selected && (
          <div
            className="absolute top-3 right-3 flex flex-col floating-card"
            style={{ width: 300, maxHeight: "calc(100% - 24px)", borderRadius: "var(--nwa-radius-lg)", zIndex: 5 }}
          >
            <div
              className="flex items-start justify-between gap-2 px-4 pt-3 pb-2 shrink-0"
              style={{ borderBottom: "0.5px solid var(--nwa-border-l2)" }}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <Badge tone="acc">{selected.memory_type || "memory"}</Badge>
                  <span className="text-[11px]" style={{ color: "var(--nwa-label-caption)" }}>
                    重要度 {Number(selected.importance || 0).toFixed(2)}
                  </span>
                </div>
                <p className="text-[11px] mt-1 tabular-nums" style={{ color: "var(--nwa-label-caption)" }}>
                  {fmtTime(selected.timestamp)}
                </p>
              </div>
              <button
                className="icon-button shrink-0"
                style={{ width: 26, height: 26 }}
                onClick={() => setSelected(null)}
                title="关闭"
              >
                <X size={14} />
              </button>
            </div>

            <div className="overflow-y-auto px-4 py-3 flex-1 min-h-0">
              <p className="text-[13px] leading-relaxed" style={{ color: "var(--nwa-label-primary)" }}>
                {selected.text}
              </p>

              <div
                className="flex items-center gap-2 mt-3 text-[11px]"
                style={{ color: "var(--nwa-label-caption)" }}
              >
                <Clock size={12} /> 访问 {selected.access_count ?? 0} 次 · 社区 {selected.community}
              </div>

              {emotions.length > 0 && (
                <div className="flex flex-wrap gap-1.5 mt-2.5">
                  {emotions.map(([k, v]) => (
                    <span key={k} className="chip">
                      {k} {Number(v).toFixed(2)}
                    </span>
                  ))}
                </div>
              )}

              <button
                className="btn btn-secondary mt-3 w-full"
                style={{ height: 30, fontSize: 13 }}
                onClick={loadTraj}
                disabled={trajBusy}
              >
                {trajBusy ? <Spinner size={13} /> : <GitBranch size={13} />} 查看轨迹
              </button>

              {traj && (
                <div className="mt-3">
                  {traj.length === 0 ? (
                    <p className="text-xs" style={{ color: "var(--nwa-label-caption)" }}>
                      暂无轨迹记录
                    </p>
                  ) : (
                    <div className="relative pl-3">
                      <div
                        className="absolute left-[3px] top-1 bottom-1 w-px"
                        style={{ background: "var(--nwa-border-l3)" }}
                      />
                      {traj.map((t, i) => (
                        <div key={i} className="relative mb-2.5 last:mb-0">
                          <span
                            className="absolute -left-3 top-1 w-1.5 h-1.5 rounded-full"
                            style={{ background: "var(--nwa-accent)" }}
                          />
                          <p className="text-[11px] tabular-nums" style={{ color: "var(--nwa-label-caption)" }}>
                            {fmtTime(t.timestamp)}
                          </p>
                          <p className="text-[12px]" style={{ color: "var(--nwa-label-primary)" }}>
                            {t.event || t.text}
                          </p>
                          {t.text && t.event && (
                            <p className="text-[11px]" style={{ color: "var(--nwa-label-tertiary)" }}>
                              {t.text}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export default MemoryGraph;
