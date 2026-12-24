import { Fragment, useState, type ReactNode } from "react";
import { ChevronDown, ImageOff } from "lucide-react";
import type { Control } from "../api";

/** What mentions in a message point at, so the preview can show names instead of numbers. */
export type MentionCtx = {
  roles: Map<string, { name: string; colour: string | null }>;
  channels: Map<string, string>;
  users?: Map<string, string>;
};

const EMPTY_CTX: MentionCtx = { roles: new Map(), channels: new Map() };

const INLINE = new RegExp(
  [
    String.raw`\*\*([\s\S]+?)\*\*`, // 1 bold
    String.raw`__([\s\S]+?)__`, // 2 underline
    String.raw`~~([\s\S]+?)~~`, // 3 strike
    String.raw`\|\|([\s\S]+?)\|\|`, // 4 spoiler
    "`([^`\\n]+?)`", // 5 code
    String.raw`\*([^*\n]+?)\*`, // 6 italic
    String.raw`(?<![\w])_([^_\n]+?)_(?![\w])`, // 7 italic
    String.raw`\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)`, // 8, 9 masked link
    String.raw`<@&(\d+)>`, // 10 role
    String.raw`<@!?(\d+)>`, // 11 user
    String.raw`<#(\d+)>`, // 12 channel
    String.raw`<(a?):(\w+):(\d+)>`, // 13, 14, 15 custom emoji
    String.raw`<t:(-?\d+)(?::([tTdDfFR]))?>`, // 16, 17 timestamp
    String.raw`(https?:\/\/[^\s<]+[^\s<.,:;"')\]])`, // 18 bare link
  ].join("|"),
  "g",
);

function time(unix: number, style: string | undefined): string {
  const d = new Date(unix * 1000);
  if (style === "R") {
    const mins = Math.round((d.getTime() - Date.now()) / 60000);
    const abs = Math.abs(mins);
    const text = abs < 60 ? `${abs} minutes` : abs < 1440 ? `${Math.round(abs / 60)} hours` : `${Math.round(abs / 1440)} days`;
    return mins >= 0 ? `in ${text}` : `${text} ago`;
  }
  if (style === "t" || style === "T") return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (style === "d" || style === "D") return d.toLocaleDateString();
  return d.toLocaleString([], { dateStyle: "long", timeStyle: "short" });
}

function inline(text: string, ctx: MentionCtx, key = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    const k = `${key}-${n++}`;
    if (m[1] !== undefined) out.push(<strong key={k}>{inline(m[1], ctx, k)}</strong>);
    else if (m[2] !== undefined) out.push(<u key={k}>{inline(m[2], ctx, k)}</u>);
    else if (m[3] !== undefined) out.push(<s key={k}>{inline(m[3], ctx, k)}</s>);
    else if (m[4] !== undefined) out.push(<Spoiler key={k}>{inline(m[4], ctx, k)}</Spoiler>);
    else if (m[5] !== undefined) out.push(<code key={k} className="dm-code">{m[5]}</code>);
    else if (m[6] !== undefined) out.push(<em key={k}>{inline(m[6], ctx, k)}</em>);
    else if (m[7] !== undefined) out.push(<em key={k}>{inline(m[7], ctx, k)}</em>);
    else if (m[8] !== undefined) out.push(<a key={k} className="dm-link" href={m[9]} target="_blank" rel="noreferrer">{inline(m[8], ctx, k)}</a>);
    else if (m[10] !== undefined) {
      const role = ctx.roles.get(m[10]);
      out.push(
        <span key={k} className="dm-mention" style={role?.colour ? { color: role.colour, background: `${role.colour}26` } : undefined}>
          @{role?.name ?? "unknown-role"}
        </span>,
      );
    } else if (m[11] !== undefined) out.push(<span key={k} className="dm-mention">@{ctx.users?.get(m[11]) ?? "member"}</span>);
    else if (m[12] !== undefined) out.push(<span key={k} className="dm-mention"># {ctx.channels.get(m[12]) ?? "unknown"}</span>);
    else if (m[15] !== undefined) {
      out.push(
        <img key={k} className="dm-emoji" alt={`:${m[14]}:`} title={`:${m[14]}:`}
          src={`https://cdn.discordapp.com/emojis/${m[15]}.${m[13] ? "gif" : "webp"}?size=48`} />,
      );
    } else if (m[16] !== undefined) out.push(<span key={k} className="dm-time">{time(Number(m[16]), m[17])}</span>);
    else if (m[18] !== undefined) out.push(<a key={k} className="dm-link" href={m[18]} target="_blank" rel="noreferrer">{m[18]}</a>);
    last = at + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function Spoiler({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <span className={`dm-spoiler${open ? " open" : ""}`} onClick={() => setOpen(true)} role="button" tabIndex={0}
      onKeyDown={(e) => e.key === "Enter" && setOpen(true)}>
      {children}
    </span>
  );
}

/** Discord's markdown: headings, -# small text, quotes, lists, code blocks and the inline styles. */
export function Markdown({ text, ctx = EMPTY_CTX }: { text: string; ctx?: MentionCtx }) {
  const blocks: ReactNode[] = [];
  const parts = text.split(/```(?:\w*\n)?([\s\S]*?)```/g);
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      blocks.push(<pre key={`c${i}`} className="dm-pre">{part.replace(/\n$/, "")}</pre>);
      return;
    }
    const lines = part.split("\n");
    let quote: string[] = [];
    let list: string[] = [];
    const flush = (k: string) => {
      if (quote.length) {
        blocks.push(<blockquote key={`q${k}`} className="dm-quote">{quote.map((l, j) => <Fragment key={j}>{j > 0 && <br />}{inline(l, ctx, `q${k}${j}`)}</Fragment>)}</blockquote>);
        quote = [];
      }
      if (list.length) {
        blocks.push(<ul key={`l${k}`} className="dm-list">{list.map((l, j) => <li key={j}>{inline(l, ctx, `l${k}${j}`)}</li>)}</ul>);
        list = [];
      }
    };
    let para: string[] = [];
    const flushPara = (k: string) => {
      if (para.length) {
        blocks.push(<p key={`p${k}`} className="dm-p">{para.map((l, j) => <Fragment key={j}>{j > 0 && <br />}{inline(l, ctx, `p${k}${j}`)}</Fragment>)}</p>);
        para = [];
      }
    };
    lines.forEach((line, j) => {
      const k = `${i}-${j}`;
      const quoted = /^>\s?(.*)$/.exec(line);
      const item = /^\s*[-*]\s+(.*)$/.exec(line);
      const heading = /^(#{1,3})\s+(.+)$/.exec(line);
      const small = /^-#\s+(.+)$/.exec(line);
      if (quoted && !line.startsWith(">>>")) {
        flushPara(k);
        if (list.length) flush(k);
        quote.push(quoted[1]);
        return;
      }
      if (small) {
        flushPara(k);
        flush(k);
        blocks.push(<p key={`s${k}`} className="dm-small">{inline(small[1], ctx, `s${k}`)}</p>);
        return;
      }
      if (item) {
        flushPara(k);
        if (quote.length) flush(k);
        list.push(item[1]);
        return;
      }
      if (heading) {
        flushPara(k);
        flush(k);
        const Tag = (`h${heading[1].length + 2}`) as "h3" | "h4" | "h5";
        blocks.push(<Tag key={`h${k}`} className={`dm-h dm-h${heading[1].length}`}>{inline(heading[2], ctx, `h${k}`)}</Tag>);
        return;
      }
      flush(k);
      if (line.trim() === "") {
        flushPara(k);
        if (j > 0 && j < lines.length - 1) blocks.push(<span key={`b${k}`} className="dm-gap" />);
        return;
      }
      para.push(line);
    });
    flushPara(`${i}-end`);
    flush(`${i}-end`);
  });
  return <>{blocks}</>;
}

/** A picture in the preview that says so when Discord couldn't show it either. */
function Picture({ src, className, alt = "" }: { src: string; className: string; alt?: string }) {
  const [broken, setBroken] = useState<string | null>(null);
  if (broken === src) {
    return (
      <span className={`${className} dm-broken`} role="img" aria-label="This picture didn't load">
        <ImageOff size={18} aria-hidden="true" />
        <span>Didn't load. Discord won't show it either.</span>
      </span>
    );
  }
  return <img className={className} src={src} alt={alt} loading="lazy" onError={() => setBroken(src)} />;
}

export type PreviewParts = {
  kind: "embed" | "card";
  content?: string;
  author?: string;
  timestamp?: boolean;
  colour: string;
  title: string;
  text: string;
  image: string | null;
  thumbnail: string | null;
  footer: string | null;
  fields?: { name: string; value: string }[];
  extra?: ReactNode;
  controls: Control[];
};

const STYLE: Record<string, string> = { primary: "primary", success: "success", danger: "danger", secondary: "secondary" };

function Controls({ controls }: { controls: Control[] }) {
  if (!controls.length) return null;
  const reactions = controls.filter((c) => c.type === "reaction");
  const selects = controls.filter((c) => c.type === "select");
  const buttons = controls.filter((c) => c.type === "button");
  return (
    <div className="dc-controls">
      {selects.map((c, i) => (
        <span key={`s${i}`} className="dc-select">
          <span>{c.label}</span>
          <ChevronDown size={18} aria-hidden="true" />
        </span>
      ))}
      {buttons.length > 0 && (
        <div className="dc-buttons">
          {buttons.slice(0, 25).map((c, i) => (
            <span key={`b${i}`} className={`dc-btn ${STYLE[c.style ?? "secondary"] ?? "secondary"}`}>
              {c.emoji && <Emoji value={c.emoji} />}
              {c.label}
              {c.style === "link" && <span aria-hidden="true"> ↗</span>}
            </span>
          ))}
        </div>
      )}
      {reactions.length > 0 && (
        <div className="dc-reactions">
          {reactions.map((c, i) => (
            <span key={`r${i}`} className="dc-reaction"><Emoji value={c.emoji ?? ""} /> 1</span>
          ))}
        </div>
      )}
    </div>
  );
}

function Emoji({ value }: { value: string }) {
  const custom = /^<(a?):(\w+):(\d+)>$/.exec(value);
  if (custom) {
    return <img className="dm-emoji" alt={`:${custom[2]}:`} src={`https://cdn.discordapp.com/emojis/${custom[3]}.${custom[1] ? "gif" : "webp"}?size=48`} />;
  }
  return <span className="dc-emoji">{value}</span>;
}

/** One message from SYKE as Discord shows it: an embed with buttons under it, or a card with them inside. */
export function DiscordPreview({ parts, ctx, avatar }: { parts: PreviewParts; ctx?: MentionCtx; avatar?: string }) {
  const { kind, colour, title, text, image, thumbnail, footer } = parts;
  return (
    <div className="dc-msg">
      <img className="dc-avatar" src={avatar ?? "/icon-192.png"} alt="" />
      <div className="dc-main">
        <p className="dc-name">
          SYKE <span className="dc-app">APP</span> <span className="dc-when">Today at {new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
        </p>
        {parts.content && <div className="dc-content"><Markdown text={parts.content} ctx={ctx} /></div>}
        {kind === "embed" ? (
          <>
            {(title || text || image || thumbnail || footer || parts.author || (parts.fields ?? []).length > 0) && (
            <div className="dc-embed" style={{ borderLeftColor: colour }}>
              <div className="dc-embed-body">
                {parts.author && <p className="dc-author">{parts.author}</p>}
                {title && <p className="dc-embed-title"><Markdown text={title} ctx={ctx} /></p>}
                {text && <div className="dc-embed-text"><Markdown text={text} ctx={ctx} /></div>}
                {parts.fields && parts.fields.length > 0 && (
                  <div className="dc-fields">
                    {parts.fields.map((f, i) => (
                      <div key={i} className="dc-field">
                        <p className="dc-fname"><Markdown text={f.name} ctx={ctx} /></p>
                        <div className="dc-fvalue"><Markdown text={f.value} ctx={ctx} /></div>
                      </div>
                    ))}
                  </div>
                )}
                {parts.extra}
              </div>
              {thumbnail && <Picture className="dc-thumb" src={thumbnail} />}
              {image && <Picture className="dc-image" src={image} />}
              {(footer || parts.timestamp) && <p className="dc-footer">{[footer, parts.timestamp ? "Today" : ""].filter(Boolean).join(" • ")}</p>}
            </div>
            )}
            <Controls controls={parts.controls} />
          </>
        ) : (
          <div className="dc-card" style={{ borderLeftColor: colour }}>
            <div className={thumbnail ? "dc-section" : undefined}>
              <div className="dc-card-text">
                {title && <h3 className="dm-h dm-h2">{inline(title, ctx ?? EMPTY_CTX, "t")}</h3>}
                {text && <Markdown text={text} ctx={ctx} />}
              </div>
              {thumbnail && <Picture className="dc-card-thumb" src={thumbnail} />}
            </div>
            {image && <Picture className="dc-gallery" src={image} />}
            {parts.extra}
            {parts.controls.length > 0 && (
              <>
                {!parts.extra && <hr className="dc-sep" />}
                <Controls controls={parts.controls} />
              </>
            )}
            {footer && <p className="dm-small">{footer}</p>}
          </div>
        )}
      </div>
    </div>
  );
}
