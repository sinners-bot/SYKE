import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Download, Megaphone, Radio, RefreshCw, Search, Trash2, X } from "lucide-react";
import { api, type Done, type OMessage, type OServer } from "../api";
import { DiscordPreview } from "../ui/discord";
import { Card, Empty, Failed, Note, Skeleton, Stat, type Notice, ago, fmt, useLoad } from "../ui/kit";
import { Ava, LightboxView, MessageItem, type Lightbox } from "./Message";

function Head({ back, title, sub, actions }: { back?: { to: string; label: string }; title: ReactNode; sub?: ReactNode;
  actions?: ReactNode }) {
  return (
    <header className="page-head o-head-row">
      <div>
        {back && <Link className="back" to={back.to}>{back.label}</Link>}
        <h1 className="page-title">{title}</h1>
        {sub && <p className="page-lede">{sub}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

function Loading({ error, retry }: { error: string | null; retry: () => void }) {
  return error ? <Failed text={error} retry={retry} /> : <Skeleton rows={6} />;
}

// ── every server ───────────────────────────────────────────────────────────

export function OwnerHome() {
  const { data, error, reload } = useLoad(() => api.owner.servers(), []);
  const [find, setFind] = useState("");
  const list = (data?.servers ?? []).filter((s) => s.name.toLowerCase().includes(find.trim().toLowerCase()));
  return (
    <>
      <Head title={data ? `${data.count} server${data.count === 1 ? "" : "s"} · ${data.members.toLocaleString()} members`
        : "Owner panel"} sub={data ? `${data.hour.toLocaleString()} messages in the last hour, everywhere.` : undefined}
        actions={<>
          <Link className="btn ghost" to="/owner/live"><Radio size={16} aria-hidden="true" /> Live feed</Link>
          <Link className="btn ghost" to="/owner/dms">DMs{data ? ` (${data.dms})` : ""}</Link>
        </>} />
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          {data.servers.length > 6 && (
            <label className="o-find"><Search size={16} aria-hidden="true" />
              <input type="search" placeholder="Find a server" value={find} onChange={(e) => setFind(e.target.value)}
                aria-label="Find a server" /></label>
          )}
          <ul className="o-server-grid">
            {list.map((s) => (
              <li key={s.id}>
                <Link to={`/owner/servers/${s.id}`} className="o-server-card">
                  {s.icon ? <img src={s.icon} alt="" width={44} height={44} /> : <span className="o-server-icon">{s.name.slice(0, 1)}</span>}
                  <span className="o-server-name">{s.name}<span className="muted small">{s.members.toLocaleString()} members</span></span>
                </Link>
                <p className="o-chips">
                  {s.hour > 0 && <span className="o-chip hot">{s.hour} msgs/hr</span>}
                  {s.voice > 0 && <span className="o-chip">{s.voice} in voice</span>}
                  <span className="o-chip">{s.watched} watched</span>
                  <span className="o-chip">{s.stored.toLocaleString()} stored</span>
                  <span className="o-chip">prefix {s.prefix}</span>
                  <Link className="o-chip link" to={`/owner/servers/${s.id}/live`}>live</Link>
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

// ── one server ─────────────────────────────────────────────────────────────

export function OwnerServer() {
  const { gid = "" } = useParams();
  const { data, setData, error, reload } = useLoad(() => api.owner.server(gid), [gid]);
  const [note, setNote] = useState<Notice>(null);
  const navigate = useNavigate();

  async function act(work: () => Promise<Done>, after?: () => void) {
    try {
      const r = await work();
      setNote({ ok: true, text: r.message });
      after?.();
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
    }
  }

  if (!data) return <><Head back={{ to: "/owner", label: "Every server" }} title="Server" /><Loading error={error} retry={reload} /></>;
  const peak = Math.max(1, ...data.activity.buckets);
  const hours = Math.max(1, Math.round((Date.now() / 1000 - data.activity.since) / 3600));
  const spanLabel = hours >= 24 ? "24 hours" : `${hours}h (since SYKE restarted)`;
  const most = data.busiest[0]?.count ?? 1;
  return (
    <>
      <Head back={{ to: "/owner", label: "Every server" }} title={data.name}
        sub={`${data.members.toLocaleString()} members · owned by ${data.owner}`} />
      <nav className="o-tabs" aria-label="Server tools">
        <Link to={`/owner/servers/${gid}/live`}><Radio size={15} aria-hidden="true" /> Live feed</Link>
        <Link to={`/owner/servers/${gid}/emojis`}>{data.emojis} emojis</Link>
        <Link to={`/owner/servers/${gid}/alts`}>Alt and raid scan</Link>
        <Link to={`/owner/servers/${gid}/memory`}>Memory</Link>
        <Link to={`/owner/servers/${gid}/economy`}>SYKE Inc.</Link>
        <Link to={`/owner/servers/${gid}/announce`}><Megaphone size={15} aria-hidden="true" /> Announce</Link>
      </nav>
      <Note note={note} onDone={() => setNote(null)} />
      <div className="stats">
        <Stat label="Last hour" value={fmt(data.activity.hour)} hint={`messages · ${data.activity.peopleHour} people`} />
        <div className="stat-wrap">
          <Stat label={`Last ${spanLabel}`} value={fmt(data.activity.day)} hint={`messages · ${data.activity.peopleDay} people`} />
          <div className="o-spark" aria-hidden="true">
            {data.activity.buckets.map((n, i) => <i key={i} style={{ height: `${Math.max(4, (n / peak) * 100)}%` }} title={`${n}`} />)}
          </div>
        </div>
        <Stat label="In voice now" value={fmt(data.voice)} />
        <Stat label="Stored messages" value={fmt(data.stored)} hint={`${data.watched} watched channels`} />
      </div>
      <div className="grid-2">
        <Card title="Busiest channels" sub={`Last ${spanLabel}`}>
          {data.busiest.length === 0 ? <p className="muted">No messages since SYKE started watching.</p> : (
            <ul className="o-bars">
              {data.busiest.map((c) => (
                <li key={c.id}>
                  <Link to={`/owner/servers/${gid}/channels/${c.id}`}>#{c.name}</Link>
                  <span className="o-bar"><span style={{ width: `${(c.count / most) * 100}%` }} /></span>
                  <span className="muted small">{c.count}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Voice right now">
          {data.voiceNow.length === 0 ? <p className="muted">Nobody is in voice.</p> : data.voiceNow.map((v) => (
            <div key={v.id} className="o-voice">
              <p className="mini-title">🔊 {v.name}</p>
              <p className="o-people">{v.members.map((m) => (
                <Link key={m.id} to={`/owner/servers/${gid}/members/${m.id}`}><Ava person={m} size={20} /> {m.name}
                  {m.muted ? " 🔇" : ""}{m.streaming ? " 📺" : ""}</Link>
              ))}</p>
            </div>
          ))}
        </Card>
        <Card title="Newest members">
          {data.newest.length === 0 ? <p className="muted">No member list (the Members intent is off).</p> : (
            <p className="o-people">{data.newest.map((m) => (
              <Link key={m.id} to={`/owner/servers/${gid}/members/${m.id}`}><Ava person={m} size={20} /> {m.name}
                <span className="muted small"> · {ago(m.joined)}</span></Link>
            ))}</p>
          )}
        </Card>
        <SettingsCard data={data} gid={gid} act={act} onSaved={reload} />
      </div>
      <Card title="Channels" sub="Watched channels are the ones SYKE reads and remembers.">
        <ul className="o-channel-table">
          {data.channels.map((c) => (
            <li key={c.id}>
              {c.readable ? <Link to={`/owner/servers/${gid}/channels/${c.id}`}>{c.tracked ? "⭐ " : ""}#{c.name}</Link>
                : <span className="muted">#{c.name} · no access</span>}
              <span className="muted small">{c.category ?? ""}</span>
              <span className="muted small">{c.today ? `${c.today} today` : ""}</span>
              <button className="btn small ghost" type="button" onClick={() => act(
                () => api.owner.settings(gid, c.tracked ? { untrack: c.id } : { track: c.id }),
                () => setData({ ...data, channels: data.channels.map((x) => (x.id === c.id ? { ...x, tracked: !x.tracked } : x)) }))}>
                {c.tracked ? "Untrack" : "Track"}
              </button>
            </li>
          ))}
        </ul>
      </Card>
      <div className="grid-2">
        <ModerateCard gid={gid} kinds={data.restrictKinds} act={act} />
        <Card title="Maintenance">
          <div className="o-actions">
            <button className="btn ghost" type="button" onClick={() => act(() => api.owner.act(gid, "rescan"))}>
              <RefreshCw size={16} aria-hidden="true" /> Rescan now</button>
            <button className="btn ghost" type="button" onClick={() => {
              if (confirm(`Delete every stored message for ${data.name}? This can't be undone.`)) act(() => api.owner.act(gid, "clear"), reload);
            }}><Trash2 size={16} aria-hidden="true" /> Clear stored data</button>
            <button className="btn ghost danger" type="button" onClick={() => {
              if (confirm(`Make SYKE leave ${data.name}?`)) act(() => api.owner.act(gid, "leave"), () => navigate("/owner"));
            }}>Leave server</button>
          </div>
        </Card>
      </div>
    </>
  );
}

function SettingsCard({ data, gid, act, onSaved }: { data: OServer; gid: string;
  act: (w: () => Promise<Done>, after?: () => void) => void; onSaved: () => void }) {
  const [prefix, setPrefix] = useState(data.prefix);
  const [tz, setTz] = useState(data.timezone);
  return (
    <Card title="Settings">
      <form className="o-form" onSubmit={(e) => {
        e.preventDefault();
        act(() => api.owner.settings(gid, { prefix, timezone: tz }), onSaved);
      }}>
        <label className="field"><span className="field-label">Prefix</span>
          <input value={prefix} maxLength={5} onChange={(e) => setPrefix(e.target.value)} /></label>
        <label className="field"><span className="field-label">Timezone</span>
          <input value={tz} onChange={(e) => setTz(e.target.value)} placeholder="Europe/Vienna" /></label>
        <button className="btn" type="submit">Save</button>
      </form>
    </Card>
  );
}

const ACTIONS = [
  ["timeout", "Timeout"], ["warn", "Warn"], ["restrict", "Restrict"], ["kick", "Kick"], ["ban", "Ban"],
  ["untimeout", "End timeout"], ["unrestrict", "Lift restrictions"], ["unban", "Unban"],
] as const;

function ModerateCard({ gid, kinds, act, user, title = "Moderate" }: { gid: string; kinds: { key: string; label: string }[];
  act: (w: () => Promise<Done>, after?: () => void) => void; user?: string; title?: string }) {
  const [target, setTarget] = useState(user ?? "");
  const [action, setAction] = useState("timeout");
  const [duration, setDuration] = useState("");
  const [reason, setReason] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (["kick", "ban"].includes(action) && !confirm(`${action === "ban" ? "Ban" : "Kick"} ${target}?`)) return;
    act(() => api.owner.moderate(gid, { user: target, action, duration, reason, kinds: picked }));
  };
  return (
    <Card title={title}>
      <form className="o-form" onSubmit={submit}>
        {!user && <label className="field"><span className="field-label">Member ID</span>
          <input required inputMode="numeric" value={target} onChange={(e) => setTarget(e.target.value)}
            placeholder="1342786189576634398" /></label>}
        <label className="field"><span className="field-label">Action</span>
          <select value={action} onChange={(e) => setAction(e.target.value)}>
            {ACTIONS.filter(([k]) => !user || k !== "unban").map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select></label>
        {["timeout", "restrict"].includes(action) && (
          <label className="field"><span className="field-label">For <span className="muted">(10m, 2h, 3d{action === "restrict" ? "; empty = forever" : ""})</span></span>
            <input value={duration} onChange={(e) => setDuration(e.target.value)} /></label>
        )}
        {["restrict", "unrestrict"].includes(action) && (
          <fieldset className="field o-kinds"><legend className="field-label">What</legend>
            {kinds.map((k) => (
              <label key={k.key}><input type="checkbox" checked={picked.includes(k.key)}
                onChange={() => setPicked(picked.includes(k.key) ? picked.filter((x) => x !== k.key) : [...picked, k.key])} /> {k.label}</label>
            ))}
          </fieldset>
        )}
        <label className="field"><span className="field-label">Reason</span>
          <input value={reason} maxLength={400} onChange={(e) => setReason(e.target.value)} /></label>
        <button className="btn" type="submit" disabled={!target}>Apply</button>
      </form>
    </Card>
  );
}

// ── a member ───────────────────────────────────────────────────────────────

export function OwnerMember() {
  const { gid = "", uid = "" } = useParams();
  const { data, error, reload } = useLoad(() => api.owner.member(gid, uid), [gid, uid]);
  const server = useLoad(() => api.owner.server(gid), [gid]);
  const [note, setNote] = useState<Notice>(null);
  const back = { to: `/owner/servers/${gid}`, label: server.data?.name ?? "Server" };
  if (!data) return <><Head back={back} title="Member" /><Loading error={error} retry={reload} /></>;
  const top = Math.max(1, ...data.hours);
  const when = (t: number | null) => (t ? new Date(t * 1000).toLocaleString() : "—");
  return (
    <>
      <Head back={back} title={<span className="o-profile-name"><Ava person={data} size={56} /> {data.name}</span>}
        sub={`${data.username ? `@${data.username} · ` : ""}ID ${data.id}`} />
      <Note note={note} onDone={() => setNote(null)} />
      {!data.inServer && <p className="note">Not in the server right now, so this is what SYKE has stored.</p>}
      {data.young && <p className="note warn">This account is less than 14 days old ({data.stats.accountAge}).</p>}
      {data.roles.length > 0 && (
        <p className="o-roles">{data.roles.map((r) => <span key={r.name} className="o-role"><i style={{ background: r.colour }} /> {r.name}</span>)}</p>
      )}
      <div className="stats">
        <Stat label="Stored messages" value={fmt(data.stats.stored)} />
        <Stat label="Account age" value={data.stats.accountAge} hint={when(data.stats.created)} />
        <Stat label="In the server for" value={data.stats.inServerFor} hint={when(data.stats.joined)} />
        <Stat label="Mod cases" value={data.stats.cases} hint={`first seen ${when(data.stats.firstSeen)} · last ${when(data.stats.lastSeen)}`} />
      </div>
      <div className="grid-2">
        <Card title="Who they are">
          <dl className="o-facts">
            {data.badges.length > 0 && <><dt>Badges</dt><dd>{data.badges.join(", ")}</dd></>}
            {data.permissions.length > 0 && <><dt>Key permissions</dt><dd>{data.permissions.join(", ")}</dd></>}
            {data.boosting && <><dt>Boosting since</dt><dd>{when(data.boosting)}</dd></>}
            <dt>Invited by</dt>
            <dd>{!data.invited ? "Unknown" : data.invited.kind === "vanity" ? `the vanity invite /${data.invited.code ?? ""}`
              : data.invited.id ? <Link to={`/owner/servers/${gid}/members/${data.invited.id}`}>{data.invited.name}
                {data.invited.code ? ` (${data.invited.code})` : ""}</Link> : data.invited.name ?? "Unknown"}</dd>
            {data.mutual.length > 0 && <><dt>Also in ({data.mutual.length})</dt>
              <dd>{data.mutual.slice(0, 15).map((g, i) => <span key={g.id}>{i > 0 && ", "}<Link to={`/owner/servers/${g.id}/members/${data.id}`}>{g.name}</Link></span>)}</dd></>}
          </dl>
        </Card>
        <Card title="Activity by hour" sub={data.peak ? `Most active around ${String(data.peak[0]).padStart(2, "0")}:00–${String(data.peak[1]).padStart(2, "0")}:00 (${data.timezone})` : "No stored messages yet."}>
          {data.hours.some(Boolean) && (
            <div className="o-heat" role="img" aria-label="Messages by hour of the day">
              {data.hours.map((n, h) => <span key={h} title={`${n} around ${String(h).padStart(2, "0")}:00`}>
                <i style={{ height: `${Math.max(3, (n / top) * 100)}%` }} /><b>{String(h).padStart(2, "0")}</b></span>)}
            </div>
          )}
        </Card>
        <Card title="Most active in">
          {data.topChannels.length === 0 ? <p className="muted">Nothing stored.</p> : (
            <ul className="plain-list">{data.topChannels.map((c) => <li key={c.id}>
              <Link to={`/owner/servers/${gid}/channels/${c.id}`}>#{c.name ?? c.id}</Link>
              <span className="muted"> · {c.count.toLocaleString()} messages</span></li>)}</ul>
          )}
          {data.restrictions.length > 0 && (
            <>
              <h3 className="mini-title">Active restrictions</h3>
              <p>{data.restrictions.map((r) => `${r.kind}${r.ends ? ` (ends ${when(r.ends)})` : " (permanent)"}`).join(", ")}</p>
            </>
          )}
        </Card>
        {data.inServer && server.data && (
          <ModerateCard gid={gid} kinds={server.data.restrictKinds} user={data.id} title="Actions" act={async (work) => {
            try {
              const r = await work();
              setNote({ ok: true, text: r.message });
              reload();
            } catch (e) {
              setNote({ ok: false, text: (e as Error).message });
            }
          }} />
        )}
      </div>
      <Card title="Moderation history">
        {data.history.length === 0 ? <p className="muted">Clean record.</p> : (
          <ul className="o-cases">{data.history.map((c) => (
            <li key={c.number}><code>#{c.number}</code> <strong>{c.action}</strong>
              <span className="muted"> · {when(c.at)} · by {c.moderator}</span> — {c.reason || "no reason"}</li>
          ))}</ul>
        )}
      </Card>
    </>
  );
}

// ── alts, memory, SYKE Inc., announce, emojis ──────────────────────────────

export function OwnerAlts() {
  const { gid = "" } = useParams();
  const { data, error, reload } = useLoad(() => api.owner.alts(gid), [gid]);
  const person = (p: { id: string; name: string; avatar: string | null }, extra?: string) => (
    <Link key={p.id} className="o-alt" to={`/owner/servers/${gid}/members/${p.id}`}><Ava person={p} size={28} />
      <span>{p.name}{extra && <span className="muted small"> · {extra}</span>}</span></Link>
  );
  return (
    <>
      <Head back={{ to: `/owner/servers/${gid}`, label: data?.name ?? "Server" }} title="Alt and raid scan"
        sub="Signals from this server's own member and join data, not proof." />
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          {!data.young.length && !data.bursts.length && !data.inviters.length && (
            <p className="note">Nothing flagged: no very new accounts, join bursts or invite data yet.</p>
          )}
          {data.young.length > 0 && <Card title={`Newest accounts (${data.young.length} under 30 days)`}>
            <div className="o-alt-grid">{data.young.map((p) => person(p, `${p.age} old${p.noAvatar ? " · no avatar" : ""}`))}</div></Card>}
          {data.bursts.length > 0 && <Card title={`Join bursts (${data.bursts.length})`}>
            {data.bursts.map((b, i) => <div key={i} className="o-burst"><p className="muted small">{b.length} joined together</p>
              <div className="o-alt-grid">{b.map((p) => person(p))}</div></div>)}</Card>}
          {data.inviters.length > 0 && <Card title="Top inviters"><ul className="plain-list">
            {data.inviters.map((i) => <li key={i.id}><Link to={`/owner/servers/${gid}/members/${i.id}`}>{i.name}</Link>
              <span className="muted"> · {i.count} member{i.count === 1 ? "" : "s"}</span></li>)}</ul></Card>}
        </>
      )}
    </>
  );
}

export function OwnerMemory() {
  const { gid = "" } = useParams();
  const { data, setData, error, reload } = useLoad(() => api.owner.memory(gid), [gid]);
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  async function forget(kind: "gif" | "sticker", value: string) {
    if (!confirm("Remove this from SYKE's memory?")) return;
    try {
      setData(await api.owner.forget(gid, kind, value));
      setNote({ ok: true, text: "Removed from memory." });
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
    }
  }
  return (
    <>
      <Head back={{ to: `/owner/servers/${gid}`, label: data?.name ?? "Server" }} title="What SYKE remembers here"
        sub="The GIFs and stickers SYKE has picked up from this server, which it can drop into a yap, and the message archive." />
      <Note note={note} onDone={() => setNote(null)} />
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          <Card title="Archive" sub={`${data.archive.messages.toLocaleString()} messages from ${data.archive.authors.toLocaleString()} members in ${data.archive.channels.toLocaleString()} channels${data.archive.first ? ` · ${new Date(data.archive.first * 1000).toLocaleDateString()} → ${new Date((data.archive.last ?? data.archive.first) * 1000).toLocaleDateString()}` : ""}. Exports are gzip JSON lines; import one back with memory import in Discord.`}
            actions={<button className="btn ghost" type="button" disabled={busy} onClick={async () => {
              setBusy(true);
              try {
                const r = await api.owner.exportMemory(gid);
                setData(r);
                setNote({ ok: true, text: r.message ?? "Exported." });
              } catch (e) {
                setNote({ ok: false, text: (e as Error).message });
              } finally {
                setBusy(false);
              }
            }}>{busy ? "Exporting…" : "Export memory now"}</button>}>
            {data.archive.exports.length === 0 ? <p className="muted">No exports yet.</p> : (
              <ul className="plain-list">{data.archive.exports.map((x) => (
                <li key={x.name}><a href={api.owner.exportUrl(gid, x.name)} download><Download size={15} aria-hidden="true" /> {x.name}</a>
                  <span className="muted small"> · {x.size} · {new Date(x.at * 1000).toLocaleString()}</span></li>
              ))}</ul>
            )}
          </Card>
          <Card title={`GIFs (${data.gifs.length})`}>
            {data.gifs.length === 0 ? <p className="muted">No GIFs remembered yet. SYKE picks these up as people post them.</p> : (
              <div className="o-tiles">{data.gifs.map((g) => (
                <div key={g.url} className="o-tile-wrap">
                  <a href={g.url} target="_blank" rel="noreferrer" className="o-mem-tile">
                    {g.image ? <img src={g.image} alt={g.label} loading="lazy" /> : <span>{g.label}</span>}
                  </a>
                  <button type="button" className="o-x" aria-label="Remove from memory" onClick={() => forget("gif", g.url)}>
                    <X size={14} aria-hidden="true" /></button>
                </div>
              ))}</div>
            )}
          </Card>
          <Card title={`Stickers (${data.stickers.length})`}>
            {data.stickers.length === 0 ? <p className="muted">No stickers for SYKE to use.</p> : (
              <div className="o-tiles">{data.stickers.map((s) => (
                <div key={s.id} className="o-tile-wrap">
                  <span className="o-mem-tile">{s.url && <img src={s.url} alt={s.name} loading="lazy" />}<span className="small">{s.name}</span></span>
                  <button type="button" className="o-x" aria-label="Remove from memory" onClick={() => forget("sticker", s.id)}>
                    <X size={14} aria-hidden="true" /></button>
                </div>
              ))}</div>
            )}
          </Card>
        </>
      )}
    </>
  );
}

export function OwnerEconomy() {
  const { gid = "" } = useParams();
  const { data, error, reload } = useLoad(() => api.owner.economy(gid), [gid]);
  return (
    <>
      <Head back={{ to: `/owner/servers/${gid}`, label: data?.name ?? "Server" }} title="SYKE Inc."
        sub={data ? <>The company is <strong className={data.open ? "ok-text" : "warn-text"}>{data.open ? "open" : "closed"}</strong> here.
          Server admins run it from the dashboard's SYKE Inc. page.</> : undefined} />
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          <div className="stats">
            <Stat label="Employees" value={fmt(data.totals.players)} />
            <Stat label="SykeBucks on hand" value={fmt(data.totals.cash)} />
            <Stat label="Credits" value={fmt(data.totals.chips)} />
            <Stat label="Offshore" value={fmt(data.totals.bank)} />
            <Stat label="In circulation" value={fmt(data.totals.cash + data.totals.chips + data.totals.bank)} />
          </div>
          <Card title="The Forbes list">
            {data.forbes.length === 0 ? <Empty title="No wallets yet">Once people collect payday or work a shift they show up here.</Empty> : (
              <ol className="board-list">{data.forbes.map((p, i) => (
                <li key={p.id}>
                  <span className="place">{i + 1}</span><Ava person={p} size={32} />
                  <span className="who"><Link className="name" to={`/owner/servers/${gid}/members/${p.id}`}>{p.name}</Link>
                    <span className="muted small">{p.title} · {p.clearance} clearance</span></span>
                  <span className="lvl"><b>{fmt(p.net)}</b></span>
                  <span className="muted small xp">{fmt(p.cash)} · {fmt(p.chips)} Credits · {fmt(p.bank)} offshore</span>
                </li>
              ))}</ol>
            )}
          </Card>
        </>
      )}
    </>
  );
}

export function OwnerAnnounce() {
  const { gid = "" } = useParams();
  const { data, error, reload } = useLoad(() => api.owner.announce(gid), [gid]);
  const [channel, setChannel] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (data) {
      setTitle(data.title);
      setBody(data.body);
      setChannel(data.channels[0]?.id ?? "");
    }
  }, [data]);
  return (
    <>
      <Head back={{ to: `/owner/servers/${gid}`, label: data?.name ?? "Server" }} title="Announce new features"
        sub="Posts a compact embed as SYKE. The preview updates as you type." />
      <Note note={note} onDone={() => setNote(null)} />
      {!data ? <Loading error={error} retry={reload} /> : (
        <div className="grid-2">
          <Card title="The announcement">
            <form className="o-form" onSubmit={async (e) => {
              e.preventDefault();
              setBusy(true);
              try {
                setNote({ ok: true, text: (await api.owner.postAnnouncement(gid, { channel, title, body })).message });
              } catch (err) {
                setNote({ ok: false, text: (err as Error).message });
              } finally {
                setBusy(false);
              }
            }}>
              <label className="field"><span className="field-label">Channel</span>
                <select required value={channel} onChange={(e) => setChannel(e.target.value)}>
                  {data.channels.length === 0 && <option value="">No channel SYKE can post in</option>}
                  {data.channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
                </select></label>
              <label className="field"><span className="field-label">Title</span>
                <input maxLength={256} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
              <label className="field"><span className="field-label">Message</span>
                <textarea rows={12} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} /></label>
              <button className="btn" type="submit" disabled={busy || !channel || !body.trim()}>
                {busy ? "Posting…" : "Post announcement"}</button>
            </form>
          </Card>
          <Card title="Preview">
            <DiscordPreview parts={{ kind: "embed", colour: "#8b5cf6", title, text: body, image: null, thumbnail: null,
              footer: "SYKE • !help", timestamp: true, controls: [] }} />
          </Card>
        </div>
      )}
    </>
  );
}

export function OwnerEmojis() {
  const { gid = "" } = useParams();
  const { data, error, reload } = useLoad(() => api.owner.emojis(gid), [gid]);
  return (
    <>
      <Head back={{ to: `/owner/servers/${gid}`, label: data?.name ?? "Server" }} title={`Emojis${data ? ` (${data.emojis.length})` : ""}`} />
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          {data.emojis.length === 0 ? <p className="muted">This server has no custom emojis.</p> : (
            <div className="o-emoji-grid">{data.emojis.map((e) => (
              <a key={e.id} href={e.url} target="_blank" rel="noreferrer"><img src={e.url} alt="" loading="lazy" />
                <span>:{e.name}:{e.animated && <b> GIF</b>}</span></a>
            ))}</div>
          )}
          {data.stickers.length > 0 && <Card title={`Stickers (${data.stickers.length})`}>
            <div className="o-emoji-grid big">{data.stickers.map((s) => (
              <a key={s.id} href={s.url ?? "#"} target="_blank" rel="noreferrer">{s.url && <img src={s.url} alt="" loading="lazy" />}<span>{s.name}</span></a>
            ))}</div></Card>}
        </>
      )}
    </>
  );
}

// ── DMs ────────────────────────────────────────────────────────────────────

export function OwnerDMs() {
  const { data, error, reload } = useLoad(() => api.owner.dms(), []);
  const [find, setFind] = useState("");
  const q = find.trim().toLowerCase().replace(/^@/, "");
  const list = (data?.people ?? []).filter((p) => !q || `${p.name} ${p.username ?? ""} ${p.id}`.toLowerCase().includes(q));
  return (
    <>
      <Head back={{ to: "/owner", label: "Every server" }} title="Direct messages"
        sub={data ? `Every DM conversation with SYKE: ${data.people.length.toLocaleString()} people. Discord doesn't let bots list
          their DMs, so SYKE keeps this list itself.` : undefined} />
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          {data.people.length > 6 && <label className="o-find"><Search size={16} aria-hidden="true" />
            <input type="search" placeholder="Filter by name, @username or ID" value={find}
              onChange={(e) => setFind(e.target.value)} aria-label="Filter conversations" /></label>}
          {list.length === 0 ? <p className="muted">No DM conversations{q ? " match" : " yet"}.</p> : (
            <ul className="o-dm-grid">{list.map((p) => (
              <li key={p.id}><Link to={`/owner/dms/${p.id}`} className="o-dm-card"><Ava person={p} size={40} />
                <span><strong>{p.name}</strong>{p.blacklisted && <span className="o-flag">blacklisted</span>}
                  <span className="muted small">{p.username ? `@${p.username} · ` : ""}{p.id}
                    {p.count ? ` · ${p.count.toLocaleString()} message${p.count === 1 ? "" : "s"}` : ""}
                    {p.last ? ` · last ${ago(p.last)}` : ""}</span></span></Link></li>
            ))}</ul>
          )}
        </>
      )}
    </>
  );
}

export function OwnerDM() {
  const { uid = "" } = useParams();
  const [messages, setMessages] = useState<OMessage[]>([]);
  const [who, setWho] = useState<{ name: string; username: string; avatar: string | null; id: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [box, setBox] = useState<Lightbox>(null);
  const pane = useRef<HTMLDivElement>(null);
  const older = useRef({ busy: false, done: false });
  useEffect(() => {
    api.owner.dm(uid).then((r) => {
      setWho(r.person);
      setMessages(r.messages);
      window.setTimeout(() => pane.current && (pane.current.scrollTop = pane.current.scrollHeight), 30);
    }).catch((e: Error) => setError(e.message));
  }, [uid]);
  useEffect(() => {
    const t = window.setInterval(async () => {
      if (document.hidden || !messages.length) return;
      const last = messages[messages.length - 1].id;
      const r = await api.owner.dm(uid, { after: last }).catch(() => null);
      if (r && r.messages.length) {
        const el = pane.current;
        const stick = !el || el.scrollHeight - el.scrollTop - el.clientHeight < 120;
        setMessages((now) => [...now, ...r.messages.filter((m) => !now.some((x) => x.id === m.id))]);
        if (stick) window.setTimeout(() => el && (el.scrollTop = el.scrollHeight), 20);
      }
    }, 5000);
    return () => window.clearInterval(t);
  }, [uid, messages]);
  const loadOlder = async () => {
    if (older.current.busy || older.current.done || !messages.length) return;
    older.current.busy = true;
    const el = pane.current;
    const before = el?.scrollHeight ?? 0;
    const r = await api.owner.dm(uid, { before: messages[0].id }).catch(() => null);
    if (!r || !r.messages.length) older.current.done = true;
    else {
      setMessages((now) => [...r.messages, ...now]);
      window.setTimeout(() => el && (el.scrollTop += el.scrollHeight - before), 0);
    }
    older.current.busy = false;
  };
  const channels = useMemo(() => new Map<string, string>(), []);
  return (
    <>
      <Head back={{ to: "/owner/dms", label: "DMs" }}
        title={who ? <span className="o-profile-name"><Ava person={who} size={40} /> {who.name}</span> : "Conversation"}
        sub={who ? `@${who.username} · ${who.id}` : undefined} />
      {error && <Failed text={error} />}
      <div className="o-pane o-dm-pane" ref={pane} onScroll={(e) => e.currentTarget.scrollTop < 150 && loadOlder()}>
        {!error && !who && <Skeleton rows={8} />}
        {who && messages.length === 0 && <p className="muted">No messages in this DM.</p>}
        {messages.map((m, i) => <MessageItem key={m.id} m={m} prev={messages[i - 1] ?? null} channels={channels}
          guildId={null} show={setBox} />)}
      </div>
      <LightboxView box={box} close={() => setBox(null)} />
    </>
  );
}

