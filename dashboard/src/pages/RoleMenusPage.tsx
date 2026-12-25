import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { ChevronDown, Palette } from "lucide-react";
import { api, ApiError, type Control, type Library, type Look, type Me, type Menus, type RoleMenu, type Settings } from "../api";
import { useServer } from "../layout/ServerLayout";
import { DiscordPreview, type MentionCtx } from "../ui/discord";
import { cornerUrl, LookFields } from "../ui/look";
import { EmojiPicker } from "../ui/EmojiPicker";
import { Loading } from "./Servers";
import { LoginFirst } from "./AdminNav";
import { Failed } from "./ColoursPage";
import { useSettings } from "./SettingsPage";

const STYLES = [
  ["buttons", "Buttons"],
  ["dropdown", "Dropdown"],
  ["reactions", "Reactions"],
] as const;

const NO_LOOK: Look = { title: "", text: "", colour: null, image: "", thumbnail: "", footer: "", nofooter: false };
const blank = (channel = ""): RoleMenu => ({
  number: 0, channel, title: "", text: "", style: "buttons", exclusive: false, items: [], posted: false, look: NO_LOOK,
});
const FIELDS: (keyof Look)[] = ["colour", "image", "thumbnail", "footer"];

/** Which of SYKE's banners suits a menu, going by its title. */
const BANNER_WORDS: [string, RegExp][] = [
  ["pronouns", /pronoun/i],
  ["age", /\bages?\b|birthday|\b1[38]\+/i],
  ["location", /location|countr|region|continent|time ?zone|where/i],
  ["pings", /\bpings?\b|notif|alert/i],
  ["games", /\bgam(e|es|ing|er|ers)\b/i],
];
const bannerFor = (title: string) => BANNER_WORDS.find(([, words]) => words.test(title))?.[0];

function hint(style: RoleMenu["style"], exclusive: boolean) {
  const base = { buttons: "Press a button to get or drop a role.", dropdown: "Pick from the menu below. Untick to drop a role.",
    reactions: "React to get a role, remove your reaction to drop it." }[style];
  return exclusive ? `${base} You can hold one at a time.` : base;
}

export default function RoleMenusPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const { settings } = useSettings(id, me);
  const [data, setData] = useState<Menus | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [making, setMaking] = useState(false);
  const [library, setLibrary] = useState<Library | null>(null);

  useEffect(() => {
    if (!me?.user) return;
    api.menus(id).then(setData).catch(setError);
    api.studio(id).then(setLibrary).catch(() => undefined);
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
        <MenuEditor key={m.number} id={id} menu={m} settings={settings} maxItems={data.maxItems} onDone={setData}
          library={library} setLibrary={setLibrary} />
      ))}
      {data.menus.length === 0 && !making && <p className="help">No menus yet.</p>}
      {making ? (
        <MenuEditor id={id} menu={blank()} settings={settings} maxItems={data.maxItems} isNew
          library={library} setLibrary={setLibrary}
          onDone={(d) => { setData(d); setMaking(false); }} onCancel={() => setMaking(false)} />
      ) : (
        data.menus.length < data.maxMenus && (
          <button className="btn" onClick={() => setMaking(true)}>New role menu</button>
        )
      )}
    </section>
  );
}

function MenuEditor({ id, menu, settings, maxItems, isNew, onDone, onCancel, library, setLibrary }: {
  id: string; menu: RoleMenu; settings: Settings; maxItems: number; isNew?: boolean;
  onDone: (m: Menus) => void; onCancel?: () => void; library: Library | null; setLibrary: (l: Library) => void;
}) {
  const { detail } = useServer();
  const [draft, setDraft] = useState<RoleMenu>({ ...menu, look: menu.look ?? NO_LOOK });
  const [design, setDesign] = useState(isNew || !!(menu.look?.image || menu.look?.colour));
  const ctx: MentionCtx = useMemo(() => ({
    roles: new Map(settings.roles.map((r) => [r.id, { name: r.name, colour: r.colour }])),
    channels: new Map(settings.channels.map((c) => [c.id, c.name])),
  }), [settings]);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const roles = settings.roles.filter((r) => r.assignable);
  const set = (patch: Partial<RoleMenu>) => setDraft((d) => ({ ...d, ...patch }));

  async function save() {
    setBusy(true);
    setNote(null);
    const body = { title: draft.title, text: draft.text, style: draft.style, exclusive: draft.exclusive,
      items: draft.items, look: draft.look };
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
  const setLook = (patch: Partial<Look>) => setDraft((d) => ({ ...d, look: { ...d.look, ...patch } }));
  const roleName = (rid: string) => settings.roles.find((r) => r.id === rid)?.name ?? "Role";
  const lines = draft.items.filter((i) => i.role).map((i) => `${i.emoji ? `${i.emoji} ` : ""}<@&${i.role}>${i.label ? ` · ${i.label}` : ""}`);
  const controls: Control[] = draft.style === "dropdown" ? [{ type: "select", label: "Pick your roles…" }]
    : draft.style === "reactions" ? draft.items.filter((i) => i.emoji).map((i) => ({ type: "reaction" as const, label: "", emoji: i.emoji }))
    : draft.items.filter((i) => i.role).map((i) => ({ type: "button" as const, label: i.label || roleName(i.role), emoji: i.emoji, style: "secondary" }));
  const defaults = { colour: "#8b5cf6", thumbnail: "none", footer: hint(draft.style, draft.exclusive) };
  const fitsKey = bannerFor(draft.title);
  const fits = library?.banners?.find((b) => b.key === fitsKey);
  return (
    <form className="menu-card" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <div className="menu-head">
        <strong>{isNew ? "New menu" : `#${menu.number}`}</strong>
        {!isNew && <span className="help">in #{channel?.name ?? "a deleted channel"}</span>}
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
            <EmojiPicker value={item.emoji} server={settings.emojis ?? []} clearable
              label={`Emoji for ${item.role ? `@${roleName(item.role)}` : "this role"}`}
              onPick={(emoji) => set({ items: draft.items.map((x, j) => (j === i ? { ...x, emoji } : x)) })} />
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
      {fits && fits.url !== draft.look.image && (
        <div className="banner-tip">
          <img src={fits.url} alt="" />
          <div>
            <strong>There's a {fits.name} banner for this menu</strong>
            <span className="muted small">An animated GIF in SYKE's style, shown big under the roles.</span>
          </div>
          <button type="button" className="btn small" onClick={() => { setLook({ image: fits.url }); setDesign(true); }}>
            {draft.look.image ? "Use it instead" : "Add it"}
          </button>
        </div>
      )}
      <button type="button" className={`design-toggle${design ? " open" : ""}`} aria-expanded={design}
        onClick={() => setDesign((v) => !v)}>
        <Palette size={17} aria-hidden="true" /> Design: colour, pictures and GIFs
        <ChevronDown size={18} aria-hidden="true" />
      </button>
      {design && (
        <div className="menu-design">
          <div className="menu-design-fields">
            {library ? (
              <LookFields id={id} look={draft.look} set={setLook} defaults={defaults} corners={["none", "icon"]}
                fields={FIELDS} library={library} setLibrary={setLibrary} prefix={`m${menu.number}`} />
            ) : <p className="muted small">Loading the picture library…</p>}
          </div>
          <div className="menu-design-preview">
            <span className="muted small">Preview</span>
            <div className="dc">
              <DiscordPreview ctx={ctx} parts={{
                kind: "embed", colour: draft.look.colour || defaults.colour, title: draft.title || "Pick your roles",
                text: (draft.text ? `${draft.text}\n\n` : "") + (lines.join("\n") || "*No roles yet.*"),
                image: draft.look.image || null,
                thumbnail: cornerUrl(draft.look.thumbnail, defaults.thumbnail, { icon: detail.server.icon }),
                footer: draft.look.nofooter ? null : draft.look.footer || defaults.footer, controls,
              }} />
            </div>
          </div>
        </div>
      )}
      <div className="actions">
        <button className="btn small" type="submit" disabled={busy || draft.look.thumbnail === "custom"}>{isNew ? "Post menu" : "Save"}</button>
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
