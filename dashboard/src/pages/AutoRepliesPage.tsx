import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api, type AutoReplies, type ReactRule, type Responder, type Trigger } from "../api";
import { useServer } from "../layout/ServerLayout";
import { Card, Empty, Failed, Note, PageHead, Skeleton, Tabs, type Notice, useLoad } from "../ui/kit";
import { EmojiPicker } from "../ui/EmojiPicker";
import { useSettings } from "./SettingsPage";

const MODES: Record<string, string> = {
  word: "Has the word", exact: "Is exactly", contains: "Contains", start: "Starts with",
};
type View = "triggers" | "responders" | "rules";
type Kind = "responders" | "triggers" | "rules";
type Channel = { id: string; name: string };

export default function AutoRepliesPage() {
  const { detail, me } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.autoReplies(id), [id]);
  const [view, setView] = useState<View>("triggers");
  const [note, setNote] = useState<Notice>(null);

  const { settings } = useSettings(id, me);
  const channels: Channel[] = (settings?.channels ?? []).map((c) => ({ id: c.id, name: c.name }));

  async function save(kind: Kind, items: unknown[], text: string) {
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
        channels you pick. Each one can work everywhere or only in the channels you choose." />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={5} />}
      {data && (
        <>
          <Tabs label="Auto-replies" value={view} onChange={setView} tabs={[
            { value: "triggers", label: "Reaction triggers", count: data.triggers.length },
            { value: "responders", label: "Auto-replies", count: data.responders.length },
            { value: "rules", label: "Auto-react", count: data.rules.length },
          ]} />
          {view === "triggers" && <Triggers data={data} save={save} channels={channels} />}
          {view === "responders" && <Responders data={data} save={save} channels={channels} />}
          {view === "rules" && <Rules data={data} save={save} channels={channels} />}
        </>
      )}
    </>
  );
}

/** Every emoji in typed text, with or without spaces: 🔥😂 and <:pog:123> both work. */
function splitEmojis(raw: string): string[] {
  const out: string[] = [];
  const rest = raw.replace(/<a?:\w+:\d+>/g, (m) => { out.push(m); return " "; });
  const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
  for (const { segment } of seg.segment(rest)) {
    if (/\p{Extended_Pictographic}|\p{Regional_Indicator}/u.test(segment)) out.push(segment);
  }
  return [...new Set(out)];
}

type Save = (kind: Kind, items: unknown[], text: string) => Promise<boolean>;

/** Channels as removable chips plus a picker to add more. Empty means every channel, unless `need` is set. */
function ChannelChips({ value, onChange, channels, need, label }: {
  value: string[]; onChange: (v: string[]) => void; channels: Channel[]; need?: boolean; label: string;
}) {
  const name = (cid: string) => channels.find((c) => c.id === cid)?.name ?? "deleted channel";
  const left = channels.filter((c) => !value.includes(c.id));
  return (
    <div className="ch-chips">
      {value.length === 0 && <span className="help inline">{need ? "Pick at least one" : "Every channel"}</span>}
      {value.map((cid) => (
        <span className="ch-chip" key={cid}>
          #{name(cid)}
          <button type="button" aria-label={`Remove #${name(cid)}`} onClick={() => onChange(value.filter((c) => c !== cid))}>
            ×
          </button>
        </span>
      ))}
      {value.length < 25 && (
        <select aria-label={label} value="" onChange={(e) => e.target.value && onChange([...value, e.target.value])}>
          <option value="">{value.length ? "Add a channel…" : need ? "Pick a channel…" : "Only in…"}</option>
          {left.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
        </select>
      )}
    </div>
  );
}

function EmojiInput({ value, onChange, emojis, label, max = 3 }: {
  value: string[]; onChange: (v: string[]) => void; emojis: AutoReplies["emojis"]; label: string; max?: number;
}) {
  const [text, setText] = useState(value.join(" "));
  useEffect(() => setText(value.join(" ")), [value]);
  const commit = (raw: string) => onChange(splitEmojis(raw).slice(0, max));
  return (
    <div className="emoji-input">
      <input aria-label={label} value={text} placeholder="💀👍 (spaces optional)" onChange={(e) => setText(e.target.value)}
        onBlur={(e) => commit(e.target.value)} />
      <EmojiPicker trigger="add" align="right" value="" server={emojis} label={`Add an emoji to ${label.toLowerCase()}`}
        disabled={value.length >= max} onPick={(emoji) => emoji && onChange([...value, emoji].slice(0, max))} />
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

function Triggers({ data, save, channels }: { data: AutoReplies; save: Save; channels: Channel[] }) {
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
            <div className="field grow">
              <span className="field-label">Where</span>
              <ChannelChips label={`Channels for ${r.trigger || "this trigger"}`} value={r.channels ?? []}
                channels={channels} onChange={(v) => set(i, { channels: v })} />
            </div>
            <button className="icon-btn" type="button" aria-label="Remove this trigger"
              onClick={() => setRows(rows.filter((_, j) => j !== i))}>
              <Trash2 size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <button className="btn small ghost" type="button" onClick={() => setRows([...rows, { trigger: "", emojis: [], match: "word", channels: [] }])}>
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

function Responders({ data, save, channels }: { data: AutoReplies; save: Save; channels: Channel[] }) {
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
            <div className="field">
              <span className="field-label">Where</span>
              <ChannelChips label={`Channels for ${r.trigger || "this auto-reply"}`} value={r.channels ?? []}
                channels={channels} onChange={(v) => set(i, { channels: v })} />
            </div>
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
        { trigger: "", response: "", match: "word", reply: false, delete: false, channels: [] }])}>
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

function Rules({ data, save, channels }: { data: AutoReplies; save: Save; channels: Channel[] }) {
  const [rows, setRows] = useState<ReactRule[]>(data.rules);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRows(data.rules), [data]);
  const dirty = JSON.stringify(rows) !== JSON.stringify(data.rules);
  const set = (i: number, patch: Partial<ReactRule>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <Card sub="Every message in the channels you pick gets these reactions, like 👍 👎 in suggestions or 🔥 on art.
      Make as many as you like, each with its own channels.">
      {rows.length === 0 && <Empty title="No auto-reacts yet">Add one, like 👍 👎 in #suggestions.</Empty>}
      <ul className="editor-list stacked">
        {rows.map((r, i) => (
          <li key={i}>
            <div className="editor-row">
              <div className="field">
                <span className="field-label">React with</span>
                <EmojiInput label="Reactions" value={r.emojis} emojis={data.emojis} max={10}
                  onChange={(v) => set(i, { emojis: v })} />
              </div>
              <label className="field">
                <span className="field-label">On</span>
                <select value={r.only} onChange={(e) => set(i, { only: e.target.value as ReactRule["only"] })}>
                  <option value="all">Every message</option>
                  <option value="media">Only pictures and videos</option>
                </select>
              </label>
              <button className="icon-btn" type="button" aria-label="Remove this auto-react"
                onClick={() => setRows(rows.filter((_, j) => j !== i))}>
                <Trash2 size={16} aria-hidden="true" />
              </button>
            </div>
            <div className="field">
              <span className="field-label">In these channels</span>
              <ChannelChips label="Channels for this auto-react" need value={r.channels} channels={channels}
                onChange={(v) => set(i, { channels: v })} />
            </div>
          </li>
        ))}
      </ul>
      <button className="btn small ghost" type="button"
        onClick={() => setRows([...rows, { emojis: [], channels: [], only: "all" }])}>
        <Plus size={15} aria-hidden="true" /> Add an auto-react
      </button>
      <SaveBar dirty={dirty} busy={busy} label="Save auto-reacts" onSave={async () => {
        setBusy(true);
        await save("rules", rows, "Auto-reacts saved.");
        setBusy(false);
      }} />
    </Card>
  );
}
