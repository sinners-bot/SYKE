import { useEffect, useState } from "react";
import { Banknote, Building2, CircleHelp, Megaphone, PartyPopper, Pizza, SearchCheck, Send, Square, TrendingUp, Trophy,
  type LucideIcon } from "lucide-react";
import { api, type Company, type CompanyChanges } from "../api";
import { useServer } from "../layout/ServerLayout";
import { Card, Empty, Failed, Hint, Note, PageHead, Power, Segmented, Skeleton, Stat, Toggle, type Notice, ago, fmt,
  until, useLoad } from "../ui/kit";

const KIND_ICONS: Record<string, LucideIcon> = {
  bonus: Banknote, pizza: Pizza, fun: PartyPopper, audit: SearchCheck, restructure: Building2, market: TrendingUp,
  quiz: CircleHelp, eotm: Trophy,
};

function KindIcon({ kind }: { kind: string }) {
  const Shape = KIND_ICONS[kind] ?? Megaphone;
  return <Shape size={18} aria-hidden="true" className="kind-icon" />;
}

export default function CompanyPage() {
  const { detail } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.company(id), [id]);
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState("");

  async function run(key: string, work: () => Promise<Company>, ok: string) {
    setBusy(key);
    try {
      setData(await work());
      setNote({ ok: true, text: ok });
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
    } finally {
      setBusy("");
    }
  }

  const save = (key: string, changes: CompanyChanges, ok: string) => run(key, () => api.saveCompany(id, changes), ok);

  return (
    <>
      <PageHead title="SYKE Inc." lede="The economy, as a company: SYKE is the CEO and everyone works for him. Money is
        SykeBucks, the casino uses Credits, and shifts lead to promotions."
        actions={data && <Power on={data.open} label="SYKE Inc." busy={busy === "open"}
          onChange={(on) => save("open", { open: on }, on ? "SYKE Inc. is open." : "SYKE Inc. is closed.")} />} />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={8} />}
      {data && !data.open && (
        <Card className="callout-card">
          <p><strong>SYKE Inc. is closed here.</strong> Nobody can earn, shop or play until you open it with the switch
            above. Balances are kept.</p>
        </Card>
      )}
      {data && (
        <>
          <div className="stats">
            <Stat label="Employees" value={fmt(data.totals.players)} />
            <Stat label="SykeBucks on hand" value={fmt(data.totals.cash)} />
            <Stat label="Casino Credits" value={fmt(data.totals.chips)} />
            <Stat label="Offshore" value={fmt(data.totals.bank)} />
          </div>
          <RightNow data={data} busy={busy} end={(effect, label) =>
            run(`end-${effect}`, () => api.endEffect(id, effect), `${label} ended.`)} />
          <Memos data={data} busy={busy} save={save}
            send={(kind) => run("send", () => api.sendMemo(id, kind), "Memo sent.")} />
          <MonthCard data={data} busy={busy} save={save} />
          <StartCard data={data} busy={busy} save={save} />
          <PicturesCard data={data} busy={busy} save={save} />
          <Ladder data={data} />
          <RichList data={data} />
          <History data={data} />
        </>
      )}
    </>
  );
}

function RightNow({ data, busy, end }: { data: Company; busy: string;
  end: (effect: "bonus" | "audit" | "restructure", label: string) => void }) {
  const { bonus, audit, restructure, nextMemo } = data.status;
  const rows = [];
  if (bonus) rows.push({ key: "bonus" as const, label: "Surprise bonus", text: `Pay ×${bonus.mult} ${until(bonus.until)}` });
  if (audit) rows.push({ key: "audit" as const, label: "Audit", text: `Offshore accounts frozen, open ${until(audit)}` });
  if (restructure) rows.push({ key: "restructure" as const, label: "Restructuring",
    text: `${restructure.boost} pays double, ${restructure.cut} pays half, ${until(restructure.until)}` });
  return (
    <Card title="Right now" sub={nextMemo ? `Next memo ${until(nextMemo)} (give or take)` : undefined}>
      {rows.length === 0 ? <p className="muted">Business as usual: no bonus, audit or restructuring running.</p> : (
        <ul className="effect-list">
          {rows.map((r) => (
            <li key={r.key}>
              <span><strong>{r.label}</strong> <span className="muted">· {r.text}</span></span>
              <button className="btn small ghost" type="button" disabled={busy === `end-${r.key}`}
                onClick={() => end(r.key, r.label)}>
                <Square size={14} aria-hidden="true" /> End it now
              </button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function Memos({ data, busy, save, send }: { data: Company; busy: string;
  save: (key: string, changes: CompanyChanges, ok: string) => void; send: (kind: string) => void }) {
  const [enabled, setEnabled] = useState(data.memos.enabled);
  const [channel, setChannel] = useState(data.memos.channel ?? "");
  const [every, setEvery] = useState(data.memos.every);
  const [kinds, setKinds] = useState<string[]>(data.memos.kinds);
  const [ping, setPing] = useState(data.memos.ping ?? "");
  const [kind, setKind] = useState("");
  useEffect(() => {
    setEnabled(data.memos.enabled);
    setChannel(data.memos.channel ?? "");
    setEvery(data.memos.every);
    setKinds(data.memos.kinds);
    setPing(data.memos.ping ?? "");
  }, [data]);
  const dirty = enabled !== data.memos.enabled || channel !== (data.memos.channel ?? "") || every !== data.memos.every
    || ping !== (data.memos.ping ?? "") || [...kinds].sort().join() !== [...data.memos.kinds].sort().join();
  const channels = data.channels.filter((c) => c.postable);
  const toggleKind = (k: string) => setKinds(kinds.includes(k) ? kinds.filter((x) => x !== k) : [...kinds, k]);

  return (
    <Card title="Company memos" sub="SYKE posts a memo now and then. Each one does something: pays a bonus, hands out
      pizza, freezes offshore accounts, moves the stock market. They replace the old happy hour."
      actions={<Toggle on={enabled} label="Company memos" onChange={setEnabled} />}>
      <div className="gw-form">
        <label className="field">
          <span className="field-label">Channel</span>
          <select value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">Pick a channel</option>
            {channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
          </select>
        </label>
        <label className="field">
          <span className="field-label">Ping <span className="muted">(optional)</span></span>
          <select value={ping} onChange={(e) => setPing(e.target.value)}>
            <option value="">Nobody</option>
            {data.roles.map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
          </select>
        </label>
        <div className="field full">
          <span className="field-label">About one memo every</span>
          <Segmented label="How often" value={every} onChange={setEvery}
            options={data.everyChoices.map((h) => ({ value: h, label: h < 24 ? `${h}h` : `${h / 24}d` }))} />
        </div>
        <fieldset className="field full kind-grid">
          <legend className="field-label">Kinds of memo</legend>
          {data.kinds.map((k) => (
            <label key={k.key} className={`kind${kinds.includes(k.key) ? " on" : ""}`}>
              <input type="checkbox" checked={kinds.includes(k.key)} onChange={() => toggleKind(k.key)} />
              <KindIcon kind={k.key} />
              <span><strong>{k.name}</strong><span className="muted small">{k.description}</span></span>
            </label>
          ))}
        </fieldset>
      </div>
      {enabled && !channel && <Hint>Pick a channel so SYKE knows where to post.</Hint>}
      <div className={`savebar${dirty ? " dirty" : ""}`}>
        <button className="btn" type="button" disabled={!dirty || busy === "memos" || kinds.length === 0}
          onClick={() => save("memos", { memos: { enabled, channel: channel || null, every, kinds, ping: ping || null } },
            "Memo settings saved.")}>
          {busy === "memos" ? "Saving…" : dirty ? "Save memo settings" : "No changes"}
        </button>
      </div>
      <div className="send-row">
        <label className="field grow">
          <span className="field-label">Send one now</span>
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">A random one</option>
            {data.kinds.map((k) => <option key={k.key} value={k.key}>{k.name}</option>)}
          </select>
        </label>
        <button className="btn ghost" type="button" disabled={busy === "send" || !data.memos.channel || !data.open}
          onClick={() => send(kind)}>
          <Send size={16} aria-hidden="true" /> {busy === "send" ? "Sending…" : "Send memo"}
        </button>
      </div>
      {!data.memos.channel && <p className="muted small">Save a memo channel first to send one.</p>}
    </Card>
  );
}

function MonthCard({ data, busy, save }: { data: Company; busy: string;
  save: (key: string, changes: CompanyChanges, ok: string) => void }) {
  const [role, setRole] = useState(data.eotm.role ?? "");
  useEffect(() => setRole(data.eotm.role ?? ""), [data]);
  const roles = data.roles.filter((r) => r.assignable);
  return (
    <Card title="Employee of the Month" sub={`Whoever earns the most performance points in a month wins
      ${data.eotm.bonus.toLocaleString()} SykeBucks, a badge on their employee card and, if you pick one, a role.`}
      actions={<Toggle on={data.eotm.enabled} label="Employee of the Month" busy={busy === "eotm-on"}
        onChange={(on) => save("eotm-on", { eotm: { enabled: on } }, on ? "Employee of the Month is on." :
          "Employee of the Month is off.")} />}>
      <div className="send-row">
        <label className="field grow">
          <span className="field-label">Role for the winner <span className="muted">(optional)</span></span>
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="">No role</option>
            {roles.map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
          </select>
        </label>
        <button className="btn ghost" type="button" disabled={role === (data.eotm.role ?? "") || busy === "eotm-role"}
          onClick={() => save("eotm-role", { eotm: { role: role || null } }, "Role saved.")}>Save role</button>
      </div>
      <div className="two-col">
        <div>
          <h3 className="mini-title">{data.eotm.month}</h3>
          {data.eotm.holder ? (
            <p className="holder"><Avatar src={data.eotm.holder.avatar} /> <strong>{data.eotm.holder.name}</strong></p>
          ) : <p className="muted">Nobody crowned yet.</p>}
          {data.eotm.winners.length > 0 && (
            <>
              <h3 className="mini-title">Most wins</h3>
              <ol className="plain-list">
                {data.eotm.winners.map((w) => <li key={w.id}><Avatar src={w.avatar} /> {w.name}
                  <span className="muted"> · ×{w.wins}</span></li>)}
              </ol>
            </>
          )}
        </div>
        <div>
          <h3 className="mini-title">In the running for {data.eotm.thisMonth}</h3>
          {data.eotm.standings.length === 0 ? <p className="muted">Nobody has worked a shift this month.</p> : (
            <ol className="plain-list ranked">
              {data.eotm.standings.map((s) => <li key={s.id}><Avatar src={s.avatar} /> {s.name}
                <span className="muted"> · {s.points.toLocaleString()} points</span></li>)}
            </ol>
          )}
        </div>
      </div>
    </Card>
  );
}

function StartCard({ data, busy, save }: { data: Company; busy: string;
  save: (key: string, changes: CompanyChanges, ok: string) => void }) {
  const [value, setValue] = useState(String(data.startCash));
  useEffect(() => setValue(String(data.startCash)), [data]);
  const n = Number(value);
  const valid = value !== "" && Number.isInteger(n) && n >= 0 && n <= 1_000_000;
  return (
    <Card title="New employees" sub="What someone starts with the first time they use SYKE Inc. here.">
      <div className="send-row">
        <label className="field">
          <span className="field-label">Starting SykeBucks</span>
          <input type="number" min={0} max={1000000} inputMode="numeric" value={value}
            onChange={(e) => setValue(e.target.value)} />
        </label>
        <button className="btn ghost" type="button" disabled={!valid || n === data.startCash || busy === "start"}
          onClick={() => save("start", { startCash: n }, "Starting money saved.")}>Save</button>
        {data.startCash !== data.defaultStartCash && (
          <button className="btn small ghost" type="button" disabled={busy === "start"}
            onClick={() => save("start", { startCash: data.defaultStartCash }, "Back to the default.")}>
            Reset to {data.defaultStartCash.toLocaleString()}
          </button>
        )}
      </div>
    </Card>
  );
}

function PicturesCard({ data, busy, save }: { data: Company; busy: string;
  save: (key: string, changes: CompanyChanges, ok: string) => void }) {
  return (
    <Card title="Pictures" sub="Casino rounds, badges, payslips, memos, shift results, certificates, reviews, the
      SYKE 500, the org chart and SYKEX come with a picture. Compact draws them as low banners, about half as tall,
      so they take less room in chat."
      actions={<Toggle on={data.compact} label="Compact pictures" busy={busy === "compact"}
        onChange={(on) => save("compact", { compact: on }, on ? "Pictures are compact." :
          "Pictures are full size.")} />}>
      <p className="muted">{data.compact ? "Compact: low banners." : "Full size: the big pictures."} The change
        shows on the next picture SYKE posts.</p>
      <div className="toggle-row">
        <div>
          <strong>December decorations</strong>
          <p className="muted small">Snow on the paperwork and a Santa hat on SYKE's seal, all through December.</p>
        </div>
        <Toggle on={data.seasonal} label="December decorations" busy={busy === "seasonal"}
          onChange={(on) => save("seasonal", { seasonal: on }, on ? "December decorations are on." :
            "December decorations are off.")} />
      </div>
    </Card>
  );
}

function Ladder({ data }: { data: Company }) {
  const most = Math.max(1, ...data.titles.map((t) => t.count));
  return (
    <Card title="The ladder" sub="Shifts earn performance points; points earn titles; titles pay more. Better
      departments open on the way up.">
      <ol className="ladder">
        {data.titles.map((t) => (
          <li key={t.name}>
            <span className="ladder-name"><strong>{t.name}</strong>
              <span className="muted small">{t.need.toLocaleString()} points · pay ×{t.pay}</span></span>
            <span className="ladder-bar" aria-hidden="true"><span style={{ width: `${(t.count / most) * 100}%` }} /></span>
            <span className="ladder-count">{t.count.toLocaleString()}</span>
          </li>
        ))}
      </ol>
      <h3 className="mini-title">Departments</h3>
      <ul className="dept-list">
        {data.departments.map((d) => (
          <li key={d.key}><strong>{d.name}</strong> <span className="muted">· {d.task} · from {d.unlock} ·
            {" "}{d.pay[0].toLocaleString()}–{d.pay[1].toLocaleString()} a shift</span></li>
        ))}
      </ul>
    </Card>
  );
}

function RichList({ data }: { data: Company }) {
  return (
    <Card title="The SYKE 500" sub="The richest employees here, by net worth.">
      {data.rich.length === 0 ? <Empty title="Nobody's rich yet">Once people collect payday or work a shift they
        show up here.</Empty> : (
        <ol className="board-list">
          {data.rich.map((p, i) => (
            <li key={p.id}>
              <span className="place">{i + 1}</span>
              <Avatar src={p.avatar} big />
              <span className="who"><span className="name">{p.name}</span><span className="muted small">{p.title}</span></span>
              <span className="lvl"><b>{fmt(p.net)}</b></span>
              <span className="muted small xp">{fmt(p.cash)} on hand · {fmt(p.chips)} Credits · {fmt(p.bank)} offshore</span>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function History({ data }: { data: Company }) {
  return (
    <Card title="Memo history" sub="The last memos SYKE sent here.">
      {data.history.length === 0 ? <p className="muted">No memos yet.</p> : (
        <ul className="memo-list">
          {data.history.map((m, i) => (
            <li key={i}>
              <KindIcon kind={m.kind} />
              <div>
                <p><strong>{m.title}</strong> <span className="muted small">· {ago(m.at)}</span></p>
                <p className="muted small memo-text">{m.text.replace(/\*\*/g, "").replace(/<t:(\d+)(:\w)?>/g, (_, t) =>
                  new Date(Number(t) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))
                  .replace(/<@&?\d+>/g, "someone")}</p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function Avatar({ src, big }: { src: string | null; big?: boolean }) {
  const size = big ? 32 : 22;
  return src ? <img className="mini-ava" src={src} alt="" width={size} height={size} />
    : <span className="mini-ava blank" style={{ width: size, height: size }} />;
}
