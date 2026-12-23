import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api, type Levels, type Section } from "../api";
import { useServer } from "../layout/ServerLayout";
import { Card, Empty, Failed, Note, PageHead, Skeleton, Power, Toggle, type Notice, fmt, useLoad } from "../ui/kit";
import { SectionForm, cache, useSettings } from "./SettingsPage";

export default function LevelsPage() {
  const { detail, me, refresh } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.levels(id), [id]);
  const { settings, setSettings } = useSettings(id, me);
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState("");

  async function power(on: boolean) {
    setBusy("power");
    try {
      await api.setFeatures(id, { levels: on });
      setData(await api.levels(id));
      setNote({ ok: true, text: on ? "Chat levels are on. Members earn XP from now." : "Chat levels are off." });
      refresh();
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
    } finally {
      setBusy("");
    }
  }

  const section = settings?.sections.find((s) => s.key === "levels");

  return (
    <>
      <PageHead title="Chat levels" lede="Members earn 15-25 XP for chatting, once a minute, level up, and can earn
        roles along the way." actions={data && <Power on={data.on} label="Chat levels" busy={busy === "power"}
        onChange={power} />} />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={6} />}
      {data && !data.on && (
        <Card className="callout-card">
          <p>
            <strong>Chat levels are off.</strong> Nobody earns XP and <code>!rank</code> is switched off until you turn
            them on with the switch above.
          </p>
        </Card>
      )}
      {data && (
        <>
          <Rewards data={data} id={id} onSaved={(d, text) => { setData(d); setNote({ ok: true, text }); }}
            onError={(text) => setNote({ ok: false, text })} />
          {section && settings && (
            <Card title="Settings">
              <SectionForm bare serverId={id} section={section} settings={settings} onSaved={(next: Section) => {
                const fresh = { ...settings, sections: settings.sections.map((s) => (s.key === next.key ? next : s)) };
                cache.set(id, fresh);
                setSettings(fresh);
              }} />
            </Card>
          )}
          <Board data={data} id={id} onReset={async (user, label) => {
            if (!confirm(`Reset ${label}'s XP? This can't be undone.`)) return;
            try {
              setData(await api.resetLevels(id, user));
              setNote({ ok: true, text: `Reset ${label}.` });
            } catch (e) {
              setNote({ ok: false, text: (e as Error).message });
            }
          }} />
        </>
      )}
    </>
  );
}

type Row = { level: string; role: string };

function Rewards({ data, id, onSaved, onError }: { data: Levels; id: string;
  onSaved: (d: Levels, text: string) => void; onError: (text: string) => void }) {
  const { me } = useServer();
  const { settings } = useSettings(id, me);
  const [rows, setRows] = useState<Row[]>([]);
  const [stack, setStack] = useState(data.stack);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setRows(data.rewards.map((r) => ({ level: String(r.level), role: r.role })));
    setStack(data.stack);
  }, [data]);

  const roles = (settings?.roles ?? []).filter((r) => r.assignable);
  const dirty = JSON.stringify(rows) !== JSON.stringify(data.rewards.map((r) => ({ level: String(r.level), role: r.role })))
    || stack !== data.stack;

  async function save() {
    setBusy(true);
    try {
      const clean = rows.filter((r) => r.level && r.role).map((r) => ({ level: Number(r.level), role: r.role }));
      onSaved(await api.setRewards(id, clean, stack), "Level rewards saved.");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Level rewards" sub="A role handed out when someone reaches a level.">
      {rows.length === 0 && <Empty title="No rewards yet">Add a role for level 5, 10 or 25 to give people
        something to chat for.</Empty>}
      <ul className="reward-list">
        {rows.map((row, i) => (
          <li key={i}>
            <label>
              <span>Level</span>
              <input type="number" min={1} max={500} inputMode="numeric" value={row.level}
                onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, level: e.target.value } : r)))} />
            </label>
            <label className="grow">
              <span>Role</span>
              <select value={row.role} onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, role: e.target.value } : r)))}>
                <option value="">Pick a role</option>
                {roles.map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
              </select>
            </label>
            <button className="icon-btn" type="button" aria-label="Remove this reward"
              onClick={() => setRows(rows.filter((_, j) => j !== i))}>
              <Trash2 size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <div className="row-actions">
        <button className="btn small ghost" type="button" onClick={() => setRows([...rows,
          { level: String((Number(rows[rows.length - 1]?.level) || 0) + 5), role: "" }])}>
          <Plus size={15} aria-hidden="true" /> Add a reward
        </button>
        <label className="inline-toggle">
          <Toggle on={stack} label="Keep every reward role" onChange={setStack} />
          <span>Keep every reward role (off: only the highest)</span>
        </label>
      </div>
      <div className={`savebar${dirty ? " dirty" : ""}`}>
        <button className="btn" type="button" disabled={!dirty || busy} onClick={save}>
          {busy ? "Saving…" : dirty ? "Save rewards" : "No changes"}
        </button>
      </div>
    </Card>
  );
}

function Board({ data, onReset }: { data: Levels; id: string; onReset: (user: string, label: string) => void }) {
  return (
    <Card title="Leaderboard" sub={`${fmt(data.ranked)} member${data.ranked === 1 ? "" : "s"} with XP`}
      actions={data.board.length > 0 && <button className="btn small ghost danger" type="button"
        onClick={() => onReset("everyone", "everyone")}>Reset everyone</button>}>
      {data.board.length === 0 ? <Empty title="Nobody has XP yet">{data.on ? "Start chatting." :
        "Switch chat levels on to start."}</Empty> : (
        <ol className="board-list">
          {data.board.map((p) => (
            <li key={p.id}>
              <span className="place">{p.place}</span>
              {p.avatar ? <img src={p.avatar} alt="" width={32} height={32} /> : <span className="bl-ava big" />}
              <span className="who">
                <span className="name">{p.name}</span>
                <span className="xpbar" aria-hidden="true"><span style={{ width: `${p.progress * 100}%` }} /></span>
              </span>
              <span className="lvl">Level <b>{p.level}</b></span>
              <span className="muted small xp">{fmt(p.xp)} XP</span>
              <button className="icon-btn" type="button" aria-label={`Reset ${p.name}`}
                onClick={() => onReset(p.id, p.name)}>
                <Trash2 size={15} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
