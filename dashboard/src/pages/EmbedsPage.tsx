import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { api, ApiError, type EmbedDraft, type EmbedField, type Library, type Me } from "../api";
import { Loading } from "./Servers";
import { LoginFirst } from "./AdminNav";
import { useSettings } from "./SettingsPage";
import { DiscordPreview, type MentionCtx } from "../ui/discord";
import { PicturePicker } from "../ui/media";
import { PageHead } from "../ui/kit";

const EMPTY: EmbedDraft = { content: "", embed: { title: "", description: "", colour: "#8b5cf6", fields: [] }, buttons: [] };

export default function EmbedsPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const { settings } = useSettings(id, me);
  const [draft, setDraft] = useState<EmbedDraft>(EMPTY);
  const [channel, setChannel] = useState("");
  const [link, setLink] = useState("");
  const [saved, setSaved] = useState<{ name: string; data: EmbedDraft }[]>([]);
  const [note, setNote] = useState<{ ok: boolean; text: string; url?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [library, setLibrary] = useState<Library | null>(null);

  useEffect(() => {
    if (!me?.user) return;
    api.savedEmbeds(id).then((s) => setSaved(s.saved)).catch(() => undefined);
    api.studio(id).then(setLibrary).catch(() => undefined);
  }, [id, me]);
  const ctx: MentionCtx = useMemo(() => ({
    roles: new Map((settings?.roles ?? []).map((r) => [r.id, { name: r.name, colour: r.colour }])),
    channels: new Map((settings?.channels ?? []).map((c) => [c.id, c.name])),
  }), [settings]);

  if (me && !me.user) return <LoginFirst />;
  if (!settings) return <Loading />;

  const e = draft.embed;
  const setE = (patch: Partial<EmbedDraft["embed"]>) => setDraft((d) => ({ ...d, embed: { ...d.embed, ...patch } }));
  const fields = e.fields ?? [];
  const setField = (i: number, patch: Partial<EmbedField>) =>
    setE({ fields: fields.map((f, j) => (j === i ? { ...f, ...patch } : f)) });

  async function run(job: () => Promise<void>) {
    setBusy(true);
    setNote(null);
    try {
      await job();
    } catch (err) {
      setNote({ ok: false, text: (err as ApiError).message });
    } finally {
      setBusy(false);
    }
  }

  const send = () => run(async () => {
    const out = await api.sendEmbed(id, { ...draft, ...(link ? { link } : { channel }) });
    setNote({ ok: true, text: out.edited ? "Message updated." : "Posted.", url: out.url });
  });
  const load = () => run(async () => {
    const got = await api.loadEmbed(id, link);
    setDraft({ content: got.content ?? "", embed: { colour: "#8b5cf6", fields: [], ...got.embed }, buttons: got.buttons ?? [] });
    setNote({ ok: true, text: "Loaded. Change it, then press Update message." });
  });
  const saveAs = () => run(async () => {
    const name = prompt("Name this embed:", e.title || "My embed");
    if (!name) return;
    const out = await api.saveEmbeds(id, [...saved.filter((s) => s.name !== name), { name, data: draft }]);
    setSaved(out.saved);
    setNote({ ok: true, text: `Saved as "${name}".` });
  });
  const forget = (name: string) => run(async () => {
    setSaved((await api.saveEmbeds(id, saved.filter((s) => s.name !== name))).saved);
  });

  return (
    <section>
      <PageHead title="Your own embed" lede="Build a message with an embed and buttons, then post it as SYKE or update one SYKE already posted. Mentions never ping."
        actions={<Link className="btn small ghost" to={`/servers/${id}/studio`}><ArrowLeft size={16} aria-hidden="true" /> Embed studio</Link>} />

      {saved.length > 0 && (
        <div className="saved">
          <span className="help">Saved:</span>
          {saved.map((s) => (
            <span key={s.name} className="chip">
              <button type="button" className="link" onClick={() => setDraft(s.data)}>{s.name}</button>
              <button type="button" className="x" aria-label={`Forget ${s.name}`} onClick={() => forget(s.name)}>×</button>
            </span>
          ))}
        </div>
      )}

      <div className="embed-grid">
        <div className="form">
          <Text label="Message above the embed" value={draft.content ?? ""} max={2000} long
            onChange={(v) => setDraft((d) => ({ ...d, content: v }))} />
          <Text label="Title" value={e.title ?? ""} max={256} onChange={(v) => setE({ title: v })} />
          <Text label="Description" value={e.description ?? ""} max={4096} long onChange={(v) => setE({ description: v })} />
          <div className="control">
            <span className="label">Colour</span>
            <div className="colour-row">
              <input type="color" aria-label="Embed colour" value={e.colour || "#8b5cf6"} onChange={(ev) => setE({ colour: ev.target.value })} />
              <input type="text" value={e.colour ?? ""} onChange={(ev) => setE({ colour: ev.target.value })} />
            </div>
          </div>
          <Text label="Author line" value={e.author ?? ""} max={256} onChange={(v) => setE({ author: v })} />
          {library ? (
            <>
              <PicturePicker id={id} label="Big picture" value={e.image ?? ""} library={library} setLibrary={setLibrary}
                onChange={(v) => setE({ image: v })} />
              <PicturePicker id={id} label="Corner picture" value={e.thumbnail ?? ""} library={library}
                setLibrary={setLibrary} onChange={(v) => setE({ thumbnail: v })} />
            </>
          ) : (
            <>
              <Text label="Image link" value={e.image ?? ""} max={1000} onChange={(v) => setE({ image: v })} placeholder="https://" />
              <Text label="Thumbnail link" value={e.thumbnail ?? ""} max={1000} onChange={(v) => setE({ thumbnail: v })} placeholder="https://" />
            </>
          )}
          <Text label="Footer" value={e.footer ?? ""} max={2048} onChange={(v) => setE({ footer: v })} />
          <label className="check">
            <input type="checkbox" checked={!!e.timestamp} onChange={(ev) => setE({ timestamp: ev.target.checked })} />
            Show the time it was posted
          </label>

          <h2 className="minor">Fields</h2>
          {fields.map((f, i) => (
            <div key={i} className="field-row">
              <input aria-label="Field name" placeholder="Name" value={f.name} maxLength={256} onChange={(ev) => setField(i, { name: ev.target.value })} />
              <textarea aria-label="Field value" placeholder="Value" rows={2} value={f.value} maxLength={1024}
                onChange={(ev) => setField(i, { value: ev.target.value })} />
              <label className="check">
                <input type="checkbox" checked={f.inline} onChange={(ev) => setField(i, { inline: ev.target.checked })} /> Side by side
              </label>
              <button type="button" className="x" aria-label="Remove field" onClick={() => setE({ fields: fields.filter((_, j) => j !== i) })}>×</button>
            </div>
          ))}
          {fields.length < 25 && (
            <button type="button" className="link" onClick={() => setE({ fields: [...fields, { name: "", value: "", inline: false }] })}>+ Add a field</button>
          )}

          <h2 className="minor">Link buttons</h2>
          {draft.buttons.map((b, i) => (
            <div key={i} className="field-row">
              <input aria-label="Button label" placeholder="Label" value={b.label} maxLength={80}
                onChange={(ev) => setDraft((d) => ({ ...d, buttons: d.buttons.map((x, j) => (j === i ? { ...x, label: ev.target.value } : x)) }))} />
              <input aria-label="Button link" placeholder="https://" value={b.url}
                onChange={(ev) => setDraft((d) => ({ ...d, buttons: d.buttons.map((x, j) => (j === i ? { ...x, url: ev.target.value } : x)) }))} />
              <button type="button" className="x" aria-label="Remove button"
                onClick={() => setDraft((d) => ({ ...d, buttons: d.buttons.filter((_, j) => j !== i) }))}>×</button>
            </div>
          ))}
          {draft.buttons.length < 5 && (
            <button type="button" className="link" onClick={() => setDraft((d) => ({ ...d, buttons: [...d.buttons, { label: "", url: "" }] }))}>+ Add a button</button>
          )}
        </div>

        <div className="preview-col">
          <span className="help">Preview</span>
          <div className="dc">
            {draft.content || e.title || e.description || e.image || e.author || (e.fields ?? []).length ? (
              <DiscordPreview ctx={ctx} parts={{
                kind: "embed", content: draft.content, author: e.author, timestamp: !!e.timestamp,
                colour: e.colour || "#8b5cf6", title: e.title ?? "", text: e.description ?? "",
                image: /^https?:\/\//.test(e.image ?? "") ? e.image ?? null : null,
                thumbnail: /^https?:\/\//.test(e.thumbnail ?? "") ? e.thumbnail ?? null : null,
                footer: e.footer || null, fields: (e.fields ?? []).map((f) => ({ name: f.name, value: f.value })),
                controls: draft.buttons.map((b) => ({ type: "button" as const, label: b.label || "Button", style: "link" })),
              }} />
            ) : <p className="help">Start typing and it shows up here.</p>}
          </div>
          <div className="send">
            <div className="control">
              <label className="label" htmlFor="e-ch">Post in</label>
              <select id="e-ch" value={channel} disabled={!!link} onChange={(ev) => setChannel(ev.target.value)}>
                <option value="">Pick a channel</option>
                {settings.channels.filter((c) => c.postable).map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </div>
            <div className="control">
              <label className="label" htmlFor="e-link">…or update a SYKE message</label>
              <input id="e-link" value={link} placeholder="Paste its message link" onChange={(ev) => setLink(ev.target.value)} />
              {link && <button type="button" className="link" disabled={busy} onClick={load}>Load it into the editor</button>}
            </div>
            <div className="actions">
              <button className="btn" disabled={busy || (!link && !channel)} onClick={send}>{link ? "Update message" : "Post"}</button>
              <button className="btn ghost" disabled={busy} onClick={saveAs}>Save</button>
              <button className="btn ghost" disabled={busy} onClick={() => { setDraft(EMPTY); setLink(""); }}>Clear</button>
            </div>
            {note && (
              <p className={note.ok ? "note ok" : "note err"} role="status">
                {note.text} {note.url && <a href={note.url} target="_blank" rel="noreferrer">See it in Discord</a>}
              </p>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}

function Text({ label, value, max, long, placeholder, onChange }: {
  label: string; value: string; max: number; long?: boolean; placeholder?: string; onChange: (v: string) => void;
}) {
  const id = `e-${label.replace(/\W+/g, "-").toLowerCase()}`;
  return (
    <div className="control">
      <label className="label" htmlFor={id}>{label}</label>
      {long ? (
        <textarea id={id} rows={4} value={value} maxLength={max} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input id={id} value={value} maxLength={max} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      )}
    </div>
  );
}
