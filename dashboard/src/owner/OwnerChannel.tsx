import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, Hash, Lock, Menu, MessageSquareText, Search, Send, Volume2, X } from "lucide-react";
import { api, type OChannelPage, type OEvent, type OLayout, type OMedia, type OMessage, type OPerson, type OSearch } from "../api";
import { Failed, Skeleton } from "../ui/kit";
import { Ava, LightboxView, MessageItem, clock, type Lightbox } from "./Message";

const POLL_MS = 3000;
const OPERATORS = ["from:", "mentions:", "in:", "has:image", "has:video", "has:link", "has:file", "has:embed",
  "pinned:true", "before:", "after:", "on:"];

function useLayout(gid: string) {
  const [layout, setLayout] = useState<OLayout | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => api.owner.layout(gid).then((l) => live && setLayout(l)).catch(() => undefined);
    load();
    const t = window.setInterval(() => !document.hidden && load(), 30_000);     // voice members move about
    return () => {
      live = false;
      window.clearInterval(t);
    };
  }, [gid]);
  return layout;
}

export default function OwnerChannel() {
  const { gid = "", cid = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "media" ? "media" : "chat";
  const query = params.get("q") ?? "";
  const layout = useLayout(gid);
  const [side, setSide] = useState(false);
  const [box, setBox] = useState<Lightbox>(null);
  const channels = useMemo(() => new Map((layout?.groups ?? []).flatMap((g) => g.channels.map((c) => [c.id, c.name] as const))),
    [layout]);
  const name = channels.get(cid) ?? "channel";

  useEffect(() => setSide(false), [cid]);

  return (
    <div className={`o-chat${side ? " show-side" : ""}`}>
      <Sidebar layout={layout} gid={gid} cid={cid} />
      <button className="o-backdrop" type="button" aria-label="Close the channel list" onClick={() => setSide(false)} />
      <section className="o-main" aria-label={`#${name}`}>
        <header className="o-chat-head">
          <button className="icon-btn o-burger" type="button" aria-label="Channels" onClick={() => setSide(true)}>
            <Menu size={18} aria-hidden="true" />
          </button>
          <Hash size={18} aria-hidden="true" className="muted" />
          <h1 className="o-chat-title">{name}</h1>
          <nav className="o-chat-tabs" aria-label="Channel views">
            <button type="button" className={view === "chat" && !query ? "on" : undefined}
              onClick={() => setParams({})}>Chat</button>
            <button type="button" className={view === "media" ? "on" : undefined}
              onClick={() => setParams({ view: "media" })}>Media</button>
            <Link to={`/owner/servers/${gid}/live`}>Live feed</Link>
          </nav>
          <SearchBox gid={gid} initial={query} onSearch={(q, here) => setParams(q ? { q, ...(here ? { here: "1" } : {}) } : {})} />
        </header>
        {query ? <Results gid={gid} cid={cid} query={query} here={params.get("here") === "1"} sort={params.get("sort") ?? "new"}
          setSort={(sort) => setParams({ q: query, sort, ...(params.get("here") ? { here: "1" } : {}) })} />
          : view === "media" ? <MediaGrid gid={gid} cid={cid} show={setBox} />
            : <Chat key={`${cid}-${params.get("to") ?? ""}`} gid={gid} cid={cid} around={params.get("to")}
              channels={channels} show={setBox} />}
      </section>
      <Members layout={layout} gid={gid} />
      <LightboxView box={box} close={() => setBox(null)} />
    </div>
  );
}

function Sidebar({ layout, gid, cid }: { layout: OLayout | null; gid: string; cid: string }) {
  const [find, setFind] = useState("");
  const q = find.trim().toLowerCase();
  return (
    <aside className="o-side" aria-label="Channels">
      <Link className="o-side-server" to={`/owner/servers/${gid}`}>
        <ArrowLeft size={16} aria-hidden="true" /> {layout?.name ?? "Server"}
      </Link>
      <input className="o-side-find" type="search" placeholder="Find a channel" value={find}
        onChange={(e) => setFind(e.target.value)} aria-label="Find a channel" />
      {!layout ? <Skeleton rows={8} /> : layout.groups.map((g, i) => {
        const items = g.channels.filter((c) => !q || c.name.toLowerCase().includes(q));
        if (!items.length) return null;
        return (
          <div key={i} className="o-side-group">
            {g.name && <p className="o-side-cat">{g.name}</p>}
            {items.map((c) => c.kind === "voice" ? (
              <div key={c.id} className="o-side-voice">
                <p><Volume2 size={15} aria-hidden="true" /> {c.name}
                  {c.members && c.members.length > 0 && <span className="o-count">{c.members.length}</span>}</p>
                {c.members?.map((m) => (
                  <Link key={m.id} className={`o-vc-member${m.mute || m.deaf ? " dim" : ""}`} to={`/owner/servers/${gid}/members/${m.id}`}>
                    <Ava person={m} size={20} /> <span>{m.name}</span>
                    {m.deaf ? <span className="o-vb" title="Deafened">🔇</span> : m.mute ? <span className="o-vb" title="Muted">🎙️</span> : null}
                    {m.live && <span className="o-vb live">LIVE</span>}
                    {m.video && <span className="o-vb" title="Camera on">📹</span>}
                  </Link>
                ))}
              </div>
            ) : c.readable ? (
              <Link key={c.id} className={`o-side-ch${c.id === cid ? " on" : ""}`} to={`/owner/servers/${gid}/channels/${c.id}`}>
                {c.kind === "thread" ? <MessageSquareText size={15} aria-hidden="true" /> : <Hash size={15} aria-hidden="true" />}
                {c.name}
              </Link>
            ) : (
              <span key={c.id} className="o-side-ch locked" title="SYKE can't read this channel">
                <Lock size={14} aria-hidden="true" /> {c.name}
              </span>
            ))}
          </div>
        );
      })}
    </aside>
  );
}

function Members({ layout, gid }: { layout: OLayout | null; gid: string }) {
  if (!layout) return <aside className="o-members" aria-label="Members" />;
  return (
    <aside className="o-members" aria-label="Members">
      {layout.members.length === 0 && <p className="muted small">The member list needs the Server Members intent.</p>}
      {layout.members.map((g) => (
        <div key={g.name}>
          <p className="o-side-cat">{g.name} — {g.people.length}</p>
          {g.people.map((p) => (
            <Link key={p.id} className="o-member" to={`/owner/servers/${gid}/members/${p.id}`}>
              <Ava person={p} size={28} />
              <span style={{ color: p.colour ?? undefined }}>{p.name}</span>
              {p.bot && <span className="o-app">APP</span>}
            </Link>
          ))}
        </div>
      ))}
    </aside>
  );
}

function SearchBox({ gid, initial, onSearch }: { gid: string; initial: string; onSearch: (q: string, here: boolean) => void }) {
  const [q, setQ] = useState(initial);
  const [here, setHere] = useState(false);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<{ value: string; label: string; sub: string; icon: string | null }[]>([]);
  useEffect(() => setQ(initial), [initial]);
  const last = q.split(/\s+/).pop() ?? "";
  const op = /^(from|mentions|in):(.*)$/.exec(last);
  useEffect(() => {
    if (!op) {
      setItems([]);
      return;
    }
    const t = window.setTimeout(() => {
      api.owner.suggest(gid, op[1], op[2].replace(/^@|^#/, "")).then((r) => setItems(r.items)).catch(() => setItems([]));
    }, 180);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gid, last]);
  const pick = (value: string) => {
    const words = q.split(/\s+/);
    words[words.length - 1] = value;
    setQ(words.join(" ") + " ");
    setItems([]);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setOpen(false);
    onSearch(q.trim(), here);
  };
  return (
    <form className="o-search" role="search" onSubmit={submit}>
      <Search size={16} aria-hidden="true" />
      <input value={q} onChange={(e) => setQ(e.target.value)} onFocus={() => setOpen(true)}
        placeholder="Search the server" aria-label="Search messages" />
      {q && <button type="button" className="icon-btn" aria-label="Clear search" onClick={() => { setQ(""); onSearch("", false); }}>
        <X size={15} aria-hidden="true" /></button>}
      {(open || items.length > 0) && (
        <div className="o-search-menu">
          {items.length > 0 ? items.map((it) => (
            <button key={it.value} type="button" onClick={() => pick(it.value)}>
              {it.icon ? <img src={it.icon} alt="" width={20} height={20} /> : <span className="o-ava blank" style={{ width: 20, height: 20 }} />}
              <span>{it.label}</span><span className="muted small">{it.sub}</span>
            </button>
          )) : (
            <>
              <p className="muted small">Add a filter</p>
              <div className="o-ops">
                {OPERATORS.map((o) => <button key={o} type="button" onClick={() => setQ(`${q.trim()} ${o}`.trim())}>{o}</button>)}
              </div>
              <label className="o-here"><input type="checkbox" checked={here} onChange={(e) => setHere(e.target.checked)} />
                Only this channel</label>
              <button type="submit" className="btn small">Search</button>
            </>
          )}
        </div>
      )}
    </form>
  );
}

function Results({ gid, cid, query, here, sort, setSort }: { gid: string; cid: string; query: string; here: boolean;
  sort: string; setSort: (s: string) => void }) {
  const [data, setData] = useState<OSearch | null>(null);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();
  useEffect(() => {
    setData(null);
    setError(null);
    api.owner.search(gid, { q: query, channel: cid, ...(here ? { here: "1" } : {}), sort })
      .then(setData).catch((e: Error) => setError(e.message));
  }, [gid, cid, query, here, sort]);
  async function more() {
    if (!data) return;
    const next = await api.owner.search(gid, { q: query, channel: cid, ...(here ? { here: "1" } : {}), sort,
      skip: String(data.results.length) });
    setData({ ...next, results: [...data.results, ...next.results] });
  }
  const mark = (text: string) => {
    const terms = (data?.terms ?? []).filter(Boolean);
    if (!terms.length) return text;
    const re = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
    return text.split(re).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part));
  };
  return (
    <div className="o-results">
      <div className="o-results-head">
        <span>{data ? `${data.total}${data.capped ? "+" : ""} result${data.total === 1 ? "" : "s"}` : "Searching…"} for
          {" "}<strong>{query}</strong> {here ? "in this channel" : "across the server"}</span>
        <span className="o-sort">
          <button type="button" className={sort !== "old" ? "on" : undefined} onClick={() => setSort("new")}>Newest</button>
          <button type="button" className={sort === "old" ? "on" : undefined} onClick={() => setSort("old")}>Oldest</button>
        </span>
      </div>
      {data?.scanned && <p className="muted small">Scanned recent history live, so results may be partial.</p>}
      {error && <Failed text={error} />}
      {!data && !error && <Skeleton rows={6} />}
      {data?.empty && <p className="muted">Type something to search. Filters: from: mentions: has: in: pinned: before:
        after: on: and "quoted phrases".</p>}
      {data && !data.empty && data.results.length === 0 && <p className="muted">No messages matched.</p>}
      {data?.results.map((r) => (
        <button key={`${r.channel.id}-${r.id}`} type="button" className="o-result"
          onClick={() => navigate(`/owner/servers/${gid}/channels/${r.channel.id}?to=${r.id}`)}>
          <span className="o-result-head"><strong>{r.author}</strong> <span className="muted">#{r.channel.name}</span>
            {r.at && <time className="muted small">{clock(r.at)}</time>}</span>
          <span className="o-result-text">{mark(r.content)}</span>
        </button>
      ))}
      {data?.more && <button className="btn small ghost" type="button" onClick={more}>Load more</button>}
    </div>
  );
}

function MediaGrid({ gid, cid, show }: { gid: string; cid: string; show: (l: Lightbox) => void }) {
  const [items, setItems] = useState<OMedia[]>([]);
  const [oldest, setOldest] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const grid = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const load = useCallback(async (before: string | null) => {
    setBusy(true);
    try {
      const page = await api.owner.media(gid, cid, before);
      setItems((now) => (before ? [...now, ...page.items] : page.items));
      setOldest(page.oldest);
      setDone(page.done || !page.oldest);
    } catch {
      setDone(true);
    } finally {
      setBusy(false);
    }
  }, [gid, cid]);
  useEffect(() => {
    setItems([]);
    setDone(false);
    load(null);
  }, [load]);
  useEffect(() => {
    const el = grid.current;
    if (!el || busy || done) return;
    if (el.scrollHeight <= el.clientHeight + 40 || items.length === 0) load(oldest);
  }, [items, busy, done, oldest, load]);
  return (
    <div className="o-media" ref={grid} onScroll={(e) => {
      const el = e.currentTarget;
      if (!busy && !done && el.scrollHeight - el.scrollTop - el.clientHeight < 500) load(oldest);
    }}>
      {items.length === 0 && done && <p className="muted">No media in this channel.</p>}
      <div className="o-media-grid">
        {items.map((it, i) => (
          <figure key={`${it.message}-${i}`} className="o-tile">
            {it.type === "image" ? (
              <button type="button" onClick={() => show({ url: it.url, type: "image", open: it.open })} aria-label="Open picture">
                <img src={it.url} alt="" loading="lazy" />
                {it.gif && <span className="o-gif">GIF</span>}
              </button>
            ) : it.type === "video" ? (
              <button type="button" onClick={() => show({ url: it.url, type: "video" })} aria-label="Play video">
                <video src={`${it.url}#t=0.1`} preload="metadata" muted />
                <span className="o-play" aria-hidden="true">▶</span>
              </button>
            ) : (
              <a className="o-tile-file" href={it.url} target="_blank" rel="noreferrer">{it.name}</a>
            )}
            <figcaption>
              <span>{it.name ? `${it.name} · ` : ""}{clock(it.at)}</span>
              <button type="button" className="o-tile-jump" onClick={() => navigate(`/owner/servers/${gid}/channels/${cid}?to=${it.message}`)}>
                Jump</button>
            </figcaption>
          </figure>
        ))}
      </div>
      {busy && <Skeleton rows={2} />}
    </div>
  );
}

type Reacted = { message: OMessage; groups: { emoji: string; url: string | null; count: number; users: OPerson[] }[] } | null;

function Chat({ gid, cid, around, channels, show }: { gid: string; cid: string; around: string | null;
  channels: Map<string, string>; show: (l: Lightbox) => void }) {
  const [page, setPage] = useState<OChannelPage | null>(null);
  const [messages, setMessages] = useState<OMessage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [replying, setReplying] = useState<OMessage | null>(null);
  const [ping, setPing] = useState(true);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState("");
  const [unseen, setUnseen] = useState(0);
  const [live, setLive] = useState(true);
  const [hideDeleted, setHideDeleted] = useState(() => {
    try {
      return localStorage.getItem("syke.hideDeleted") === "1";
    } catch {
      return false;
    }
  });
  const [reacted, setReacted] = useState<Reacted>(null);
  const pane = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const stuck = useRef(true);
  const seq = useRef(0);
  const older = useRef({ busy: false, done: false });
  const navigate = useNavigate();

  const atBottom = () => {
    const el = pane.current;
    return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  };
  const toBottom = () => {
    const el = pane.current;
    if (el) el.scrollTop = el.scrollHeight;
  };

  useEffect(() => {
    let alive = true;
    api.owner.messages(gid, cid, around ? { around } : {}).then((p) => {
      if (!alive) return;
      setPage(p);
      setMessages(p.messages);
      seq.current = p.seq;
      window.setTimeout(() => {
        if (around) {
          const el = pane.current?.querySelector(`[data-mid="${around}"]`);
          el?.scrollIntoView({ block: "center" });
          el?.classList.add("flash");
        } else toBottom();
      }, 30);
    }).catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [gid, cid, around]);

  // pictures above the newest message load after it's shown: stay at the bottom while they settle
  useEffect(() => {
    const el = inner.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => {
      if (stuck.current && !around) toBottom();
    });
    watch.observe(el);
    return () => watch.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, around]);

  // live: poll the journal for new, edited, deleted and reacted messages
  useEffect(() => {
    if (!page?.channel.readable) return;
    let stop = false;
    const tick = async () => {
      if (stop || document.hidden) return;
      try {
        const r = await api.owner.events(gid, cid, seq.current);
        seq.current = r.seq;
        setLive(true);
        if (r.events.length) apply(r.events);
      } catch {
        setLive(false);
      }
    };
    const t = window.setInterval(tick, POLL_MS);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, gid, cid]);

  function apply(events: OEvent[]) {
    const stick = atBottom() && !around;
    let added = 0;
    setMessages((now) => {
      let list = now;
      for (const e of events) {
        if (e.t === "new" && e.message) {
          if (around || list.some((m) => m.id === e.id)) continue;
          list = [...list, e.message];
          added++;
        } else if (e.t === "edit" && e.message) {
          list = list.map((m) => (m.id === e.id ? { ...e.message!, history: [...(m.history ?? []),
            e.before ?? m.content] } : m));
        } else if (e.t === "del") {
          list = list.map((m) => (m.id === e.id ? { ...m, deleted: true } : m));
        } else if (e.t === "rx" && e.reactions) {
          list = list.map((m) => (m.id === e.id ? { ...m, reactions: e.reactions! } : m));
        }
      }
      return list;
    });
    if (added) {
      if (stick) window.setTimeout(toBottom, 20);
      else setUnseen((n) => n + added);
    }
  }

  async function loadOlder() {
    if (older.current.busy || older.current.done || !messages.length) return;
    older.current.busy = true;
    const el = pane.current;
    const before = el?.scrollHeight ?? 0;
    try {
      const p = await api.owner.messages(gid, cid, { before: messages[0].id });
      if (!p.messages.length) older.current.done = true;
      else {
        setMessages((now) => [...p.messages.filter((m) => !now.some((x) => x.id === m.id)), ...now]);
        window.setTimeout(() => {
          if (el) el.scrollTop += el.scrollHeight - before;
        }, 0);
      }
    } finally {
      older.current.busy = false;
    }
  }

  async function send(e?: FormEvent) {
    e?.preventDefault();
    if (!text.trim()) return;
    setSending(true);
    setSendError("");
    try {
      const r = await api.owner.say(gid, cid, { content: text, ...(replying ? { reply_to: replying.id, ping } : {}) });
      setText("");
      setReplying(null);
      if (r.message && !around) {
        setMessages((now) => (now.some((m) => m.id === r.message!.id) ? now : [...now, r.message!]));
        window.setTimeout(toBottom, 20);
      }
    } catch (err) {
      setSendError((err as Error).message);
    } finally {
      setSending(false);
    }
  }

  async function showReactions(m: OMessage) {
    if (reacted?.message.id === m.id) {
      setReacted(null);
      return;
    }
    const r = await api.owner.reactions(gid, cid, m.id).catch(() => ({ groups: [] }));
    setReacted({ message: m, groups: r.groups });
  }

  function jump(id: string) {
    const el = pane.current?.querySelector(`[data-mid="${id}"]`);
    if (el) {
      el.scrollIntoView({ block: "center" });
      el.classList.remove("flash");
      void (el as HTMLElement).offsetWidth;
      el.classList.add("flash");
    } else navigate(`/owner/servers/${gid}/channels/${cid}?to=${id}`);
  }

  if (error) return <div className="o-pane"><Failed text={error} /></div>;
  if (!page) return <div className="o-pane"><Skeleton rows={10} /></div>;
  if (!page.channel.readable) {
    return (
      <div className="o-pane">
        <p className="note">SYKE can't read this channel's history. Stored messages from the server:</p>
        {(page.stored ?? []).map((s, i) => <p key={i} className="o-stored"><strong>user {s.author}</strong> {s.content}</p>)}
      </div>
    );
  }
  return (
    <>
      <div className="o-chat-tools">
        <span className={`o-live${live ? " on" : ""}`} title={live ? "Live" : "Reconnecting…"} aria-label={live ? "Live" : "Reconnecting"} />
        {page.channel.topic && <span className="o-topic muted small">{page.channel.topic}</span>}
        <button className="btn small ghost" type="button" onClick={() => {
          const next = !hideDeleted;
          setHideDeleted(next);
          try {
            localStorage.setItem("syke.hideDeleted", next ? "1" : "0");
          } catch {
            /* private mode */
          }
        }}>{hideDeleted ? "Show deleted" : "Hide deleted"}</button>
      </div>
      <div className="o-pane" ref={pane} onScroll={(e) => {
        const el = e.currentTarget;
        if (el.scrollTop < 150) loadOlder();
        stuck.current = atBottom();
        if (stuck.current) setUnseen(0);
      }}>
        <div ref={inner}>
        {messages.length === 0 && <p className="muted o-empty">No messages yet.</p>}
        {messages.map((m, i) => (
          <div key={m.id}>
            <MessageItem m={m} prev={messages[i - 1] ?? null} channels={channels} guildId={gid} show={show}
              onReply={page.channel.canSend ? setReplying : undefined} onJump={jump} onReactions={showReactions}
              hideDeleted={hideDeleted} />
            {reacted?.message.id === m.id && (
              <div className="o-rx-panel">
                {reacted.groups.length === 0 && <p className="muted small">No reactions.</p>}
                {reacted.groups.map((g, j) => (
                  <div key={j} className="o-rx-group">
                    <span className="o-rx-emoji">{g.url ? <img src={g.url} alt={g.emoji} width={20} height={20} /> : g.emoji} {g.count}</span>
                    <span className="o-rx-users">
                      {g.users.map((u) => <Link key={u.id} to={`/owner/servers/${gid}/members/${u.id}`}><Ava person={u} size={18} /> {u.name}</Link>)}
                      {g.count > g.users.length && <span className="muted small">+{g.count - g.users.length} more</span>}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
        </div>
      </div>
      {(unseen > 0 || around) && (
        <button className="o-jump" type="button" onClick={() => {
          if (around) navigate(`/owner/servers/${gid}/channels/${cid}`);
          else {
            toBottom();
            setUnseen(0);
          }
        }}>{unseen ? `${unseen} new message${unseen === 1 ? "" : "s"} · ` : ""}Jump to present</button>
      )}
      {page.channel.canSend ? (
        <form className="o-composer" onSubmit={send}>
          {replying && (
            <p className="o-replying">Replying to <strong>{replying.author.name}</strong>
              <label><input type="checkbox" checked={ping} onChange={(e) => setPing(e.target.checked)} /> @mention</label>
              <button type="button" className="icon-btn" aria-label="Cancel the reply" onClick={() => setReplying(null)}>
                <X size={15} aria-hidden="true" /></button>
            </p>
          )}
          {sendError && <p className="o-send-error" role="alert">{sendError}</p>}
          <div className="o-compose-row">
            <textarea rows={1} maxLength={2000} value={text} placeholder={`Message #${page.channel.name} as SYKE`}
              aria-label={`Message #${page.channel.name} as SYKE`} onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }} />
            <button className="btn" type="submit" disabled={sending || !text.trim()} aria-label="Send">
              <Send size={16} aria-hidden="true" />
            </button>
          </div>
        </form>
      ) : <p className="o-composer muted small">SYKE can't send messages in this channel.</p>}
    </>
  );
}

