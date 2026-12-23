import { useState, type FormEvent } from "react";
import { ExternalLink, PartyPopper } from "lucide-react";
import { api, type Giveaway } from "../api";
import { useServer } from "../layout/ServerLayout";
import { Card, Empty, Failed, Note, PageHead, Segmented, Skeleton, Power, type Notice, ago, until, useLoad } from "../ui/kit";
import { useSettings } from "./SettingsPage";

const LENGTHS = [
  { value: 3600, label: "1 hour" },
  { value: 86400, label: "1 day" },
  { value: 3 * 86400, label: "3 days" },
  { value: 7 * 86400, label: "1 week" },
];

export default function GiveawaysPage() {
  const { detail, me, refresh } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.giveaways(id), [id]);
  const { settings } = useSettings(id, me);
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState("");

  const [prize, setPrize] = useState("");
  const [details, setDetails] = useState("");
  const [channel, setChannel] = useState("");
  const [seconds, setSeconds] = useState(86400);
  const [winners, setWinners] = useState(1);
  const [role, setRole] = useState("");

  async function start(e: FormEvent) {
    e.preventDefault();
    setBusy("create");
    try {
      setData(await api.createGiveaway(id, { channel, prize, details, seconds, winners, role: role || null }));
      setNote({ ok: true, text: `Started “${prize}”. It's live in Discord now.` });
      setPrize("");
      setDetails("");
    } catch (err) {
      setNote({ ok: false, text: (err as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function act(g: Giveaway, what: "end" | "reroll" | "cancel") {
    if (what === "cancel" && !confirm(`Cancel “${g.prize}”? Nobody will win.`)) return;
    setBusy(`${what}-${g.id}`);
    try {
      setData(await api.giveawayAction(id, g.id, what));
      setNote({ ok: true, text: what === "end" ? "Ended. Winners are announced in Discord." :
        what === "reroll" ? "New winner picked." : "Cancelled." });
    } catch (err) {
      setNote({ ok: false, text: (err as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function power(on: boolean) {
    setBusy("power");
    try {
      await api.setFeatures(id, { giveaways: on });
      setData(await api.giveaways(id));
      refresh();
    } catch (err) {
      setNote({ ok: false, text: (err as Error).message });
    } finally {
      setBusy("");
    }
  }

  const running = data?.giveaways.filter((g) => g.state === "running") ?? [];
  const past = data?.giveaways.filter((g) => g.state !== "running") ?? [];
  const channels = (settings?.channels ?? []).filter((c) => c.postable);

  return (
    <>
      <PageHead title="Giveaways" lede="Post a giveaway with an Enter button. SYKE picks random winners when the
        timer runs out." actions={data && <Power on={data.on} label="Giveaways" busy={busy === "power"} onChange={power} />} />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={5} />}
      {data && data.on && (
        <Card title="Start a giveaway">
          <form className="gw-form" onSubmit={start}>
            <label className="field grow">
              <span className="field-label">Prize</span>
              <input required maxLength={200} value={prize} onChange={(e) => setPrize(e.target.value)}
                placeholder="Discord Nitro" />
            </label>
            <label className="field">
              <span className="field-label">Channel</span>
              <select required value={channel} onChange={(e) => setChannel(e.target.value)}>
                <option value="">Pick a channel</option>
                {channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </label>
            <label className="field full">
              <span className="field-label">Details <span className="muted">(optional)</span></span>
              <textarea rows={2} maxLength={1000} value={details} onChange={(e) => setDetails(e.target.value)}
                placeholder="How to claim, who can enter, anything else" />
            </label>
            <div className="field full">
              <span className="field-label">Runs for</span>
              <Segmented label="Runs for" value={seconds} options={LENGTHS} onChange={setSeconds} />
            </div>
            <label className="field">
              <span className="field-label">Winners</span>
              <input type="number" min={1} max={20} value={winners} inputMode="numeric"
                onChange={(e) => setWinners(Math.max(1, Math.min(20, Number(e.target.value) || 1)))} />
            </label>
            <label className="field grow">
              <span className="field-label">Must have role <span className="muted">(optional)</span></span>
              <select value={role} onChange={(e) => setRole(e.target.value)}>
                <option value="">Anyone can enter</option>
                {(settings?.roles ?? []).map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
              </select>
            </label>
            <div className="full">
              <button className="btn" type="submit" disabled={busy === "create" || !prize.trim() || !channel}>
                <PartyPopper size={17} aria-hidden="true" /> {busy === "create" ? "Starting…" : "Start giveaway"}
              </button>
            </div>
          </form>
        </Card>
      )}
      {data && !data.on && (
        <Card className="callout-card"><p><strong>Giveaways are off.</strong> Switch them on above to run one.</p></Card>
      )}
      {data && (
        <>
          <Card title="Running" sub={running.length ? undefined : "Nothing running."}>
            {running.length > 0 && <List items={running} busy={busy} act={act} />}
          </Card>
          <Card title="Finished">
            {past.length ? <List items={past} busy={busy} act={act} /> :
              <Empty title="No finished giveaways yet" />}
          </Card>
        </>
      )}
    </>
  );
}

function List({ items, busy, act }: { items: Giveaway[]; busy: string;
  act: (g: Giveaway, what: "end" | "reroll" | "cancel") => void }) {
  return (
    <ul className="gw-list">
      {items.map((g) => (
        <li key={g.id} className={`gw ${g.state}`}>
          <div className="gw-main">
            <span className="gw-prize">{g.prize}</span>
            <span className="muted small">
              #{g.id} · {g.channel} · {g.entries} entr{g.entries === 1 ? "y" : "ies"} · {g.winners} winner
              {g.winners === 1 ? "" : "s"} ·{" "}
              {g.state === "running" ? `ends ${until(g.ends_at)}` : g.state === "cancelled" ? "cancelled" :
                `ended ${ago(g.ends_at)}`}
            </span>
            {g.state === "ended" && (
              <span className="gw-winners">{g.winner_names.length ? `Won by ${g.winner_names.join(", ")}` :
                "Nobody entered"}</span>
            )}
          </div>
          <div className="gw-actions">
            {g.url && (
              <a className="icon-btn" href={g.url} target="_blank" rel="noreferrer" aria-label="Open in Discord">
                <ExternalLink size={16} aria-hidden="true" />
              </a>
            )}
            {g.state === "running" && (
              <>
                <button className="btn small" type="button" disabled={busy === `end-${g.id}`}
                  onClick={() => act(g, "end")}>End now</button>
                <button className="btn small ghost danger" type="button" disabled={busy === `cancel-${g.id}`}
                  onClick={() => act(g, "cancel")}>Cancel</button>
              </>
            )}
            {g.state === "ended" && (
              <button className="btn small ghost" type="button" disabled={busy === `reroll-${g.id}`}
                onClick={() => act(g, "reroll")}>Reroll</button>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}
