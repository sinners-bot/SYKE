import { useMemo, useState, type FormEvent } from "react";
import { Ban, ExternalLink, Plus, Search, Star, Trash2, Undo2 } from "lucide-react";
import { api, type Lines, type Yap, type YapChannel } from "../api";
import { useServer } from "../layout/ServerLayout";
import {
  Card, Empty, Failed, Hint, Note, PageHead, Segmented, Skeleton, Tabs, Toggle, type Notice, fmt, useLoad,
} from "../ui/kit";

type Saved = Promise<Yap>;

export default function YapPage() {
  const { detail } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.yap(id), [id]);
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState("");

  async function run(key: string, work: () => Saved, done?: string) {
    setBusy(key);
    try {
      setData(await work());
      if (done) setNote({ ok: true, text: done });
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function feature(key: "yap" | "chat", on: boolean) {
    setBusy(key);
    try {
      await api.setFeatures(id, { [key]: on });
      setData(await api.yap(id));
      setNote({ ok: true, text: `${key === "yap" ? "Yap" : "Answers"} ${on ? "on" : "off"}.` });
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <PageHead title="Yap and personality"
        lede="Where SYKE talks, how often, how far it goes, and what it's allowed to say." />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={8} />}
      {data && (
        <>
          <Card>
            <div className="switch-rows">
              <SwitchRow label="Yap" about="SYKE jumps into chat on its own in the channels below."
                on={data.on} busy={busy === "yap"} onChange={(v) => feature("yap", v)} />
              <SwitchRow label="Answers" about="SYKE replies when someone pings it or replies to it, anywhere."
                on={data.answers} busy={busy === "chat"} onChange={(v) => feature("chat", v)} />
            </div>
            <p className="muted small">
              SYKE has learned from {fmt(data.corpus.messages)} messages by {fmt(data.corpus.members)} members in{" "}
              {data.corpus.tracked} watched channel{data.corpus.tracked === 1 ? "" : "s"}.
            </p>
          </Card>
          <Levels data={data} busy={busy} run={run} id={id} />
          <Channels data={data} busy={busy} run={run} id={id} />
          <Card title="Habits" sub="The little things that make it feel like a person. All on by default.">
            <div className="switch-rows">
              {data.habits.map((h) => (
                <SwitchRow key={h.key} label={h.name} about={h.about} on={h.on} busy={busy === `habit-${h.key}`}
                  onChange={(v) => run(`habit-${h.key}`, () => api.setYap(id, { habits: { [h.key]: v } }))} />
              ))}
            </div>
          </Card>
          <Library data={data} run={run} busy={busy} id={id} />
        </>
      )}
    </>
  );
}

function SwitchRow({ label, about, on, busy, onChange }: {
  label: string; about: string; on: boolean; busy?: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <div className="switch-row">
      <div>
        <p className="switch-label">{label}</p>
        <p className="muted small">{about}</p>
      </div>
      <Toggle on={on} label={label} busy={busy} onChange={onChange} />
    </div>
  );
}

function Levels({ data, busy, run, id }: { data: Yap; busy: string; run: (k: string, w: () => Saved, d?: string) => void;
  id: string }) {
  const [talkNow, setTalkNow] = useState(data.talk);
  const talk = data.talk_levels[talkNow];
  const commit = () => talkNow !== data.talk && run("talk", () => api.setYap(id, { talk: talkNow }),
    `Talkative: ${data.talk_levels[talkNow].name}.`);
  const freaky = data.freaky_levels[data.freaky];
  const edge = data.edge_levels[data.edge];
  return (
    <Card title="Voice" sub="Server-wide. A channel can have its own levels below.">
      <div className="level-block">
        <label className="field-label" htmlFor="talk">How talkative <b>{talkNow} · {talk?.name}</b></label>
        <input id="talk" className="range" type="range" min={0} max={data.talk_levels.length - 1} step={1}
          value={talkNow} disabled={busy === "talk"} onChange={(e) => setTalkNow(Number(e.target.value))}
          onPointerUp={commit} onKeyUp={commit} onBlur={commit} />
        <div className="range-ends" aria-hidden="true"><span>Silent</span><span>Nonstop</span></div>
        <p className="muted small">{talk?.about}</p>
      </div>
      <div className="level-block">
        <p className="field-label" id="freaky-l">How freaky</p>
        <Segmented label="How freaky" value={data.freaky} busy={busy === "freaky"}
          options={data.freaky_levels.map((l) => ({ value: l.n, label: l.name }))}
          onChange={(v) => run("freaky", () => api.setYap(id, { freaky: v }), `Freaky: ${data.freaky_levels[v].name}.`)} />
        <p className="muted small">{freaky?.about}</p>
      </div>
      <div className="level-block">
        <p className="field-label">How unhinged</p>
        <Segmented label="How unhinged" value={data.edge} busy={busy === "edge"}
          options={data.edge_levels.map((l) => ({ value: l.n, label: l.name }))}
          onChange={(v) => run("edge", () => api.setYap(id, { edge: v }), `Edge: ${data.edge_levels[v].name}.`)} />
        <p className="muted small">{edge?.about}</p>
      </div>
      <Hint>
        Freaky never applies in DMs or to anyone who said they're under 18, and full freaky mode only happens in
        channels Discord marks as age-restricted.
      </Hint>
    </Card>
  );
}

function Channels({ data, busy, run, id }: { data: Yap; busy: string;
  run: (k: string, w: () => Saved, d?: string) => void; id: string }) {
  const [query, setQuery] = useState("");
  const [all, setAll] = useState(false);
  const on = data.channels.filter((c) => c.on);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = q ? data.channels.filter((c) => c.name.includes(q)) : all ? data.channels : on;
    return list.slice(0, 120);
  }, [query, all, data.channels, on]);

  return (
    <Card title="Channels" sub={on.length ? `Yapping in ${on.length} channel${on.length === 1 ? "" : "s"}` :
      "Not yapping anywhere yet"}
      actions={<button type="button" className="btn small ghost" onClick={() => setAll((a) => !a)}>
        {all ? "Only yap channels" : "All channels"}</button>}>
      <div className="search">
        <Search size={16} aria-hidden="true" />
        <input type="search" placeholder="Find a channel" value={query} onChange={(e) => setQuery(e.target.value)}
          aria-label="Find a channel" />
      </div>
      {shown.length === 0 ? (
        <Empty title={query ? "No channel by that name" : "No yap channels yet"}>
          {query ? "Try another name." : "Show all channels and switch yap on in one or two busy ones."}
        </Empty>
      ) : (
        <ul className="channel-list">
          {shown.map((c) => <ChannelRow key={c.id} c={c} data={data} busy={busy} run={run} id={id} />)}
        </ul>
      )}
    </Card>
  );
}

function ChannelRow({ c, data, busy, run, id }: { c: YapChannel; data: Yap; busy: string;
  run: (k: string, w: () => Saved, d?: string) => void; id: string }) {
  const key = `ch-${c.id}`;
  const pick = (field: "talk" | "freaky" | "edge", raw: string) =>
    run(key, () => api.setYapChannel(id, c.id, { [field]: raw === "" ? null : Number(raw) }));
  return (
    <li className={`channel${c.on ? " on" : ""}`}>
      <div className="channel-top">
        <span className="channel-name">
          <span className="hash" aria-hidden="true">#</span>{c.name}
          {c.nsfw && <span className="chip">18+</span>}
          {c.category && <span className="muted small"> · {c.category}</span>}
        </span>
        <Toggle on={c.on} label={`Yap in #${c.name}`} busy={busy === key} disabled={!c.can_talk && !c.on}
          onChange={(v) => run(key, () => api.setYapChannel(id, c.id, { on: v }), `Yap ${v ? "on" : "off"} in #${c.name}.`)} />
      </div>
      {!c.can_talk && <p className="muted small">SYKE can't send messages here.</p>}
      {c.on && (
        <div className="channel-levels">
          <label>
            <span>Talkative</span>
            <select value={c.talk ?? ""} onChange={(e) => pick("talk", e.target.value)} disabled={busy === key}>
              <option value="">Server ({data.talk_levels[data.talk]?.name})</option>
              {data.talk_levels.map((l) => <option key={l.n} value={l.n}>{l.n} · {l.name}</option>)}
            </select>
          </label>
          <label>
            <span>Freaky</span>
            <select value={c.freaky ?? ""} onChange={(e) => pick("freaky", e.target.value)} disabled={busy === key}>
              <option value="">Server ({data.freaky_levels[data.freaky]?.name})</option>
              {data.freaky_levels.map((l) => <option key={l.n} value={l.n}>{l.name}</option>)}
            </select>
          </label>
          <label>
            <span>Unhinged</span>
            <select value={c.edge ?? ""} onChange={(e) => pick("edge", e.target.value)} disabled={busy === key}>
              <option value="">Server ({data.edge_levels[data.edge]?.name})</option>
              {data.edge_levels.map((l) => <option key={l.n} value={l.n}>{l.name}</option>)}
            </select>
          </label>
        </div>
      )}
    </li>
  );
}

const gifName = (url: string) => {
  const slug = url.split("?")[0].split("/").filter(Boolean).pop() ?? url;
  return slug.replace(/\.(gif|webp|mp4)$/i, "").replace(/-gif-\d+$|-\d+$/, "").replace(/[-_]+/g, " ").slice(0, 40)
    || "GIF";
};

type Section = "lines" | "gifs" | "stickers" | "mine";

function Library({ data, run, busy, id }: { data: Yap; busy: string;
  run: (k: string, w: () => Saved, d?: string) => void; id: string }) {
  const [tab, setTab] = useState<Section>("lines");
  return (
    <Card title="What SYKE says" sub="Remove anything you don't want repeated, and give it your own lines, GIFs and stickers.">
      <Tabs label="What SYKE says" value={tab} onChange={setTab} tabs={[
        { value: "lines", label: "Learned lines" },
        { value: "gifs", label: "GIFs", count: data.gifs.length },
        { value: "stickers", label: "Stickers", count: data.stickers.length },
        { value: "mine", label: "Your own", count: data.custom.lines.length + data.custom.gifs.length },
      ]} />
      {tab === "lines" && <LearnedLines id={id} />}
      {tab === "gifs" && (
        data.gifs.length === 0 ? <Empty title="No GIFs learned yet">SYKE picks up GIFs people post in watched channels.</Empty> : (
          <ul className="tiles">
            {data.gifs.map((g) => (
              <li key={g.url} className={g.blocked ? "tile blocked" : "tile"}>
                <span className="tile-name">{gifName(g.url)}</span>
                {g.added && <span className="chip">yours</span>}
                <span className="tile-actions">
                  <a className="icon-btn" href={g.url} target="_blank" rel="noreferrer" aria-label="Open the GIF">
                    <ExternalLink size={16} aria-hidden="true" />
                  </a>
                  <button type="button" className="btn small ghost" disabled={busy === g.url}
                    onClick={() => run(g.url, () => api.blockYap(id, { gif: g.url, unblock: g.blocked }),
                      g.blocked ? "SYKE can use that GIF again." : "SYKE won't use that GIF.")}>
                    {g.blocked ? <><Undo2 size={15} aria-hidden="true" /> Allow</> : <><Ban size={15} aria-hidden="true" /> Ban</>}
                  </button>
                </span>
              </li>
            ))}
          </ul>
        )
      )}
      {tab === "stickers" && (
        data.stickers.length === 0 ? <Empty title="This server has no stickers" /> : (
          <ul className="sticker-grid">
            {data.stickers.map((s) => (
              <li key={s.id} className={s.blocked ? "blocked" : undefined}>
                <img src={s.url} alt="" width={72} height={72} loading="lazy" />
                <span className="tile-name">{s.name}</span>
                <span className="tile-actions">
                  <button type="button" className={`icon-btn${s.added ? " lit" : ""}`} disabled={busy === s.id}
                    aria-pressed={s.added} aria-label={`Favourite ${s.name}`}
                    onClick={() => run(s.id, () => (s.added ? api.removeYap(id, "stickers", s.id) : api.addYap(id, "stickers", s.id)),
                      s.added ? "Not a favourite any more." : "SYKE will use that sticker more.")}>
                    <Star size={16} aria-hidden="true" />
                  </button>
                  <button type="button" className={`icon-btn${s.blocked ? " lit-bad" : ""}`} disabled={busy === s.id}
                    aria-pressed={s.blocked} aria-label={`Ban ${s.name}`}
                    onClick={() => run(s.id, () => api.blockYap(id, { sticker: s.id, unblock: s.blocked }),
                      s.blocked ? "SYKE can send that sticker again." : "SYKE won't send that sticker.")}>
                    <Ban size={16} aria-hidden="true" />
                  </button>
                </span>
              </li>
            ))}
          </ul>
        )
      )}
      {tab === "mine" && <Mine data={data} run={run} busy={busy} id={id} />}
    </Card>
  );
}

function LearnedLines({ id }: { id: string }) {
  const [query, setQuery] = useState("");
  const [asked, setAsked] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, setData, error, reload } = useLoad<Lines>(() => api.lines(id, asked, offset), [id, asked, offset]);
  const [gone, setGone] = useState<string[]>([]);

  async function forget(mid: string) {
    setGone((g) => [...g, mid]);
    try {
      await api.forgetLine(id, mid);
    } catch {
      setGone((g) => g.filter((x) => x !== mid));
    }
  }

  function search(e: FormEvent) {
    e.preventDefault();
    setOffset(0);
    setAsked(query);
  }

  return (
    <div className="lines">
      <form className="search" onSubmit={search} role="search">
        <Search size={16} aria-hidden="true" />
        <input type="search" placeholder="Search what people said" value={query}
          onChange={(e) => setQuery(e.target.value)} aria-label="Search learned lines" />
        <button className="btn small" type="submit">Search</button>
      </form>
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={4} />}
      {data && data.lines.length === 0 && (
        <Empty title={asked ? "Nothing matches" : "Nothing learned yet"}>
          {asked ? "Try another word." : "SYKE learns from channels it watches (!track #channel)."}
        </Empty>
      )}
      {data && data.lines.length > 0 && (
        <>
          <ul className="line-list">
            {data.lines.filter((l) => !gone.includes(l.id)).map((l) => (
              <li key={l.id}>
                <span className="line-text">{l.text}</span>
                <span className="muted small">{l.author}</span>
                <button className="icon-btn" type="button" onClick={() => forget(l.id)}
                  aria-label={`Never say “${l.text.slice(0, 40)}”`} title="Never say this">
                  <Trash2 size={16} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
          <div className="pager">
            <button className="btn small ghost" type="button" disabled={offset === 0}
              onClick={() => { setData(null); setOffset(Math.max(0, offset - 40)); }}>Newer</button>
            <button className="btn small ghost" type="button" disabled={!data.more}
              onClick={() => { setData(null); setOffset(offset + 40); }}>Older</button>
          </div>
        </>
      )}
    </div>
  );
}

function Mine({ data, run, busy, id }: { data: Yap; busy: string;
  run: (k: string, w: () => Saved, d?: string) => void; id: string }) {
  const [line, setLine] = useState("");
  const [gif, setGif] = useState("");
  return (
    <div className="mine">
      <form className="add-row" onSubmit={(e) => {
        e.preventDefault();
        if (line.trim()) run("add-line", () => api.addYap(id, "lines", line), "Added. SYKE may say it now and then.");
        setLine("");
      }}>
        <label className="sr-only" htmlFor="add-line">A line for SYKE</label>
        <input id="add-line" maxLength={300} placeholder="A line SYKE can say, like “who invited bro”" value={line}
          onChange={(e) => setLine(e.target.value)} />
        <button className="btn small" type="submit" disabled={!line.trim() || busy === "add-line"}>
          <Plus size={15} aria-hidden="true" /> Add line
        </button>
      </form>
      {data.custom.lines.length > 0 && (
        <ul className="line-list">
          {data.custom.lines.map((l) => (
            <li key={l}>
              <span className="line-text">{l}</span>
              <button className="icon-btn" type="button" aria-label={`Remove “${l.slice(0, 40)}”`}
                onClick={() => run(`rm-${l}`, () => api.removeYap(id, "lines", l))}>
                <Trash2 size={16} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form className="add-row" onSubmit={(e) => {
        e.preventDefault();
        if (gif.trim()) run("add-gif", () => api.addYap(id, "gifs", gif.trim()), "Added. SYKE may send it now and then.");
        setGif("");
      }}>
        <label className="sr-only" htmlFor="add-gif">A GIF link</label>
        <input id="add-gif" type="url" placeholder="A GIF link from Tenor, Giphy or Discord" value={gif}
          onChange={(e) => setGif(e.target.value)} />
        <button className="btn small" type="submit" disabled={!gif.trim() || busy === "add-gif"}>
          <Plus size={15} aria-hidden="true" /> Add GIF
        </button>
      </form>
      {data.custom.gifs.length > 0 && (
        <ul className="line-list">
          {data.custom.gifs.map((g) => (
            <li key={g}>
              <a className="line-text" href={g} target="_blank" rel="noreferrer">{gifName(g)}</a>
              <button className="icon-btn" type="button" aria-label="Remove this GIF"
                onClick={() => run(`rm-${g}`, () => api.removeYap(id, "gifs", g))}>
                <Trash2 size={16} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="muted small">Favourite stickers in the Stickers tab to have SYKE send them more.</p>
    </div>
  );
}
