/* Recharts wrappers with one consistent look: thin 2px lines, recessive grid, one y-axis, tooltip on hover,
   legend whenever there are 2+ series. Categorical colours come from CHART_COLORS in fixed order. */
import * as React from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { CHART_COLORS, formatValue } from "@shared/lib/utils";

export type SeriesDef = { key: string; label?: string; color?: string; dashed?: boolean };

const AXIS = { fontSize: 11, fill: "#64748b" } as const;
const GRID = "#eef2f7";

function shortPeriod(v: any) {
  const s = String(v ?? "");
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) {
    const d = new Date(s.slice(0, 10) + "T00:00:00");
    return d.toLocaleDateString(undefined, { month: "short", day: s.slice(8, 10) === "01" ? undefined : "numeric" });
  }
  return s.length > 14 ? s.slice(0, 13) + "…" : s;
}

function TooltipBox({ active, payload, label, format }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border bg-white px-2.5 py-2 text-xs shadow-md">
      <div className="mb-1 font-medium text-slate-700">{String(label ?? "").slice(0, 10)}</div>
      {payload.map((p: any) => (
        <div key={p.dataKey} className="flex items-center gap-2 text-slate-600">
          <span className="size-2 rounded-full" style={{ background: p.color }} />
          <span>{p.name}</span>
          <span className="ml-auto pl-3 font-medium tabular-nums text-slate-900">{formatValue(p.value, format)}</span>
        </div>
      ))}
    </div>
  );
}

export function LineSeriesChart({ data, x = "period", series, height = 220, format, area, reference }: { data: any[]; x?: string; series: SeriesDef[]; height?: number; format?: string; area?: boolean; reference?: { y: number; label: string } }) {
  const multi = series.length > 1;
  const Chart: any = area ? AreaChart : LineChart;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <Chart data={data} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey={x} tick={AXIS} tickFormatter={shortPeriod} tickLine={false} axisLine={{ stroke: "#e2e8f0" }} minTickGap={24} />
        <YAxis tick={AXIS} tickLine={false} axisLine={false} width={48} tickFormatter={(v) => formatValue(v, format)} />
        <Tooltip content={<TooltipBox format={format} />} cursor={{ stroke: "#94a3b8", strokeDasharray: "3 3" }} />
        {multi && <Legend itemSorter={null} iconType="plainline" wrapperStyle={{ fontSize: 11, color: "#475569" }} />}
        {reference && <ReferenceLine y={reference.y} stroke="#94a3b8" strokeDasharray="5 4" label={{ value: reference.label, position: "insideTopLeft", fontSize: 10, fill: "#64748b" }} />}
        {series.map((s, i) =>
          area ? (
            <Area key={s.key} type="monotone" dataKey={s.key} name={s.label ?? s.key} stroke={s.color ?? CHART_COLORS[i]} fill={s.color ?? CHART_COLORS[i]} fillOpacity={0.08} strokeWidth={2} dot={false} activeDot={{ r: 4 }} connectNulls isAnimationActive={false} />
          ) : (
            <Line key={s.key} type="monotone" dataKey={s.key} name={s.label ?? s.key} stroke={s.color ?? CHART_COLORS[i]} strokeWidth={2} strokeDasharray={s.dashed ? "5 4" : undefined} dot={false} activeDot={{ r: 4 }} connectNulls isAnimationActive={false} />
          ),
        )}
      </Chart>
    </ResponsiveContainer>
  );
}

export function BarSeriesChart({ data, x, series, height = 220, stacked, horizontal, format }: { data: any[]; x: string; series: SeriesDef[]; height?: number; stacked?: boolean; horizontal?: boolean; format?: string }) {
  const multi = series.length > 1;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} layout={horizontal ? "vertical" : "horizontal"} margin={{ top: 8, right: 12, left: horizontal ? 8 : -8, bottom: 0 }} barCategoryGap="22%">
        <CartesianGrid stroke={GRID} vertical={!!horizontal} horizontal={!horizontal} />
        {horizontal ? (
          <>
            <XAxis type="number" tick={AXIS} tickLine={false} axisLine={false} tickFormatter={(v) => formatValue(v, format)} />
            <YAxis type="category" dataKey={x} tick={AXIS} tickLine={false} axisLine={false} width={130} tickFormatter={shortPeriod} />
          </>
        ) : (
          <>
            <XAxis dataKey={x} tick={AXIS} tickFormatter={shortPeriod} tickLine={false} axisLine={{ stroke: "#e2e8f0" }} minTickGap={16} />
            <YAxis tick={AXIS} tickLine={false} axisLine={false} width={48} tickFormatter={(v) => formatValue(v, format)} />
          </>
        )}
        <Tooltip content={<TooltipBox format={format} />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
        {multi && <Legend itemSorter={null} iconType="square" wrapperStyle={{ fontSize: 11, color: "#475569" }} />}
        {series.map((s, i) => (
          <Bar key={s.key} dataKey={s.key} name={s.label ?? s.key} fill={s.color ?? CHART_COLORS[i]} stackId={stacked ? "s" : undefined} radius={stacked ? 0 : horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} stroke="#fff" strokeWidth={stacked ? 1 : 0} maxBarSize={28} isAnimationActive={false} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

/** Insight trend: the value line plus the baseline as a dashed reference series. Multi-series trends get one line per key. */
export function TrendChart({ trend, height = 200 }: { trend: { points: any[]; label?: string; series_keys?: string[]; baseline_mean?: number }; height?: number }) {
  const pts = trend?.points ?? [];
  if (!pts.length) return null;
  const keys = trend.series_keys?.length ? trend.series_keys : null;
  const hasBaseline = pts.some((p) => p.baseline !== undefined && p.baseline !== null);
  const series: SeriesDef[] = keys
    ? keys.slice(0, 8).map((k) => ({ key: k, label: k }))
    : [{ key: "value", label: trend.label ?? "Value" }, ...(hasBaseline ? [{ key: "baseline", label: "Baseline", color: "#94a3b8", dashed: true }] : [])];
  const ref = !keys && !hasBaseline && typeof trend.baseline_mean === "number" ? { y: trend.baseline_mean, label: `Baseline ${formatValue(trend.baseline_mean)}` } : undefined;
  return <LineSeriesChart data={pts} series={series} height={height} reference={ref} />;
}

export function ChartFrame({ title, subtitle, children, actions }: { title: string; subtitle?: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="rounded-lg border bg-white p-4 shadow-[var(--shadow-card)]">
      <div className="mb-2 flex items-start justify-between gap-2">
        <div>
          <div className="text-[13px] font-semibold text-slate-800">{title}</div>
          {subtitle && <div className="text-[11px] text-muted-foreground">{subtitle}</div>}
        </div>
        {actions}
      </div>
      {children}
    </div>
  );
}
