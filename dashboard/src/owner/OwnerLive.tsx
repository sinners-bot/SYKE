import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Pause, Play, Trash2 } from "lucide-react";
import { api, type OFeedItem } from "../api";
import { Markdown } from "../ui/discord";
import { Ava, clock } from "./Message";

const KINDS = [
  ["msg", "Messages"], ["edit", "Edits"], ["del", "Deletes"], ["rx", "Reactions"],
  ["join", "Joins"], ["leave", "Leaves"], ["voice", "Voice"],
] as const;
const KEEP = 600;

export default function OwnerLive() {
  const { gid } = useParams();
  const [items, setItems] = useState<OFeedItem[]>([]);
  const [guilds, setGuilds] = useState<{ id: string; name: string }[]>([]);
  const [channels, setChannels] = useState<{ id: string; name: string }[]>([]);
  const [on, setOn] = useState<string[]>(KINDS.map(([k]) => k));
  const [where, setWhere] = useState("");
  const [text, setText] = useState("");
  const [paused, setPaused] = useState(false);
  const [live, setLive] = useState(true);
  const seq = useRef(0);
  const pausedRef = useRef(false);
  const navigate = useNavigate();
  pausedRef.current = paused;

  useEffect(() => {
    let stop = false;
    seq.current = 0;
    setItems([]);
    const tick = async () => {
      if (stop || document.hidden || pausedRef.current) return;
      try {
        const r = await api.owner.live(gid ?? null, seq.current);
        seq.current = r.seq;
        setGuilds(r.guilds);
        setChannels(r.channels);
        setLive(true);
        if (r.events.length) setItems((now) => [...r.events.slice().reverse(), ...now].slice(0, KEEP));
      } catch {
        setLive(false);
      }
    };
    tick();
    const t = window.setInterval(tick, 3000);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, [gid]);

  const q = text.trim().toLowerCase();
  const shown = items.filter((i) => on.includes(i.kind)
    && (!where || (gid ? i.channel?.id === where : i.guild.id === where))
    && (!q || JSON.stringify([i.user?.name, i.message?.content, i.before, i.quote?.content, i.quote?.author, i.place])
      .toLowerCase().includes(q)));
  const minute = items.filter((i) => i.at > Date.now() / 1000 - 60).length;
  const scope = gid ? guilds.find((g) => g.id === gid)?.name ?? "this server" : "every server";

  return (
    <>
      <header className="page-head o-head-row">
        <div>
          <Link className="back" to={gid ? `/owner/servers/${gid}` : "/owner"}>{gid ? scope : "Every server"}</Link>
          <h1 className="page-title"><span className={`o-live${live && !paused ? " on" : ""}`} aria-hidden="true" /> Live · {scope}</h1>
          <p className="page-lede">Messages, edits, deletes, reactions, joins, leaves and voice changes, as they happen.
            {minute > 0 && ` ${minute} in the last minute.`}</p>
        </div>
        {gid && <div className="page-actions"><Link className="btn ghost" to="/owner/live">All servers</Link></div>}
      </header>
      <div className="o-live-bar">
        <select value={where} onChange={(e) => setWhere(e.target.value)} aria-label={gid ? "Channel" : "Server"}>
          <option value="">{gid ? "All channels" : "All servers"}</option>
          {(gid ? channels : guilds).map((x) => <option key={x.id} value={x.id}>{gid ? `#${x.name}` : x.name}</option>)}
        </select>
        <input type="search" placeholder="Filter by text or name" value={text} onChange={(e) => setText(e.target.value)}
          aria-label="Filter the feed" />
        <button className="btn small ghost" type="button" onClick={() => setPaused(!paused)}>
          {paused ? <><Play size={15} aria-hidden="true" /> Resume</> : <><Pause size={15} aria-hidden="true" /> Pause</>}
        </button>
        <button className="btn small ghost" type="button" onClick={() => setItems([])}>
          <Trash2 size={15} aria-hidden="true" /> Clear</button>
      </div>
      <div className="o-live-kinds" role="group" aria-label="What to show">
        {KINDS.map(([k, label]) => (
          <label key={k} className={`o-chip${on.includes(k) ? " on" : ""}`}>
            <input type="checkbox" checked={on.includes(k)}
              onChange={() => setOn(on.includes(k) ? on.filter((x) => x !== k) : [...on, k])} /> {label}
          </label>
        ))}
      </div>
      {shown.length === 0 && <p className="note">Waiting for activity. New messages, edits, deletes, reactions, joins and
        voice changes show up here the moment they happen.</p>}
      <ol className="o-feed">
        {shown.map((i) => (
          <li key={`${i.seq}-${i.kind}-${i.message?.id ?? i.messageId ?? i.at}`} className={`o-feed-item k-${i.kind}`}>
            <p className="o-feed-head">
              <span className="o-feed-kind">{KINDS.find(([k]) => k === i.kind)?.[1] ?? i.kind}</span>
              {!gid && <Link to={`/owner/servers/${i.guild.id}/live`}>{i.guild.name}</Link>}
              {i.channel && i.kind !== "voice" && (
                <button type="button" className="linkish" onClick={() => navigate(`/owner/servers/${i.guild.id}/channels/${i.channel!.id}`
                  + (i.message?.id || i.messageId ? `?to=${i.message?.id ?? i.messageId}` : ""))}>#{i.channel.name}</button>
              )}
              <time className="muted small">{clock(i.at)}</time>
            </p>
            <Body item={i} />
          </li>
        ))}
      </ol>
    </>
  );
}

function Body({ item: i }: { item: OFeedItem }) {
  const who = i.user && (
    <Link className="o-feed-who" to={`/owner/servers/${i.guild.id}/members/${i.user.id}`}>
      <Ava person={i.user} size={20} /> <strong style={{ color: i.user.colour ?? undefined }}>{i.user.name}</strong>
    </Link>
  );
  const quote = i.quote ? (
    <blockquote className="o-feed-quote"><Ava person={{ name: i.quote.author, avatar: i.quote.avatar }} size={18} />
      <strong>{i.quote.author}</strong> {i.quote.content || <em className="muted">(no text)</em>}
      {i.quote.attachments > 0 && <span className="muted"> · 📎 {i.quote.attachments}</span>}</blockquote>
  ) : <blockquote className="o-feed-quote muted">a message SYKE never saw</blockquote>;
  if (i.kind === "msg" || i.kind === "edit") {
    return (
      <div className="o-feed-body">
        {who}
        {i.kind === "edit" && <p className="o-feed-old"><span className="muted">before:</span> {i.before ? <s>{i.before}</s> : "not remembered"}</p>}
        <div className="o-feed-text">{i.message?.content ? <Markdown text={i.message.content} /> : <em className="muted">(no text)</em>}
          {!!i.message?.attachments && <span className="muted"> · 📎 {i.message.attachments}</span>}
          {!!i.message?.embeds && <span className="muted"> · embed</span>}</div>
      </div>
    );
  }
  if (i.kind === "del") return <div className="o-feed-body">{i.purge && i.purge > 1 && <p className="muted small">Purged {i.purge} messages</p>}{quote}</div>;
  if (i.kind === "rx") {
    return (
      <div className="o-feed-body">
        <p>{who} {i.verb} {i.emoji?.url ? <img src={i.emoji.url} alt={i.emoji.name} width={18} height={18} /> : i.emoji?.name}
          {" "}on {i.quote ? `${i.quote.author}'s message` : "a message"}</p>
        {i.quote && quote}
      </div>
    );
  }
  if (i.kind === "join") return <p className="o-feed-body">{who} joined{i.age != null && <span className="muted"> · account {i.age} days old</span>}</p>;
  if (i.kind === "leave") return <p className="o-feed-body">{who} left</p>;
  return <p className="o-feed-body">{who} {i.moved_from ? `moved from ${i.moved_from} to` : i.what} <strong>{i.place}</strong></p>;
}
