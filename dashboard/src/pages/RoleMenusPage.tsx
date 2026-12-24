import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Palette } from "lucide-react";
import { api, ApiError, type Me, type Menus, type RoleMenu, type Settings } from "../api";
import { Loading } from "./Servers";
import { LoginFirst } from "./AdminNav";
import { Failed } from "./ColoursPage";
import { useSettings } from "./SettingsPage";

const STYLES = [
  ["buttons", "Buttons"],
  ["dropdown", "Dropdown"],
  ["reactions", "Reactions"],
] as const;

const blank = (channel = ""): RoleMenu => ({
  number: 0, channel, title: "", text: "", style: "buttons", exclusive: false, items: [], posted: false,
});

export default function RoleMenusPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const { settings } = useSettings(id, me);
  const [data, setData] = useState<Menus | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [making, setMaking] = useState(false);

  useEffect(() => {
    if (!me?.user) return;
    api.menus(id).then(setData).catch(setError);
  }, [id, me]);

  if (me && !me.user) return <LoginFirst />;
  if (error) return <Failed id={id} error={error} />;
  if (!data || !settings) return <Loading />;

  return (
    <section className="page">
      <h1 className="page-title">Role menus</h1>
      <p className="lede">
        Self-roles members pick with buttons, a dropdown or reactions. Saving updates the posted menu.
      </p>
      {data.menus.map((m) => (
        <MenuEditor key={m.number} id={id} menu={m} settings={settings} maxItems={data.maxItems} onDone={setData} />
      ))}
      {data.menus.length === 0 && !making && <p className="help">No menus yet.</p>}
      {making ? (
        <MenuEditor id={id} menu={blank()} settings={settings} maxItems={data.maxItems} isNew
          onDone={(d) => { setData(d); setMaking(false); }} onCancel={() => setMaking(false)} />
      ) : (
        data.menus.length < data.maxMenus && (
          <button className="btn" onClick={() => setMaking(true)}>New role menu</button>
        )
      )}
    </section>
  );
}

function MenuEditor({ id, menu, settings, maxItems, isNew, onDone, onCancel }: {
  id: string; menu: RoleMenu; settings: Settings; maxItems: number; isNew?: boolean;
  onDone: (m: Menus) => void; onCancel?: () => void;
}) {
  const [draft, setDraft] = useState<RoleMenu>(menu);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const roles = settings.roles.filter((r) => r.assignable);
  const set = (patch: Partial<RoleMenu>) => setDraft((d) => ({ ...d, ...patch }));

  async function save() {
    setBusy(true);
    setNote(null);
    const body = { title: draft.title, text: draft.text, style: draft.style, exclusive: draft.exclusive,
      items: draft.items };
    try {
      const out = isNew ? await api.createMenu(id, { ...body, channel: draft.channel })
        : await api.saveMenu(id, menu.number, body);
      onDone(out);
      setNote({ ok: true, text: out.warning ?? (isNew ? "Posted." : "Saved and updated in Discord.") });
    } catch (e) {
      setNote({ ok: false, text: (e as ApiError).message });
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!confirm(`Delete "${menu.title}"? Its message in Discord is deleted too.`)) return;
    setBusy(true);
    try {
      onDone(await api.deleteMenu(id, menu.number));
    } catch (e) {
      setNote({ ok: false, text: (e as ApiError).message });
      setBusy(false);
    }
  }

  const channel = settings.channels.find((c) => c.id === draft.channel);
  return (
    <form className="menu-card" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <div className="menu-head">
        <strong>{isNew ? "New menu" : `#${menu.number}`}</strong>
        {!isNew && <span className="help">in #{channel?.name ?? "a deleted channel"}</span>}
        {!isNew && (
          <Link className="btn small ghost design-link" to={`/servers/${id}/studio?panel=menu-${menu.number}`}>
            <Palette size={15} aria-hidden="true" /> Design
          </Link>
        )}
      </div>
      {isNew && (
        <div className="control">
          <label className="label" htmlFor={`m-ch-${menu.number}`}>Post it in</label>
          <select id={`m-ch-${menu.number}`} value={draft.channel} onChange={(e) => set({ channel: e.target.value })}>
            <option value="">Pick a channel</option>
            {settings.channels.filter((c) => c.postable).map((c) => (
              <option key={c.id} value={c.id}>#{c.name}</option>
            ))}
          </select>
        </div>
      )}
      <div className="control">
        <label className="label" htmlFor={`m-t-${menu.number}`}>Title</label>
        <input id={`m-t-${menu.number}`} value={draft.title} maxLength={200} onChange={(e) => set({ title: e.target.value })} />
      </div>
      <div className="control">
        <label className="label" htmlFor={`m-x-${menu.number}`}>Text</label>
        <textarea id={`m-x-${menu.number}`} rows={2} value={draft.text} maxLength={1500}
          onChange={(e) => set({ text: e.target.value })} />
      </div>
      <div className="seg" role="radiogroup" aria-label="Style">
        {STYLES.map(([value, label]) => (
          <button key={value} type="button" role="radio" aria-checked={draft.style === value}
            className={draft.style === value ? "on" : undefined} onClick={() => set({ style: value })}>
            {label}
          </button>
        ))}
        <button type="button" role="switch" aria-checked={draft.exclusive}
          className={draft.exclusive ? "on" : undefined} onClick={() => set({ exclusive: !draft.exclusive })}>
          One at a time
        </button>
      </div>
      <ul className="items">
        {draft.items.map((item, i) => (
          <li key={i}>
            <input className="emoji-in" aria-label="Emoji" value={item.emoji} placeholder="🙂" maxLength={60}
              onChange={(e) => set({ items: draft.items.map((x, j) => (j === i ? { ...x, emoji: e.target.value } : x)) })} />
            <select aria-label="Role" value={item.role}
              onChange={(e) => set({ items: draft.items.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)) })}>
              <option value="">Pick a role</option>
              {roles.map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
            </select>
            <input aria-label="Label" value={item.label} placeholder="Label (optional)" maxLength={80}
              onChange={(e) => set({ items: draft.items.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} />
            <button type="button" className="x" aria-label="Remove this role"
              onClick={() => set({ items: draft.items.filter((_, j) => j !== i) })}>×</button>
          </li>
        ))}
      </ul>
      {draft.items.length < maxItems && (
        <button type="button" className="link" onClick={() => set({ items: [...draft.items, { role: "", emoji: "", label: "" }] })}>
          + Add a role
        </button>
      )}
      <div className="actions">
        <button className="btn small" type="submit" disabled={busy}>{isNew ? "Post menu" : "Save"}</button>
        {isNew ? (
          <button className="btn small ghost" type="button" onClick={onCancel}>Cancel</button>
        ) : (
          <button className="btn small ghost danger" type="button" disabled={busy} onClick={remove}>Delete</button>
        )}
      </div>
      {note && <p className={note.ok ? "note ok" : "note err"} role="status">{note.text}</p>}
    </form>
  );
}
