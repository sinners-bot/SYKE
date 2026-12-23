import { useEffect, useId, useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import { fmt } from "./kit";

/* Charts drawn by hand in SVG, to the house rules: 2px lines with a 10% wash, columns at most 24px wide with a
   4px rounded end on a single baseline, hairline solid grid, a legend for two series, values in text colours
   only, a crosshair/tooltip on hover and touch, and every chart carries its numbers as a table for screen
   readers. Series colours were checked against the card surface (#21153a) for colour-blind separation. */

export const SERIES = ["var(--series-1)", "var(--series-2)"];

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.clientWidth);
    const watch = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  return [ref, width] as const;
}

function niceMax(value: number): number {
  if (value <= 4) return 4;
  const step = Math.pow(10, Math.floor(Math.log10(value)));
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (m * step >= value) return m * step;
  }
  return 10 * step;
}

const shortDay = (day: string) =>
  new Date(`${day}T12:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric" });

function Table({ caption, head, rows }: { caption: string; head: string[]; rows: (string | number)[][] }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead>
        <tr>
          {head.map((h) => (
            <th key={h} scope="col">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {r.map((c, j) => (j === 0 ? <th key={j} scope="row">{c}</th> : <td key={j}>{c}</td>))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

type Series = { name: string; values: number[] };

/** Days along the bottom, one or two series as lines; the first gets a soft wash underneath. */
export function TimeChart({
  days,
  series,
  caption,
  height = 200,
  unit = "",
}: {
  days: string[];
  series: Series[];
  caption: string;
  height?: number;
  unit?: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const gid = useId().replace(/:/g, "");
  const pad = { l: 36, r: 10, t: 12, b: 26 };
  const w = Math.max(0, width - pad.l - pad.r);
  const h = height - pad.t - pad.b;
  const top = niceMax(Math.max(1, ...series.flatMap((s) => s.values)));
  const x = (i: number) => pad.l + (days.length <= 1 ? w / 2 : (i * w) / (days.length - 1));
  const y = (v: number) => pad.t + h - (v / top) * h;
  const ticks = [0, top / 2, top];
  const labelsAt = days.length > 1 ? [0, Math.floor((days.length - 1) / 2), days.length - 1] : [0];

  function move(e: PointerEvent<SVGSVGElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const rel = e.clientX - box.left - pad.l;
    const i = Math.round((rel / Math.max(1, w)) * (days.length - 1));
    setHover(Math.max(0, Math.min(days.length - 1, i)));
  }

  return (
    <div className="chart" ref={ref}>
      {width > 0 && (
        <svg
          width={width}
          height={height}
          role="img"
          aria-label={caption}
          onPointerMove={move}
          onPointerDown={move}
          onPointerLeave={() => setHover(null)}
        >
          <defs>
            <linearGradient id={`wash-${gid}`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stopColor={SERIES[0]} stopOpacity="0.16" />
              <stop offset="1" stopColor={SERIES[0]} stopOpacity="0.02" />
            </linearGradient>
          </defs>
          {ticks.map((t) => (
            <g key={t}>
              <line className="grid" x1={pad.l} x2={pad.l + w} y1={y(t)} y2={y(t)} />
              <text className="axis" x={pad.l - 8} y={y(t) + 4} textAnchor="end">
                {fmt(t)}
              </text>
            </g>
          ))}
          {labelsAt.map((i) => (
            <text
              key={i}
              className="axis"
              x={x(i)}
              y={height - 6}
              textAnchor={i === 0 ? "start" : i === days.length - 1 ? "end" : "middle"}
            >
              {shortDay(days[i])}
            </text>
          ))}
          {series.map((s, si) => {
            const points = s.values.map((v, i) => `${x(i)},${y(v)}`).join(" ");
            return (
              <g key={s.name}>
                {si === 0 && (
                  <polygon
                    points={`${x(0)},${y(0)} ${points} ${x(s.values.length - 1)},${y(0)}`}
                    fill={`url(#wash-${gid})`}
                  />
                )}
                <polyline className="line" points={points} stroke={SERIES[si]} />
              </g>
            );
          })}
          {hover !== null && (
            <g>
              <line className="crosshair" x1={x(hover)} x2={x(hover)} y1={pad.t} y2={pad.t + h} />
              {series.map((s, si) => (
                <circle key={s.name} className="chart-dot" cx={x(hover)} cy={y(s.values[hover])} r={4.5} fill={SERIES[si]} />
              ))}
            </g>
          )}
        </svg>
      )}
      {hover !== null && width > 0 && (
        <div
          className="tip"
          style={{ left: Math.min(Math.max(x(hover), 70), width - 70), top: 0 }}
          aria-hidden="true"
        >
          <span className="tip-head">{shortDay(days[hover])}</span>
          {series.map((s, si) => (
            <span key={s.name} className="tip-row">
              <i style={{ background: SERIES[si] }} />
              {s.name} <b>{s.values[hover].toLocaleString()}{unit}</b>
            </span>
          ))}
        </div>
      )}
      {series.length > 1 && (
        <div className="legend" aria-hidden="true">
          {series.map((s, si) => (
            <span key={s.name}>
              <i style={{ background: SERIES[si] }} />
              {s.name}
            </span>
          ))}
        </div>
      )}
      <Table caption={caption} head={["Day", ...series.map((s) => s.name)]}
        rows={days.map((d, i) => [d, ...series.map((s) => s.values[i])])} />
    </div>
  );
}

/** Columns for a short fixed scale, like the 24 hours of a day. */
export function Columns({
  labels,
  values,
  caption,
  height = 170,
  every = 6,
  name = "Messages",
}: {
  labels: string[];
  values: number[];
  caption: string;
  height?: number;
  every?: number;
  name?: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const pad = { l: 36, r: 6, t: 12, b: 24 };
  const w = Math.max(0, width - pad.l - pad.r);
  const h = height - pad.t - pad.b;
  const top = niceMax(Math.max(1, ...values));
  const slot = values.length ? w / values.length : 0;
  const bar = Math.max(3, Math.min(24, slot - 3));
  const peak = values.indexOf(Math.max(...values));
  const y = (v: number) => pad.t + h - (v / top) * h;

  return (
    <div className="chart" ref={ref}>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={caption} onPointerLeave={() => setHover(null)}>
          {[0, top / 2, top].map((t) => (
            <g key={t}>
              <line className="grid" x1={pad.l} x2={pad.l + w} y1={y(t)} y2={y(t)} />
              <text className="axis" x={pad.l - 8} y={y(t) + 4} textAnchor="end">
                {fmt(t)}
              </text>
            </g>
          ))}
          {values.map((v, i) => {
            const cx = pad.l + slot * i + slot / 2;
            const barH = Math.max(v > 0 ? 2 : 0, (v / top) * h);
            const r = Math.min(4, bar / 2, barH);
            const x0 = cx - bar / 2;
            const y0 = pad.t + h - barH;
            const path = barH > 0
              ? `M${x0},${pad.t + h} V${y0 + r} Q${x0},${y0} ${x0 + r},${y0} H${x0 + bar - r} Q${x0 + bar},${y0} ${x0 + bar},${y0 + r} V${pad.t + h} Z`
              : "";
            return (
              <g key={i} onPointerEnter={() => setHover(i)} onPointerDown={() => setHover(i)}>
                <rect x={pad.l + slot * i} y={pad.t} width={slot} height={h} fill="transparent" />
                {path && <path d={path} fill="var(--series-1)" opacity={hover === null || hover === i ? 1 : 0.45} />}
                {i % every === 0 && (
                  <text className="axis" x={cx} y={height - 6} textAnchor="middle">
                    {labels[i]}
                  </text>
                )}
              </g>
            );
          })}
          {peak >= 0 && values[peak] > 0 && hover === null && (
            <text className="label" x={pad.l + slot * peak + slot / 2} y={y(values[peak]) - 6} textAnchor="middle">
              busiest
            </text>
          )}
        </svg>
      )}
      {hover !== null && width > 0 && (
        <div className="tip" style={{ left: Math.min(Math.max(pad.l + slot * hover + slot / 2, 60), width - 60), top: 0 }}
          aria-hidden="true">
          <span className="tip-head">{labels[hover]}</span>
          <span className="tip-row">
            <i style={{ background: "var(--series-1)" }} />
            {name} <b>{values[hover].toLocaleString()}</b>
          </span>
        </div>
      )}
      <Table caption={caption} head={["When", name]} rows={labels.map((l, i) => [l, values[i]])} />
    </div>
  );
}

/** Ranked rows: a name, a thin bar for size, the number at the end. */
export function BarList({
  items,
  caption,
  empty = "Nothing yet.",
}: {
  items: { name: string; count: number; avatar?: string | null }[];
  caption: string;
  empty?: string;
}) {
  if (!items.length) return <p className="muted small">{empty}</p>;
  const top = Math.max(...items.map((i) => i.count), 1);
  return (
    <ol className="barlist" aria-label={caption}>
      {items.map((item, n) => (
        <li key={`${item.name}-${n}`}>
          <span className="bl-name">
            {item.avatar !== undefined &&
              (item.avatar ? <img src={item.avatar} alt="" width={22} height={22} /> : <span className="bl-ava" />)}
            <span className="bl-text">{item.name}</span>
          </span>
          <span className="bl-value">{item.count.toLocaleString()}</span>
          <span className="bl-track" aria-hidden="true">
            <span className="bl-bar" style={{ width: `${Math.max(2, (item.count / top) * 100)}%` }} />
          </span>
        </li>
      ))}
    </ol>
  );
}

/** A tiny trend line for a stat tile. */
export function Spark({ values }: { values: number[] }) {
  const ref = useRef<SVGSVGElement>(null);
  const [w, setW] = useState(120);
  useEffect(() => {
    const el = ref.current?.parentElement;
    if (el) setW(Math.max(60, Math.min(160, el.clientWidth - 8)));
  }, []);
  const h = 28;
  const top = Math.max(1, ...values);
  const pts = values.map((v, i) => `${(i * w) / Math.max(1, values.length - 1)},${h - 2 - (v / top) * (h - 4)}`).join(" ");
  return (
    <svg ref={ref} className="spark" width={w} height={h} aria-hidden="true">
      <polyline points={pts} />
    </svg>
  );
}
