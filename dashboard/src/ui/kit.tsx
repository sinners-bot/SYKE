import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDownRight, ArrowUpRight, Check, Info, TriangleAlert } from "lucide-react";

/** A real switch: role=switch, keyboard operable, label beside it. */
export function Toggle({
  on,
  onChange,
  label,
  busy,
  disabled,
}: {
  on: boolean;
  onChange: (next: boolean) => void;
  label: string;
  busy?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      className={`switch-btn${on ? " on" : ""}${busy ? " busy" : ""}`}
      disabled={disabled || busy}
      onClick={() => onChange(!on)}
    >
      <span className="knob" aria-hidden="true" />
    </button>
  );
}

/** The on/off switch for a whole page's feature, with the state written next to it. */
export function Power({ on, label, busy, onChange }: { on: boolean; label: string; busy?: boolean;
  onChange: (next: boolean) => void }) {
  return (
    <span className={`power${on ? " on" : ""}`}>
      <span aria-hidden="true">{on ? "On" : "Off"}</span>
      <Toggle on={on} label={label} busy={busy} onChange={onChange} />
    </span>
  );
}

/** Pick one of a few levels; each option can explain itself underneath. */
export function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  label,
  busy,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
  label: string;
  busy?: boolean;
}) {
  return (
    <div className={`segmented${busy ? " busy" : ""}`} role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          className={o.value === value ? "on" : undefined}
          onClick={() => o.value !== value && onChange(o.value)}
          disabled={busy}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function PageHead({ title, lede, actions }: { title: string; lede?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        <h1 className="page-title">{title}</h1>
        {lede && <p className="page-lede">{lede}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

export function Card({
  title,
  sub,
  children,
  actions,
  className,
  id,
}: {
  title?: ReactNode;
  sub?: ReactNode;
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
  id?: string;
}) {
  return (
    <section className={`card${className ? ` ${className}` : ""}`} id={id} aria-label={typeof title === "string" ? title : undefined}>
      {(title || actions) && (
        <div className="card-head">
          <div>
            {title && <h2 className="card-title">{title}</h2>}
            {sub && <p className="card-sub">{sub}</p>}
          </div>
          {actions && <div className="card-actions">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

/** A headline number. `delta` is a fraction (0.12 = +12%) against the period before. */
export function Stat({
  label,
  value,
  delta,
  hint,
  upIsGood = true,
}: {
  label: string;
  value: ReactNode;
  delta?: number | null;
  hint?: ReactNode;
  upIsGood?: boolean;
}) {
  const up = (delta ?? 0) > 0;
  const good = delta === null || delta === undefined || delta === 0 ? null : up === upIsGood;
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {delta !== undefined && delta !== null && delta !== 0 ? (
        <span className={`stat-delta ${good ? "good" : "bad"}`}>
          {up ? <ArrowUpRight size={14} aria-hidden="true" /> : <ArrowDownRight size={14} aria-hidden="true" />}
          {up ? "+" : "−"}
          {Math.abs(Math.round(delta * 100))}% <span className="stat-vs">vs the period before</span>
        </span>
      ) : (
        hint && <span className="stat-hint">{hint}</span>
      )}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <p className="empty-title">{title}</p>
      {children && <p className="empty-text">{children}</p>}
      {action}
    </div>
  );
}

export type Notice = { ok: boolean; text: string } | null;

/** A status line that announces itself to screen readers and fades after a while. */
export function Note({ note, onDone }: { note: Notice; onDone?: () => void }) {
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (!note || !onDone) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(onDone, note.ok ? 4000 : 9000);
    return () => window.clearTimeout(timer.current);
  }, [note, onDone]);
  if (!note) return null;
  return (
    <p className={`toast ${note.ok ? "ok" : "err"}`} role={note.ok ? "status" : "alert"}>
      {note.ok ? <Check size={16} aria-hidden="true" /> : <TriangleAlert size={16} aria-hidden="true" />}
      {note.text}
    </p>
  );
}

export function Hint({ children }: { children: ReactNode }) {
  return (
    <p className="hint">
      <Info size={15} aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}

export function Tabs<T extends string>({
  value,
  tabs,
  onChange,
  label,
}: {
  value: T;
  tabs: { value: T; label: string; count?: number }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div className="tabbar" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button
          key={t.value}
          role="tab"
          type="button"
          aria-selected={t.value === value}
          className={t.value === value ? "on" : undefined}
          onClick={() => onChange(t.value)}
        >
          {t.label}
          {t.count !== undefined && <span className="tab-count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

/** Load once, with a reload; errors become a message. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    load()
      .then((d) => live && setData(d))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, setData, error, reload: () => setTick((t) => t + 1) };
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <span key={i} className="skel-line" style={{ width: `${92 - i * 14}%` }} />
      ))}
    </div>
  );
}

export function Failed({ text, retry }: { text: string; retry?: () => void }) {
  return (
    <div className="failed" role="alert">
      <TriangleAlert size={18} aria-hidden="true" />
      <span>{text}</span>
      {retry && (
        <button className="btn small ghost" type="button" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  );
}

// numbers and times

export const fmt = (n: number) =>
  n >= 100_000 ? `${(n / 1000).toFixed(0)}K` : n >= 10_000 ? `${(n / 1000).toFixed(1)}K` : n.toLocaleString();

export function span(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${m % 60}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

export function ago(unix: number): string {
  const s = Math.max(0, Date.now() / 1000 - unix);
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400 * 2) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

export function until(unix: number): string {
  const s = unix - Date.now() / 1000;
  if (s <= 0) return "ending now";
  if (s < 3600) return `in ${Math.max(1, Math.round(s / 60))} min`;
  if (s < 86400 * 2) return `in ${Math.round(s / 3600)} h`;
  return `in ${Math.round(s / 86400)} days`;
}
