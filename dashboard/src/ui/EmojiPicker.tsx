import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Clock, Flag, Hand, Heart, Lamp, Leaf, Pizza, Plane, Search, Smile, SmilePlus, Tags, Trophy, X } from "lucide-react";
import type { ServerEmoji } from "../api";

/** Pick an emoji the way Discord does: search, this server's own emojis first, then every standard one by group.
 * The list of standard emojis (about 140 KB) loads the first time a picker opens. */

type Item = [emoji: string, name: string, words?: string];
type Group = { name: string; items: Item[] };

let groups: Promise<Group[]> | null = null;
const loadGroups = () => (groups ??= import("./emoji-data.json").then((m) => m.default as unknown as Group[]));

/** Good for self-roles: hearts and circles in every colour, pride flags, gender signs and common interests. */
const FOR_ROLES = ["💙", "💗", "💜", "🤍", "🩵", "💚", "💛", "🧡", "❤️", "🩷", "🖤", "🤎", "🩶", "🔵", "🟣", "🟢",
  "🟡", "🟠", "🔴", "⚪", "⚫", "🏳️‍🌈", "🏳️‍⚧️", "♂️", "♀️", "⚧️", "❔", "✨", "⭐", "🌙", "🎮", "🎨", "🎵", "📚",
  "🎬", "🔔", "📢", "🎂"];

const GROUP_ICONS: Record<string, ReactNode> = {
  Smileys: <Smile size={17} />, People: <Hand size={17} />, Nature: <Leaf size={17} />, Food: <Pizza size={17} />,
  Activities: <Trophy size={17} />, Travel: <Plane size={17} />, Objects: <Lamp size={17} />,
  Symbols: <Heart size={17} />, Flags: <Flag size={17} />,
};

const RECENT_KEY = "syke.recentEmoji";
function readRecent(): string[] {
  try {
    const list = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(list) ? list.filter((x) => typeof x === "string").slice(0, 16) : [];
  } catch {
    return [];
  }
}
function remember(emoji: string) {
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify([emoji, ...readRecent().filter((e) => e !== emoji)].slice(0, 16)));
  } catch {
    /* private mode: no recents */
  }
}

const CUSTOM = /^<(a?):(\w+):(\d+)>$/;
const PICTOGRAPH = /\p{Extended_Pictographic}|\p{Regional_Indicator}/u;

/** An emoji as it shows in Discord: a server emoji's picture, or the character itself. */
export function EmojiGlyph({ value, size = 22, src }: { value: string; size?: number; src?: string }) {
  const custom = CUSTOM.exec(value);
  if (custom) {
    return <img className="ep-img" alt={`:${custom[2]}:`} width={size} height={size} draggable={false}
      src={src ?? `https://cdn.discordapp.com/emojis/${custom[3]}.${custom[1] ? "gif" : "webp"}?size=64`} />;
  }
  return <span className="ep-char" style={{ fontSize: size * 0.95 }}>{value}</span>;
}

type Hit = { emoji: string; name: string; url?: string };

export function EmojiPicker({ value, onPick, server, label, clearable = false, trigger = "value", align = "left",
  disabled }: {
  value: string;
  onPick: (emoji: string) => void;
  server: ServerEmoji[];
  label: string;
  /** Offer "No emoji" (picks ""). */
  clearable?: boolean;
  /** "value" shows the chosen emoji on the button; "add" is a plain add button for lists of emojis. */
  trigger?: "value" | "add";
  /** Which edge of the button the panel lines up with. */
  align?: "left" | "right";
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  const choose = (emoji: string) => {
    if (emoji) remember(emoji);
    onPick(emoji);
    setOpen(false);
  };

  return (
    <div className={`ep${align === "right" ? " right" : ""}`} ref={wrap}>
      <button type="button" className={`ep-trigger${trigger === "add" ? " add" : ""}${value ? " set" : ""}`}
        aria-label={value && trigger === "value" ? `${label}: change emoji` : label} aria-haspopup="dialog"
        aria-expanded={open} disabled={disabled} onClick={() => setOpen((o) => !o)}>
        {value && trigger === "value" ? <EmojiGlyph value={value} src={server.find((e) => e.tag === value)?.url} />
          : <SmilePlus size={18} aria-hidden="true" />}
      </button>
      {open && <Panel value={trigger === "value" ? value : ""} server={server} clearable={clearable && !!value}
        label={label} onChoose={choose} />}
    </div>
  );
}

function Panel({ value, server, clearable, label, onChoose }: {
  value: string; server: ServerEmoji[]; clearable: boolean; label: string; onChoose: (emoji: string) => void;
}) {
  const [all, setAll] = useState<Group[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState("");
  const [hover, setHover] = useState<Hit | null>(null);
  const [recent] = useState(readRecent);
  const body = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);

  useEffect(() => {
    loadGroups().then(setAll).catch(() => setFailed(true));
    // a phone keyboard would cover the list, so only focus the search box where there's a mouse
    if (window.matchMedia("(pointer: fine)").matches) search.current?.focus();
  }, []);

  const serverHits: Hit[] = useMemo(() => server.map((e) => ({ emoji: e.tag, name: `:${e.name}:`, url: e.url })),
    [server]);
  const names = useMemo(() => {
    const map = new Map<string, string>();
    for (const g of all ?? []) for (const [e, n] of g.items) map.set(e, n);
    for (const s of serverHits) map.set(s.emoji, s.name);
    return map;
  }, [all, serverHits]);

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return null;
    const hits: Hit[] = [];
    if (PICTOGRAPH.test(q) && !/[a-z]/.test(q)) hits.push({ emoji: query.trim(), name: "Use this emoji" });
    const words = q.replace(/:/g, " ").split(/\s+/).filter(Boolean);
    const matches = (text: string) => {
      const parts = text.toLowerCase().split(/[\s_:-]+/);
      return words.every((w) => parts.some((p) => p.startsWith(w)));
    };
    for (const s of server) if (matches(s.name.replace(/([a-z])([A-Z])/g, "$1 $2"))) hits.push({ emoji: s.tag, name: `:${s.name}:`, url: s.url });
    for (const g of all ?? []) {
      for (const [e, n, w] of g.items) if (matches(`${n} ${w ?? ""}`)) hits.push({ emoji: e, name: n });
    }
    return hits.slice(0, 240);
  }, [query, server, all]);

  const sections: { key: string; title: string; icon: ReactNode; hits: Hit[] }[] = [];
  const known = (e: string) => names.get(e) ?? "";
  if (recent.length) {
    const usable = recent.filter((e) => !CUSTOM.test(e) || server.some((s) => s.tag === e));
    if (usable.length) sections.push({ key: "recent", title: "Recently used", icon: <Clock size={17} />,
      hits: usable.map((e) => ({ emoji: e, name: known(e), url: server.find((s) => s.tag === e)?.url })) });
  }
  if (serverHits.length) sections.push({ key: "server", title: "This server", icon: <ServerIcon first={server[0]} />,
    hits: serverHits });
  sections.push({ key: "roles", title: "Good for roles", icon: <Tags size={17} />,
    hits: FOR_ROLES.map((e) => ({ emoji: e, name: known(e) })) });
  for (const g of all ?? []) sections.push({ key: g.name, title: g.name, icon: GROUP_ICONS[g.name] ?? <Smile size={17} />,
    hits: g.items.map(([e, n]) => ({ emoji: e, name: n })) });

  const jump = (key: string) => {
    const el = body.current?.querySelector<HTMLElement>(`[data-section="${key}"]`);
    if (el && body.current) body.current.scrollTo({ top: el.offsetTop - body.current.offsetTop, behavior: "smooth" });
  };

  const cell = (h: Hit, i: number) => (
    <button key={`${h.emoji}-${i}`} type="button" className={`ep-cell${h.emoji === value ? " on" : ""}`}
      title={h.name} aria-label={h.name || h.emoji} onClick={() => onChoose(h.emoji)}
      onPointerEnter={() => setHover(h)} onFocus={() => setHover(h)}>
      {h.url ? <img className="ep-img" src={h.url} alt="" width={28} height={28} loading="lazy" draggable={false} />
        : <span className="ep-char">{h.emoji}</span>}
    </button>
  );

  return (
    <div className="ep-panel" role="dialog" aria-label={label}>
      <div className="ep-search">
        <Search size={16} aria-hidden="true" />
        <input ref={search} type="text" enterKeyHint="search" value={query} placeholder={server.length ? "Search, or a server emoji's name"
          : "Search emojis"} aria-label="Search emojis" onChange={(e) => setQuery(e.target.value)} />
        {query && <button type="button" className="ep-clear-q" aria-label="Clear search" onClick={() => setQuery("")}>
          <X size={15} aria-hidden="true" /></button>}
      </div>
      {!results && (
        <nav className="ep-tabs" aria-label="Emoji groups">
          {sections.map((s) => (
            <button key={s.key} type="button" title={s.title} aria-label={s.title} onClick={() => jump(s.key)}>
              {s.icon}
            </button>
          ))}
        </nav>
      )}
      <div className="ep-body" ref={body}>
        {results ? (
          results.length ? <div className="ep-grid">{results.map(cell)}</div>
            : <p className="ep-empty">No emoji called “{query.trim()}”.{all ? "" : " Still loading the full list…"}</p>
        ) : (
          <>
            {sections.map((s) => (
              <section key={s.key} data-section={s.key}>
                <h4>{s.title}</h4>
                <div className="ep-grid">{s.hits.map(cell)}</div>
              </section>
            ))}
            {!all && !failed && <p className="ep-empty">Loading every emoji…</p>}
            {failed && <p className="ep-empty">Couldn't load the full list. Server emojis and the ones above still work.</p>}
          </>
        )}
      </div>
      <div className="ep-foot">
        {hover ? (
          <>
            {hover.url ? <img className="ep-img" src={hover.url} alt="" width={26} height={26} />
              : <span className="ep-char big">{hover.emoji}</span>}
            <span className="ep-name">{hover.name}</span>
          </>
        ) : <span className="ep-name muted">{server.length ? `${server.length} server emoji${server.length === 1 ? "" : "s"}`
          + " and every standard one" : "Every standard emoji"}</span>}
        {clearable && <button type="button" className="ep-none" onClick={() => onChoose("")}>No emoji</button>}
      </div>
    </div>
  );
}

function ServerIcon({ first }: { first?: ServerEmoji }) {
  return first ? <img className="ep-img" src={first.url} alt="" width={18} height={18} /> : <Smile size={17} />;
}
