import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { PenLine, RotateCcw } from "lucide-react";
import { api, ApiError, type Library, type Look, type Me, type StudioPanel } from "../api";
import { useServer } from "../layout/ServerLayout";
import { DiscordPreview, type MentionCtx, type PreviewParts } from "../ui/discord";
import { PicturePicker } from "../ui/media";
import { Failed, Note, PageHead, Segmented, Skeleton, Toggle, type Notice } from "../ui/kit";
import { useSettings } from "./SettingsPage";

const SWATCHES = ["#8b5cf6", "#5865f2", "#3ba55c", "#1fb88f", "#faa61a", "#f47b67", "#ed4245", "#eb459e", "#ffffff", "#23272a"];
const CORNER_LABEL: Record<string, string> = { avatar: "Avatar", icon: "Server icon", none: "None" };
const TOKEN_HELP: Record<string, string> = {
  mention: "pings them", name: "their name", username: "their username", server: "server name",
  count: "member number", roast: "SYKE's roast", roles: "roles channel", colors: "colours channel",
  next_steps: "where to go next",
};

const same = (a: Look, b: Look) => JSON.stringify(a) === JSON.stringify(b);

function fill(text: string, values: Record<string, string>) {
  return text.replace(/\{(\w+)\}/g, (whole, key: string) => values[key] ?? whole);
}

export default function StudioPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const { detail } = useServer();
  const { settings } = useSettings(id, me);
  const [search, setSearch] = useSearchParams();
  const [panels, setPanels] = useState<StudioPanel[] | null>(null);
  const [library, setLibrary] = useState<Library | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Look | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Notice>(null);
  const [view, setView] = useState<"design" | "preview">("design");

  useEffect(() => {
    api.studio(id).then((s) => {
      setPanels(s.panels);
      setLibrary(s);
    }).catch((e: ApiError) => setError(e.message));
  }, [id]);

  const key = search.get("panel") ?? panels?.[0]?.key ?? "";
  const panel = panels?.find((p) => p.key === key) ?? panels?.[0];

  useEffect(() => {
    if (panel) setDraft({ ...panel.look });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panel?.key, panels]);

  const ctx: MentionCtx = useMemo(() => ({
    roles: new Map([
      ...(panels ?? []).flatMap((p) => (p.lines ?? []).map((l) => [l.id, { name: l.role, colour: l.colour }] as const)),
      ...(settings?.roles ?? []).map((r) => [r.id, { name: r.name, colour: r.colour }] as const),
    ]),
    channels: new Map((settings?.channels ?? []).map((c) => [c.id, c.name])),
  }), [settings, panels]);

  if (error) return <Failed text={error} />;
  if (!panels || !library || !panel || !draft) return <><PageHead title="Embed studio" /><Skeleton rows={8} /></>;

  const dirty = !same(draft, panel.look);
  const set = (patch: Partial<Look>) => setDraft((d) => (d ? { ...d, ...patch } : d));
  const has = (field: keyof Look) => panel.fields.includes(field);

  function pick(next: string) {
    if (next === panel?.key) return;
    if (dirty && !confirm("You have changes you haven't saved. Leave them?")) return;
    setSearch({ panel: next }, { replace: true });
    setNote(null);
  }

  async function save() {
    if (!panel || !draft) return;
    setBusy(true);
    setNote(null);
    try {
      const out = await api.saveLook(id, panel.key, draft);
      setPanels((list) => list?.map((p) => (p.key === panel.key ? out.panel : p)) ?? null);
      setNote({ ok: true, text: out.said });
    } catch (e) {
      setNote({ ok: false, text: (e as ApiError).message });
    } finally {
      setBusy(false);
    }
  }

  const values: Record<string, string> = {
    mention: `@${me?.user?.name ?? "newbie"}`, name: me?.user?.name ?? "Newbie", username: me?.user?.name ?? "newbie",
    server: detail.server.name, count: String(detail.server.members || 1),
    roast: "Joined at 3am with a default avatar. Bold strategy.", roles: "#roles", colors: "#colours",
    next_steps: "\n\nGrab your roles in #roles and a name colour in #colours.",
  };
  const sample = (text: string) => (panel.tokens.length ? fill(text, values) : text);
  const corner = draft.thumbnail || panel.defaults.thumbnail;
  const thumbnail = corner === "avatar" ? me?.user?.avatar ?? null : corner === "icon" ? detail.server.icon
    : corner.startsWith("http") ? corner : null;
  let title = sample(draft.title || panel.defaults.title);
  if (panel.emoji && /^[\p{L}\p{N}]/u.test(title)) title = `${panel.emoji} ${title}`;
  let text = sample(draft.text || panel.defaults.text);
  if (panel.lines) {
    const roles = panel.lines.map((l) => `${l.emoji ? `${l.emoji} ` : ""}<@&${l.id}>${l.label ? ` · ${l.label}` : ""}`);
    text = (draft.text ? `${draft.text}\n\n` : "") + (roles.join("\n") || "*No roles yet.*");
  }
  const parts: PreviewParts = {
    kind: panel.kind, colour: draft.colour || panel.defaults.colour, title, text,
    image: has("image") ? draft.image || null : null, thumbnail,
    footer: draft.nofooter ? null : sample(draft.footer || panel.defaults.footer) || null,
    fields: panel.embedFields, controls: panel.controls,
    extra: panel.swatches ? (
      <div className="dc-chart" aria-label="The colour chart">
        {(panel.swatches.length ? panel.swatches : SWATCHES).slice(0, 24).map((c, i) => <span key={i} style={{ background: c }} />)}
      </div>
    ) : undefined,
  };

  const limit = (k: string) => panel.limits[k] ?? 2000;
  const counter = (value: string, k: string) => (
    <span className={`count${value.length > limit(k) * 0.9 ? " near" : ""}`}>{value.length}/{limit(k)}</span>
  );
  const insert = (token: string) => {
    const box = document.getElementById("st-text") as HTMLTextAreaElement | null;
    const at = box?.selectionStart ?? draft.text.length;
    const end = box?.selectionEnd ?? at;
    const next = `${draft.text.slice(0, at)}{${token}}${draft.text.slice(end)}`;
    set({ text: next });
    requestAnimationFrame(() => {
      box?.focus();
      box?.setSelectionRange(at + token.length + 2, at + token.length + 2);
    });
  };

  return (
    <>
      <PageHead title="Embed studio" lede="Design every message SYKE posts: words, colours, pictures and GIFs. Saving updates the message in Discord straight away." />
      <div className="studio">
        <nav className="studio-list" aria-label="Messages">
          {panels.map((p) => (
            <button key={p.key} type="button" className={p.key === panel.key ? "on" : undefined}
              aria-current={p.key === panel.key ? "page" : undefined} onClick={() => pick(p.key)}>
              <span className="sl-icon" aria-hidden="true">{p.icon}</span>
              <span className="sl-text">
                <span className="sl-name">{p.name}</span>
                <span className="sl-sub">{p.channel ? `#${p.channel.name}` : "Not posted yet"}</span>
              </span>
            </button>
          ))}
          <Link className="sl-custom" to={`/servers/${id}/embeds`}>
            <span className="sl-icon" aria-hidden="true"><PenLine size={18} /></span>
            <span className="sl-text"><span className="sl-name">Your own embed</span>
              <span className="sl-sub">Post a new message as SYKE</span></span>
          </Link>
        </nav>

        <div className="studio-switch">
          <Segmented label="Show" value={view} onChange={setView}
            options={[{ value: "design", label: "Design" }, { value: "preview", label: "Preview" }]} />
        </div>

        <form className={`studio-edit card${view === "preview" ? " hide-phone" : ""}`}
          onSubmit={(e) => { e.preventDefault(); save(); }}>
          <div className="studio-head">
            <h2 className="card-title">{panel.icon} {panel.name}</h2>
            <p className="card-sub">{panel.about}</p>
          </div>

          {has("title") && (
            <div className="control">
              <label className="label" htmlFor="st-title">Title {counter(draft.title, "title")}</label>
              <input id="st-title" value={draft.title} maxLength={limit("title")} placeholder={panel.defaults.title}
                onChange={(e) => set({ title: e.target.value })} />
            </div>
          )}
          {has("text") && (
            <div className="control">
              <label className="label" htmlFor="st-text">Text {counter(draft.text, "text")}</label>
              <textarea id="st-text" rows={6} value={draft.text} maxLength={limit("text")}
                placeholder={panel.defaults.text || "Write something…"} onChange={(e) => set({ text: e.target.value })} />
              {panel.tokens.length > 0 && (
                <div className="tokens" aria-label="Fill-ins">
                  {panel.tokens.map((t) => (
                    <button key={t} type="button" className="token" title={TOKEN_HELP[t]} onClick={() => insert(t)}>
                      {`{${t}}`}
                    </button>
                  ))}
                </div>
              )}
              <span className="help">Discord formatting works: **bold**, *italic*, __underline__, &gt; quotes, # headings and - lists.</span>
            </div>
          )}

          {has("colour") && (
            <div className="control">
              <span className="label">Colour</span>
              <div className="swatches">
                {SWATCHES.map((c) => (
                  <button key={c} type="button" className={`swatch${(draft.colour || panel.defaults.colour).toLowerCase() === c ? " on" : ""}`}
                    style={{ background: c }} aria-label={`Use ${c}`} onClick={() => set({ colour: c })} />
                ))}
                <label className="swatch custom" title="Any colour">
                  <input type="color" aria-label="Pick any colour" value={draft.colour || panel.defaults.colour}
                    onChange={(e) => set({ colour: e.target.value })} />
                </label>
                {draft.colour && (
                  <button type="button" className="link small" onClick={() => set({ colour: null })}>SYKE's colour</button>
                )}
              </div>
            </div>
          )}

          {has("image") && (
            <PicturePicker id={id} label="Big picture" value={draft.image} library={library} setLibrary={setLibrary}
              onChange={(url) => set({ image: url })} help="Shown big under the text. GIFs play in Discord." />
          )}

          {has("thumbnail") && (
            <div className="control">
              <span className="label">Corner picture</span>
              <Segmented label="Corner picture" value={["avatar", "icon", "none"].includes(corner) ? corner : "custom"}
                onChange={(v) => set({ thumbnail: v === "custom" ? (draft.thumbnail.startsWith("http") ? draft.thumbnail : "custom") : v })}
                options={[...panel.corners.map((c) => ({ value: c, label: CORNER_LABEL[c] ?? c })), { value: "custom", label: "Picture" }]} />
              {!["avatar", "icon", "none"].includes(corner) && (
                <PicturePicker id={id} label="Corner picture" value={corner === "custom" ? "" : corner} library={library}
                  setLibrary={setLibrary} onChange={(url) => set({ thumbnail: url || panel.defaults.thumbnail })} />
              )}
            </div>
          )}

          {has("footer") && (
            <div className="control">
              <div className="label-row">
                <label className="label" htmlFor="st-footer">Footer {counter(draft.footer, "footer")}</label>
                <span className="inline-toggle">
                  <span className="muted small">Show</span>
                  <Toggle on={!draft.nofooter} label="Show the footer" onChange={(on) => set({ nofooter: !on })} />
                </span>
              </div>
              <input id="st-footer" value={draft.footer} maxLength={limit("footer")} disabled={!!draft.nofooter}
                placeholder={panel.defaults.footer || "Small text at the bottom"} onChange={(e) => set({ footer: e.target.value })} />
            </div>
          )}

          <div className={`savebar${dirty ? " dirty" : ""}`}>
            <button className="btn" type="submit" disabled={busy || !dirty || draft.thumbnail === "custom"}>
              {busy ? "Saving…" : panel.channel ? "Save and update" : "Save"}
            </button>
            <button className="btn ghost" type="button" disabled={busy}
              onClick={() => set({ title: panel.key.startsWith("menu-") ? draft.title : "", text: "", colour: null,
                image: "", thumbnail: "", footer: "", nofooter: false })}>
              <RotateCcw size={16} aria-hidden="true" /> SYKE's look
            </button>
            {dirty && <button className="link small" type="button" onClick={() => setDraft({ ...panel.look })}>Undo changes</button>}
          </div>
          <Note note={note} onDone={() => setNote(null)} />
        </form>

        <div className={`studio-preview${view === "design" ? " hide-phone" : ""}`}>
          <p className="muted small preview-label">
            Preview{panel.channel ? ` · #${panel.channel.name}` : ""}{panel.tokens.length ? " · with sample fill-ins" : ""}
          </p>
          <div className="dc">
            <DiscordPreview parts={parts} ctx={ctx} />
          </div>
        </div>
      </div>
    </>
  );
}
