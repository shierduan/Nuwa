/** 13 维情绪 SVG 雷达图（dsh 配色：accent=deepseek，网格=发丝线） */
import React from "react";

export const RadarChart: React.FC<{ data: Record<string, number>; size?: number }> =
  ({ data, size = 210 }) => {
    const entries = Object.entries(data);
    const n = Math.max(entries.length, 3);
    const cx = size / 2, cy = size / 2, R = size / 2 - 34;
    const pt = (i: number, r: number) => {
      const a = (Math.PI * 2 * i) / n - Math.PI / 2;
      return [cx + r * Math.cos(a), cy + r * Math.sin(a)] as const;
    };
    const rings = [0.33, 0.66, 1].map((f) => f * R);
    const poly = (vals: number[], scale: number) =>
      vals.map((v, i) => pt(i, Math.max(2, v * scale)).join(",")).join(" ");

    const values = entries.map(([, v]) => v);
    const grid = [1, 2, 3].map((r) => (
      <polygon key={r} points={poly(new Array(n).fill(rings[r - 1] / R), R)}
        fill="none" stroke="var(--nwa-border-l2)" strokeWidth={1} />
    ));
    const axes = entries.map((_, i) => {
      const [x, y] = pt(i, R);
      return <line key={i} x1={cx} y1={cy} x2={x} y2={y}
        stroke="var(--nwa-border-l2)" strokeWidth={0.8} />;
    });
    const shape = values.length ? (
      <polygon points={poly(values, R)}
        fill="var(--nwa-accent)" fillOpacity={0.22}
        stroke="var(--nwa-accent)" strokeWidth={1.6}
        style={{ transition: "all .6s var(--nwa-ease)" }} />
    ) : null;
    const dots = values.map((v, i) => {
      const [x, y] = pt(i, Math.max(2, v * R));
      return <circle key={i} cx={x} cy={y} r={2.4} fill="var(--nwa-accent)" />;
    });
    const labels = entries.map(([k], i) => {
      const [x, y] = pt(i, R + 15);
      return (
        <text key={k} x={x} y={y} textAnchor="middle" dominantBaseline="middle"
          fill="var(--nwa-label-caption)" style={{ fontSize: 9 }}>
          {k.length > 5 ? k.slice(0, 5) : k}
        </text>
      );
    });

    return (
      <svg width={size} height={size} className="mx-auto block">
        {grid}{axes}{shape}{dots}{labels}
      </svg>
    );
  };

/** 简易柱状图（用量分析） */
export const BarChart: React.FC<{ data: { day: string; tokens: number; messages: number }[] }> = ({ data }) => {
  if (!data.length) {
    return <p className="text-sm py-8 text-center" style={{ color: "var(--nwa-label-caption)" }}>暂无数据</p>;
  }
  const max = Math.max(...data.map((d) => d.tokens), 1);
  return (
    <div className="flex items-end gap-1 h-36">
      {data.map((d) => (
        <div key={d.day} className="flex-1 group relative flex flex-col justify-end h-full">
          <div className="rounded-t transition-all duration-300"
            style={{
              height: `${Math.max(2, (d.tokens / max) * 100)}%`,
              background: "var(--nwa-accent)",
              opacity: 0.85,
            }}
            onMouseEnter={(e) => { (e.currentTarget as HTMLElement).style.opacity = "1"; }}
            onMouseLeave={(e) => { (e.currentTarget as HTMLElement).style.opacity = "0.85"; }}
          />
          <div className="absolute -top-8 left-1/2 -translate-x-1/2 hidden group-hover:block whitespace-nowrap z-10 px-2 py-1 text-[10px] elevated-panel"
            style={{ borderRadius: "var(--nwa-radius-sm)", color: "var(--nwa-label-primary)" }}>
            {d.day}: {d.tokens} tok / {d.messages} 条
          </div>
        </div>
      ))}
    </div>
  );
};
