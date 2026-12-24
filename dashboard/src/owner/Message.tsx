import { useState } from "react";
import { Copy, CornerUpLeft, ExternalLink, Hash, Paperclip } from "lucide-react";
import type { OAttachment, OComponent, OEmbed, OMessage, OPerson } from "../api";
import { Markdown, type MentionCtx } from "../ui/discord";

export type Lightbox = { url: string; type: "image" | "video"; open?: string } | null;

export function mentionCtx(m: { mentions?: OMessage["mentions"] }, channels?: Map<string, string>): MentionCtx {
  const mentions = m.mentions ?? { users: {}, roles: {}, channels: {} };
  return {
    users: new Map(Object.entries(mentions.users)),
    roles: new Map(Object.entries(mentions.roles)),
    channels: new Map([...(channels ?? new Map()), ...Object.entries(mentions.channels)]),
  };
}

export function clock(unix: number): string {
  const d = new Date(unix * 1000);
  const now = new Date();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return `Today at ${time}`;
  const yesterday = new Date(now.getTime() - 86_400_000);
  if (d.toDateString() === yesterday.toDateString()) return `Yesterday at ${time}`;
  return `${d.toLocaleDateString()} ${time}`;
}

export function Ava({ person, size = 40 }: { person: Pick<OPerson, "avatar" | "name"> | null; size?: number }) {
  if (person?.avatar) return <img className="o-ava" src={person.avatar} alt="" width={size} height={size} loading="lazy" />;
  return <span className="o-ava blank" style={{ width: size, height: size }} aria-hidden="true">
    {(person?.name ?? "?").slice(0, 1).toUpperCase()}</span>;
}

function Attachment({ a, show }: { a: OAttachment; show: (l: Lightbox) => void }) {
  if (a.type === "image") {
    return (
      <button type="button" className={`o-att img${a.spoiler ? " spoiler" : ""}`} onClick={() => show({ url: a.url, type: "image" })}
        aria-label={`Open ${a.name}`}>
        <img src={a.url} alt={a.name} loading="lazy" />
      </button>
    );
  }
  if (a.type === "video") return <video className="o-att media" src={a.url} controls preload="metadata" />;
  if (a.type === "audio") {
    return <div className="o-att audio"><span>{a.name}</span><audio src={a.url} controls preload="none" /></div>;
  }
  return (
    <a className="o-att file" href={a.url} target="_blank" rel="noreferrer">
      <Paperclip size={18} aria-hidden="true" />
      <span>{a.name}<span className="muted small">{a.size ? ` · ${Math.max(1, Math.round(a.size / 1024))} KB` : ""}</span></span>
    </a>
  );
}

function Embed({ e, ctx, show }: { e: OEmbed; ctx: MentionCtx; show: (l: Lightbox) => void }) {
  const media = e.type === "gifv" || e.type === "video" || e.type === "image";
  if (media && !e.title && !e.description) {
    const url = e.thumbnail || e.image;
    if (!url) return null;
    if (e.type === "gifv" && e.video) return <video className="o-att media" src={e.video} autoPlay loop muted playsInline />;
    return (
      <button type="button" className="o-att img" onClick={() => show({ url, type: "image", open: e.url ?? undefined })}>
        <img src={url} alt="" loading="lazy" />
      </button>
    );
  }
  const big = e.image && !e.thumbnail;
  return (
    <div className="o-embed" style={{ borderLeftColor: e.colour ?? "#1e1f22" }}>
      <div className="o-embed-body">
        {e.provider && <p className="o-embed-provider">{e.provider}</p>}
        {e.author && (
          <p className="o-embed-author">
            {e.author.icon && <img src={e.author.icon} alt="" width={22} height={22} />}
            {e.author.url ? <a href={e.author.url} target="_blank" rel="noreferrer">{e.author.name}</a> : e.author.name}
          </p>
        )}
        {e.title && (
          <p className="o-embed-title">
            {e.url ? <a href={e.url} target="_blank" rel="noreferrer">{e.title}</a> : <Markdown text={e.title} ctx={ctx} />}
          </p>
        )}
        {e.description && <div className="o-embed-text"><Markdown text={e.description} ctx={ctx} /></div>}
        {e.fields.length > 0 && (
          <div className="o-fields">
            {e.fields.map((f, i) => (
              <div key={i} className={`o-field${f.inline ? " inline" : ""}`}>
                <p className="o-fname"><Markdown text={f.name} ctx={ctx} /></p>
                <div className="o-fvalue"><Markdown text={f.value} ctx={ctx} /></div>
              </div>
            ))}
          </div>
        )}
        {big && (
          <button type="button" className="o-embed-image" onClick={() => show({ url: e.image!, type: "image" })}>
            <img src={e.image!} alt="" loading="lazy" />
          </button>
        )}
        {(e.footer || e.timestamp) && (
          <p className="o-embed-footer">
            {e.footer?.icon && <img src={e.footer.icon} alt="" width={18} height={18} />}
            {[e.footer?.text, e.timestamp ? clock(e.timestamp) : null].filter(Boolean).join(" • ")}
          </p>
        )}
      </div>
      {e.thumbnail && !media && (
        <button type="button" className="o-embed-thumb" onClick={() => show({ url: e.thumbnail!, type: "image" })}>
          <img src={e.thumbnail} alt="" loading="lazy" />
        </button>
      )}
    </div>
  );
}

function Components({ items, ctx, show }: { items: OComponent[]; ctx: MentionCtx; show: (l: Lightbox) => void }) {
  if (!items.length) return null;
  const text = items.some((c) => c.kind === "text");
  return (
    <div className={text ? "o-card" : "o-controls"}>
      {items.map((c, i) => {
        if (c.kind === "text") return <div key={i} className="o-card-text"><Markdown text={c.text ?? ""} ctx={ctx} /></div>;
        if (c.kind === "separator") return <hr key={i} className="o-sep" />;
        if (c.kind === "image" && c.url) {
          return <button key={i} type="button" className="o-card-img" onClick={() => show({ url: c.url!, type: "image" })}>
            <img src={c.url} alt="" loading="lazy" /></button>;
        }
        if (c.kind === "select") return <span key={i} className="o-select">{c.label}</span>;
        return c.url ? (
          <a key={i} className="o-btn link" href={c.url} target="_blank" rel="noreferrer">{c.emoji} {c.label} ↗</a>
        ) : (
          <span key={i} className={`o-btn ${(c.style ?? "secondary").toLowerCase()}${c.disabled ? " off" : ""}`}>
            {c.emoji} {c.label}</span>
        );
      })}
    </div>
  );
}

export function MessageItem({ m, prev, channels, guildId, show, onReply, onJump, onReactions, hideDeleted }: {
  m: OMessage; prev: OMessage | null; channels?: Map<string, string>; guildId: string | null;
  show: (l: Lightbox) => void; onReply?: (m: OMessage) => void; onJump?: (id: string) => void;
  onReactions?: (m: OMessage) => void; hideDeleted?: boolean;
}) {
  const [copied, setCopied] = useState("");
  if (m.deleted && hideDeleted) return null;
  const grouped = !!prev && prev.author.id === m.author.id && !m.reply && !prev.reply && m.at - prev.at < 420 && !m.system;
  const ctx = mentionCtx(m, channels);
  const jumbo = /^(\s*(<a?:\w+:\d+>|\p{Extended_Pictographic}\uFE0F?)\s*){1,12}$/u.test(m.content);
  const link = `https://discord.com/channels/${guildId ?? "@me"}/${m.channel}/${m.id}`;
  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
      window.setTimeout(() => setCopied(""), 1500);
    } catch {
      setCopied("");
    }
  };
  const empty = !m.content && !m.attachments.length && !m.embeds.length && !m.stickers.length && !m.components.length
    && !m.forwards.length && !m.system;
  return (
    <article className={`o-msg${grouped ? " grouped" : ""}${m.deleted ? " deleted" : ""}`} data-mid={m.id}>
      {grouped ? <span className="o-gutter">{new Date(m.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
        : <Ava person={m.author} />}
      <div className="o-body">
        {m.reply && (
          <button type="button" className="o-reply" onClick={() => m.reply && onJump?.(m.reply.id)} disabled={!onJump}>
            <span aria-hidden="true">↳</span>
            {m.reply.author ? (
              <>
                <Ava person={m.reply.author} size={16} />
                <span className="o-reply-name" style={{ color: m.reply.author.colour ?? undefined }}>{m.reply.author.name}</span>
                <span className="o-reply-text">{m.reply.text || (m.reply.attachment ? "Click to see attachment" :
                  m.reply.embed ? "embed" : "(no text)")}</span>
              </>
            ) : <span className="o-reply-text muted">{m.reply.deleted ? "Original message was deleted" : "replying to a message"}</span>}
          </button>
        )}
        {!grouped && (
          <p className="o-head">
            <span className="o-name" style={{ color: m.author.colour ?? undefined }}>{m.author.name}</span>
            {m.author.bot && <span className="o-app">APP</span>}
            <time className="o-time">{clock(m.at)}</time>
            {m.deleted && <span className="o-deleted-tag">deleted</span>}
          </p>
        )}
        {grouped && m.deleted && <span className="o-deleted-tag">deleted</span>}
        {m.system && <p className="o-system">{m.system}</p>}
        {m.content && (
          <div className={`o-text${jumbo ? " jumbo" : ""}`}>
            <Markdown text={m.content} ctx={ctx} />
            {m.edited && <span className="o-edited" title={`Edited ${clock(m.edited)}`}>(edited)</span>}
          </div>
        )}
        {m.history && m.history.length > 0 && (
          <details className="o-history">
            <summary>Edit history ({m.history.length})</summary>
            {m.history.map((h, i) => <p key={i}>{h || "(no text)"}</p>)}
          </details>
        )}
        {empty && <p className="o-text muted">(no text content)</p>}
        {m.stickers.map((s, i) => s.url && <img key={i} className="o-sticker" src={s.url} alt={s.name} loading="lazy" />)}
        {m.attachments.length > 0 && <div className="o-atts">{m.attachments.map((a, i) => <Attachment key={i} a={a} show={show} />)}</div>}
        {m.embeds.map((e, i) => <Embed key={i} e={e} ctx={ctx} show={show} />)}
        <Components items={m.components} ctx={ctx} show={show} />
        {m.forwards.map((f, i) => (
          <div key={i} className="o-forward">
            <p className="o-forward-tag">↪ Forwarded</p>
            {f.content && <div className="o-text"><Markdown text={f.content} ctx={ctx} /></div>}
            {f.stickers.map((s, j) => s.url && <img key={j} className="o-sticker" src={s.url} alt={s.name} />)}
            {f.attachments.length > 0 && <div className="o-atts">{f.attachments.map((a, j) => <Attachment key={j} a={a} show={show} />)}</div>}
            {f.embeds.map((e, j) => <Embed key={j} e={e} ctx={ctx} show={show} />)}
          </div>
        ))}
        {m.reactions.length > 0 && (
          <div className="o-reactions">
            {m.reactions.map((r, i) => (
              <button key={i} type="button" className={`o-rx${r.me ? " me" : ""}`} onClick={() => onReactions?.(m)}
                disabled={!onReactions} title="See who reacted">
                {r.url ? <img src={r.url} alt={r.emoji} width={18} height={18} /> : <span>{r.emoji}</span>} {r.count}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="o-acts" role="toolbar" aria-label="Message actions">
        {onReply && !m.deleted && (
          <button type="button" onClick={() => onReply(m)} title="Reply as SYKE" aria-label="Reply as SYKE">
            <CornerUpLeft size={16} aria-hidden="true" />
          </button>
        )}
        <button type="button" onClick={() => copy(m.content, "text")} title={copied === "text" ? "Copied" : "Copy text"}
          aria-label="Copy text"><Copy size={16} aria-hidden="true" /></button>
        <button type="button" onClick={() => copy(m.id, "id")} title={copied === "id" ? "Copied" : "Copy message ID"}
          aria-label="Copy message ID"><Hash size={16} aria-hidden="true" /></button>
        <a href={link} target="_blank" rel="noreferrer" title="Open in Discord" aria-label="Open in Discord">
          <ExternalLink size={16} aria-hidden="true" />
        </a>
      </div>
    </article>
  );
}

export function LightboxView({ box, close, jump }: { box: Lightbox; close: () => void; jump?: string }) {
  if (!box) return null;
  return (
    <div className="o-lightbox" role="dialog" aria-modal="true" aria-label="Picture" onClick={close}
      onKeyDown={(e) => e.key === "Escape" && close()} tabIndex={-1}>
      <div className="o-lightbox-inner" onClick={(e) => e.stopPropagation()}>
        {box.type === "video" ? <video src={box.url} controls autoPlay /> : <img src={box.url} alt="" />}
        <p className="o-lightbox-bar">
          <a href={box.open ?? box.url} target="_blank" rel="noreferrer">Open original</a>
          {jump && <a href={jump}>Jump to message</a>}
          <button type="button" className="btn small ghost" onClick={close}>Close</button>
        </p>
      </div>
    </div>
  );
}
