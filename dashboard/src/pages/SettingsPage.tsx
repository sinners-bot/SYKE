import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import {
  api,
  ApiError,
  type ChannelChoice,
  type Field,
  type FieldValue,
  type Me,
  type RoleChoice,
  type Section,
  type Settings,
} from "../api";
import { Loading } from "./Servers";
import { AdminNav } from "./AdminNav";

const ACTION_LABELS: Record<string, string> = {
  tickets_panel: "Update the ticket panel",
  confess_panel: "Post the confessions panel again",
  verify_panel: "Post the Verify button again",
  voicemaster_setup: "Create a Join to Create channel",
};

// One fetch per server, reused while moving between sections and the other admin pages.
export const cache = new Map<string, Settings>();

export function useSettings(id: string, me: Me | null) {
  const [settings, setSettings] = useState<Settings | null>(cache.get(id) ?? null);
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => {
    if (!me?.user || cache.has(id)) return;
    api
      .settings(id)
      .then((s) => {
        cache.set(id, s);
        setSettings(s);
      })
      .catch(setError);
  }, [id, me]);
  return { settings, setSettings, error };
}

export default function SettingsPage({ me }: { me: Me | null }) {
  const { id = "", section = "general" } = useParams();
  const { settings, setSettings, error } = useSettings(id, me);

  if (me && !me.user) {
    return (
      <section className="page">
        <h1 className="title">Log in first</h1>
        <a className="btn" href={api.loginUrl}>
          Log in with Discord
        </a>
      </section>
    );
  }
  if (error) {
    return (
      <section className="page">
        <Link className="back" to={`/servers/${id}`}>
          Back to the server
        </Link>
        <h1 className="title">Can't open settings</h1>
        <p className="banner" role="alert">
          {error.message}
        </p>
      </section>
    );
  }
  if (!settings) return <Loading />;

  const current = settings.sections.find((s) => s.key === section);
  if (!current) {
    return (
      <section className="page">
        <h1 className="title">No such settings</h1>
        <Link className="btn" to={`/servers/${id}`}>
          Back to the server
        </Link>
      </section>
    );
  }

  function updated(next: Section) {
    const fresh = { ...settings!, sections: settings!.sections.map((s) => (s.key === next.key ? next : s)) };
    cache.set(id, fresh);
    setSettings(fresh);
  }

  return (
    <section className="page settings">
      <Link className="back" to={`/servers/${id}`}>
        Back to the server
      </Link>
      <AdminNav id={id} current="settings" />
      <nav className="tabs" aria-label="Settings">
        {settings.sections.map((s) => (
          <Link key={s.key} to={`/servers/${id}/settings/${s.key}`} aria-current={s.key === section ? "page" : undefined}>
            <span aria-hidden="true">{s.icon}</span> {s.name}
          </Link>
        ))}
      </nav>
      <Form key={current.key} serverId={id} section={current} settings={settings} onSaved={updated} />
    </section>
  );
}

function Form({
  serverId,
  section,
  settings,
  onSaved,
}: {
  serverId: string;
  section: Section;
  settings: Settings;
  onSaved: (s: Section) => void;
}) {
  const initial = useMemo(() => Object.fromEntries(section.fields.map((f) => [f.key, f.value])), [section]);
  const [values, setValues] = useState<Record<string, FieldValue>>(initial);
  const [status, setStatus] = useState<{ kind: "ok" | "err"; text: string; field?: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const changed = section.fields.filter((f) => JSON.stringify(values[f.key]) !== JSON.stringify(initial[f.key]));

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!changed.length) return;
    setBusy(true);
    setStatus(null);
    try {
      const out = await api.save(serverId, section.key, Object.fromEntries(changed.map((f) => [f.key, values[f.key]])));
      onSaved(out.section);
      setValues(Object.fromEntries(out.section.fields.map((f) => [f.key, f.value])));
      setStatus({ kind: "ok", text: out.changed ? "Saved. Your staff log shows the change." : "Nothing to change." });
    } catch (e) {
      const err = e as ApiError;
      setStatus({ kind: "err", text: err.message, field: err.field });
    } finally {
      setBusy(false);
    }
  }

  async function runAction() {
    if (!section.action) return;
    setBusy(true);
    setStatus(null);
    try {
      await api.action(serverId, section.action);
      setStatus({ kind: "ok", text: "Posted." });
    } catch (e) {
      setStatus({ kind: "err", text: (e as ApiError).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="form" onSubmit={save}>
      <h1 className="title">
        <span aria-hidden="true">{section.icon}</span> {section.name}
      </h1>
      <p className="lede">{section.blurb}</p>
      {section.fields.map((f) => (
        <Control
          key={f.key}
          field={f}
          value={values[f.key]}
          error={status?.kind === "err" && status.field === f.key ? status.text : undefined}
          channels={settings.channels}
          roles={settings.roles}
          settings={settings}
          onChange={(v) => setValues((old) => ({ ...old, [f.key]: v }))}
        />
      ))}
      <div className={changed.length ? "savebar dirty" : "savebar"}>
        <button className="btn" type="submit" disabled={busy || !changed.length}>
          {busy ? "Saving…" : changed.length ? `Save ${changed.length} change${changed.length > 1 ? "s" : ""}` : "No changes"}
        </button>
        {section.action && (
          <button className="btn ghost" type="button" onClick={runAction} disabled={busy || changed.length > 0}>
            {ACTION_LABELS[section.action] ?? "Post again"}
          </button>
        )}
        {status && !(status.kind === "err" && status.field) && (
          <p className={status.kind === "ok" ? "note ok" : "note err"} role="status">
            {status.text}
          </p>
        )}
      </div>
    </form>
  );
}

function Control({
  field,
  value,
  error,
  channels,
  roles,
  settings,
  onChange,
}: {
  field: Field;
  value: FieldValue;
  error?: string;
  channels: ChannelChoice[];
  roles: RoleChoice[];
  settings: Settings;
  onChange: (v: FieldValue) => void;
}) {
  const id = `f-${field.key}`;
  const help = field.help ? <p className="help">{field.help}</p> : null;
  const err = error ? (
    <p className="note err" role="alert">
      {error}
    </p>
  ) : null;

  if (field.type === "bool") {
    const on = Boolean(value);
    return (
      <div className="control toggle-row">
        <div>
          <span className="label" id={`${id}-l`}>
            {field.label}
          </span>
          {help}
          {err}
        </div>
        <button
          type="button"
          className={on ? "toggle on" : "toggle"}
          role="switch"
          aria-checked={on}
          aria-labelledby={`${id}-l`}
          onClick={() => onChange(!on)}
        >
          <span className={on ? "lamp on" : "lamp"} aria-hidden="true" />
          {on ? "On" : "Off"}
        </button>
      </div>
    );
  }

  let input: ReactNode;
  if (field.type === "channel") {
    const groups = new Map<string, ChannelChoice[]>();
    channels.forEach((c) => groups.set(c.category ?? "No category", [...(groups.get(c.category ?? "No category") ?? []), c]));
    input = (
      <select id={id} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">None</option>
        {[...groups].map(([name, list]) => (
          <optgroup key={name} label={name}>
            {list.map((c) => (
              <option key={c.id} value={c.id} disabled={!c.postable}>
                #{c.name}
                {c.postable ? "" : " (SYKE can't post here)"}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
    );
  } else if (field.type === "channels") {
    const picked = new Set((value as string[]) ?? []);
    input = (
      <div className="checks" id={id}>
        {channels.map((c) => (
          <label key={c.id} className="check">
            <input
              type="checkbox"
              checked={picked.has(c.id)}
              onChange={(e) => {
                const next = new Set(picked);
                if (e.target.checked) next.add(c.id);
                else next.delete(c.id);
                onChange([...next]);
              }}
            />
            <span>#{c.name}</span>
            {c.category && <span className="help inline">{c.category}</span>}
          </label>
        ))}
      </div>
    );
  } else if (field.type === "voice" || field.type === "category") {
    const list = field.type === "voice" ? settings.voices : settings.categories;
    input = (
      <select id={id} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">None</option>
        {list.map((c) => (
          <option key={c.id} value={c.id}>
            {field.type === "voice" ? "🔊 " : ""}
            {c.name}
          </option>
        ))}
      </select>
    );
  } else if (field.type === "select") {
    input = (
      <select id={id} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)}>
        {(field.options ?? []).map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    );
  } else if (field.type === "colour") {
    const hex = (value as string) || "";
    input = (
      <div className="colour-row">
        <input
          type="color"
          aria-label={`${field.label} picker`}
          value={/^#[0-9a-f]{6}$/i.test(hex) ? hex : "#8b5cf6"}
          onChange={(e) => onChange(e.target.value)}
        />
        <input id={id} type="text" value={hex} placeholder="#8b5cf6" onChange={(e) => onChange(e.target.value || null)} />
      </div>
    );
  } else if (field.type === "role") {
    input = (
      <select id={id} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">None</option>
        {roles.map((r) => (
          <option key={r.id} value={r.id} disabled={!r.assignable}>
            @{r.name}
            {r.assignable ? "" : " (above SYKE)"}
          </option>
        ))}
      </select>
    );
  } else if (field.type === "roles") {
    const picked = new Set((value as string[]) ?? []);
    input = (
      <div className="checks" id={id}>
        {roles
          .filter((r) => r.assignable || field.anyRole)
          .map((r) => (
            <label key={r.id} className="check">
              <input
                type="checkbox"
                checked={picked.has(r.id)}
                onChange={(e) => {
                  const next = new Set(picked);
                  if (e.target.checked) next.add(r.id);
                  else next.delete(r.id);
                  onChange([...next]);
                }}
              />
              <span style={r.colour ? { color: r.colour } : undefined}>@{r.name}</span>
            </label>
          ))}
      </div>
    );
  } else if (field.type === "longtext" || field.type === "words") {
    const text = field.type === "words" ? ((value as string[]) ?? []).join("\n") : ((value as string) ?? "");
    input = (
      <textarea
        id={id}
        rows={field.type === "words" ? 6 : 5}
        maxLength={field.max ?? undefined}
        placeholder={field.placeholder}
        value={text}
        onChange={(e) =>
          onChange(field.type === "words" ? e.target.value.split("\n") : e.target.value)
        }
      />
    );
  } else if (field.type === "number") {
    input = (
      <input
        id={id}
        type="number"
        inputMode="numeric"
        min={field.min}
        max={field.max ?? undefined}
        value={value === null || value === undefined ? "" : String(value)}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
    );
  } else {
    input = (
      <input
        id={id}
        type={field.type === "url" ? "url" : "text"}
        maxLength={field.max ?? undefined}
        placeholder={field.placeholder}
        value={(value as string) ?? ""}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
      />
    );
  }

  return (
    <div className="control">
      <label className="label" htmlFor={id}>
        {field.label}
      </label>
      {help}
      {input}
      {err}
    </div>
  );
}
