import { useEffect, useState } from "react";
import { Plus, SmilePlus, Trash2 } from "lucide-react";
import { api, type AutoReplies, type Responder, type Trigger } from "../api";
import { useServer } from "../layout/ServerLayout";
import { Card, Empty, Failed, Note, PageHead, Skeleton, Tabs, type Notice, useLoad } from "../ui/kit";
import { useSettings } from "./SettingsPage";

const MODES: Record<string, string> = {
  word: "Has the word", exact: "Is exactly", contains: "Contains", start: "Starts with",
};
type View = "triggers" | "responders" | "channels";

export default function AutoRepliesPage() {
  const { detail } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.autoReplies(id), [id]);
  const [view, setView] = useState<View>("triggers");
  const [note, setNote] = useState<Notice>(null);

  async function save(kind: "responders" | "triggers" | "channels", items: unknown[], text: string) {
    try {
      setData(await api.saveAutoReplies(id, kind, items));
      setNote({ ok: true, text });
      return true;
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
      return false;
    }
  }

  return (
    <>
      <PageHead title="Auto-replies" lede="SYKE reacts to words, answers set phrases, and reacts to every message in
        channels you pick." />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={5} />}
      {data && (
        <>
          <Tabs label="Auto-replies" value={view} onChange={setView} tabs={[
            { value: "triggers", label: "Reaction triggers", count: data.triggers.length },
            { value: "responders", label: "Auto-replies", count: data.responders.length },
            { value: "channels", label: "Auto-react channels", count: data.channels.length },
          ]} />
          {view === "triggers" && <Triggers data={data} save={save} />}
          {view === "responders" && <Responders data={data} save={save} />}
          {view === "channels" && <ReactChannels data={data} save={save} id={id} />}
        </>
      )}
    </>
  );
}

type Save = (kind: "responders" | "triggers" | "channels", items: unknown[], text: string) => Promise<boolean>;

function EmojiInput({ value, onChange, emojis, label }: {
  value: string[]; onChange: (v: string[]) => void; emojis: AutoReplies["emojis"]; label: string;
}) {
  const [text, setText] = useState(value.join(" "));
  const [open, setOpen] = useState(false);
  useEffect(() => setText(value.join(" ")), [value]);
  const commit = (raw: string) => onChange(raw.split(/\s+/).filter(Boolean).slice(0, 3));
  return (
    <div className="emoji-input">
      <input aria-label={label} value={text} placeholder="💀 👍" onChange={(e) => setText(e.target.value)}
        onBlur={(e) => commit(e.target.value)} />
      {emojis.length > 0 && (
        <button type="button" className="icon-btn" aria-label="Server emojis" aria-expanded={open}
          onClick={() => setOpen((o) => !o)}>
          <SmilePlus size={17} aria-hidden="true" />
        </button>
      )}
      {open && (
        <div className="emoji-pop" role="listbox" aria-label="Server emojis">
          {emojis.map((e) => (
            <button key={e.id} type="button" role="option" aria-selected={false} title={e.name} onClick={() => {
              const next = [...value, e.tag].slice(0, 3);
              onChange(next);
              setOpen(false);
            }}>
              <img src={e.url} alt={e.name} width={24} height={24} loading="lazy" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function SaveBar({ dirty, busy, onSave, label }: { dirty: boolean; busy: boolean; onSave: () => void; label: string }) {
  return (
    <div className={`savebar${dirty ? " dirty" : ""}`}>
      <button className="btn" type="button" disabled={!dirty || busy} onClick={onSave}>
        {busy ? "Saving…" : dirty ? label : "No changes"}
      </button>
    </div>
  );
}

function Triggers({ data, save }: { data: AutoReplies; save: Save }) {
  const [rows, setRows] = useState<Trigger[]>(data.triggers);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRows(data.triggers), [data]);
  const dirty = JSON.stringify(rows) !== JSON.stringify(data.triggers);
  const set = (i: number, patch: Partial<Trigger>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <Card sub="When someone says a word, SYKE reacts with up to 3 emojis. Whole words by default: “dead” fires on
      “I'm dead”, not “deadline”.">
      {rows.length === 0 && <Empty title="No reaction triggers yet">Add one, like “dead” → 💀.</Empty>}
      <ul className="editor-list">
        {rows.map((r, i) => (
          <li key={i}>
            <label className="field">
              <span className="field-label">When a message…</span>
              <select value={r.match} onChange={(e) => set(i, { match: e.target.value })}>
                {data.modes.map((m) => <option key={m} value={m}>{MODES[m] ?? m}</option>)}
              </select>
            </label>
            <label className="field grow">
              <span className="field-label">Word or phrase</span>
              <input value={r.trigger} maxLength={100} onChange={(e) => set(i, { trigger: e.target.value })} />
            </label>
            <div className="field">
              <span className="field-label">React with</span>
              <EmojiInput label={`Emojis for ${r.trigger || "this trigger"}`} value={r.emojis} emojis={data.emojis}
                onChange={(v) => set(i, { emojis: v })} />
            </div>
            <button className="icon-btn" type="button" aria-label="Remove this trigger"
              onClick={() => setRows(rows.filter((_, j) => j !== i))}>
              <Trash2 size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <button className="btn small ghost" type="button" onClick={() => setRows([...rows, { trigger: "", emojis: [], match: "word" }])}>
        <Plus size={15} aria-hidden="true" /> Add a trigger
      </button>
      <SaveBar dirty={dirty} busy={busy} label="Save triggers" onSave={async () => {
        setBusy(true);
        await save("triggers", rows, "Reaction triggers saved.");
        setBusy(false);
      }} />
    </Card>
  );
}

function Responders({ data, save }: { data: AutoReplies; save: Save }) {
  const [rows, setRows] = useState<Responder[]>(data.responders);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRows(data.responders), [data]);
  const dirty = JSON.stringify(rows) !== JSON.stringify(data.responders);
  const set = (i: number, patch: Partial<Responder>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <Card sub="When someone says a phrase, SYKE answers. Replies can be embed scripts too ({embed}…).">
      {rows.length === 0 && <Empty title="No auto-replies yet">Add one, like “ip” → play.yourserver.net.</Empty>}
      <ul className="editor-list stacked">
        {rows.map((r, i) => (
          <li key={i}>
            <div className="editor-row">
              <label className="field">
                <span className="field-label">When a message…</span>
                <select value={r.match} onChange={(e) => set(i, { match: e.target.value })}>
                  {data.modes.map((m) => <option key={m} value={m}>{MODES[m] ?? m}</option>)}
                </select>
              </label>
              <label className="field grow">
                <span className="field-label">Trigger</span>
                <input value={r.trigger} maxLength={100} onChange={(e) => set(i, { trigger: e.target.value })} />
              </label>
              <button className="icon-btn" type="button" aria-label="Remove this auto-reply"
                onClick={() => setRows(rows.filter((_, j) => j !== i))}>
                <Trash2 size={16} aria-hidden="true" />
              </button>
            </div>
            <label className="field">
              <span className="field-label">SYKE answers</span>
              <textarea rows={2} maxLength={4000} value={r.response} onChange={(e) => set(i, { response: e.target.value })} />
            </label>
            <div className="checks-row">
              <label className="check"><input type="checkbox" checked={r.reply}
                onChange={(e) => set(i, { reply: e.target.checked })} /> As a reply</label>
              <label className="check"><input type="checkbox" checked={r.delete}
                onChange={(e) => set(i, { delete: e.target.checked })} /> Delete their message</label>
            </div>
          </li>
        ))}
      </ul>
      <button className="btn small ghost" type="button" onClick={() => setRows([...rows,
        { trigger: "", response: "", match: "word", reply: false, delete: false }])}>
        <Plus size={15} aria-hidden="true" /> Add an auto-reply
      </button>
      <SaveBar dirty={dirty} busy={busy} label="Save auto-replies" onSave={async () => {
        setBusy(true);
        await save("responders", rows, "Auto-replies saved.");
        setBusy(false);
      }} />
    </Card>
  );
}

function ReactChannels({ data, save, id }: { data: AutoReplies; save: Save; id: string }) {
  const { me } = useServer();
  const { settings } = useSettings(id, me);
  const original = data.channels.map((c) => ({ id: c.id, emojis: c.emojis }));
  const [rows, setRows] = useState(original);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRows(data.channels.map((c) => ({ id: c.id, emojis: c.emojis }))), [data]);
  const dirty = JSON.stringify(rows) !== JSON.stringify(original);
  return (
    <Card sub="Every message in these channels gets the same reactions, like 👍 👎 in a suggestions channel.">
      {rows.length === 0 && <Empty title="No auto-react channels" />}
      <ul className="editor-list">
        {rows.map((r, i) => (
          <li key={i}>
            <label className="field grow">
              <span className="field-label">Channel</span>
              <select value={r.id} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, id: e.target.value } : x)))}>
                <option value="">Pick a channel</option>
                {(settings?.channels ?? []).map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </label>
            <div className="field">
              <span className="field-label">Reactions</span>
              <EmojiInput label="Reactions" value={r.emojis} emojis={data.emojis}
                onChange={(v) => setRows(rows.map((x, j) => (j === i ? { ...x, emojis: v } : x)))} />
            </div>
            <button className="icon-btn" type="button" aria-label="Remove this channel"
              onClick={() => setRows(rows.filter((_, j) => j !== i))}>
              <Trash2 size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <button className="btn small ghost" type="button" onClick={() => setRows([...rows, { id: "", emojis: [] }])}>
        <Plus size={15} aria-hidden="true" /> Add a channel
      </button>
      <SaveBar dirty={dirty} busy={busy} label="Save channels" onSave={async () => {
        setBusy(true);
        await save("channels", rows, "Auto-react channels saved.");
        setBusy(false);
      }} />
    </Card>
  );
}
