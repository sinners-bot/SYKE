import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, type Colour, type Me, type Palette } from "../api";
import { Loading } from "./Servers";
import { AdminNav, LoginFirst } from "./AdminNav";
import { useSettings } from "./SettingsPage";

function swatch(c: Colour) {
  return c.colours.length > 1 ? `linear-gradient(135deg, ${c.colours.join(", ")})` : c.colours[0];
}

export default function ColoursPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const { settings } = useSettings(id, me);
  const [data, setData] = useState<Palette | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [colour, setColour] = useState("#ff8800");
  const [colour2, setColour2] = useState("");
  const [channel, setChannel] = useState("");

  useEffect(() => {
    if (!me?.user) return;
    api.palette(id).then((p) => {
      setData(p);
      setChannel(p.channel ?? "");
    }).catch(setError);
  }, [id, me]);

  if (me && !me.user) return <LoginFirst />;
  if (error) return <Failed id={id} error={error} />;
  if (!data) return <Loading />;

  async function run(job: () => Promise<Palette>, done: string) {
    setBusy(true);
    setNote(null);
    try {
      setData(await job());
      setNote({ ok: true, text: done });
    } catch (e) {
      setNote({ ok: false, text: (e as ApiError).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="page">
      <Link className="back" to={`/servers/${id}`}>
        Back to the server
      </Link>
      <AdminNav id={id} current="colours" />
      <h1 className="title">Colours</h1>
      <p className="lede">
        The name colours members pick from. {data.palette.length} of {data.max}.{" "}
        {data.gradients ? "This server can use gradients." : "Gradients unlock at Boost Level 2."}
      </p>

      {data.palette.length === 0 ? (
        <div className="empty">
          <p>No colours yet.</p>
          <button className="btn" disabled={busy} onClick={() => run(() => api.defaultColours(id), "Added the default colours.")}>
            Add the 24 default colours{data.gradients ? " and gradients" : ""}
          </button>
        </div>
      ) : (
        <ul className="swatches editable">
          {data.palette.map((c, i) => (
            <li key={c.id} className="sw">
              <span className="dot" style={{ background: swatch(c) }} aria-hidden="true" />
              <span className="sw-name">
                {i + 1}. {c.name}
                <span className="help inline">{c.label}</span>
              </span>
              <button
                className="x"
                aria-label={`Delete ${c.name}`}
                disabled={busy}
                onClick={() => confirm(`Delete ${c.name}? Its role is deleted too.`) &&
                  run(() => api.deleteColour(id, c.id), `Deleted ${c.name}.`)}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}

      <form
        className="block form"
        onSubmit={(e) => {
          e.preventDefault();
          run(() => api.addColour(id, { colour, colour2: colour2 || undefined, name }), `Added ${name || colour}.`);
        }}
      >
        <h2 className="sub">Add a colour</h2>
        <div className="control">
          <label className="label" htmlFor="c-name">Name</label>
          <input id="c-name" value={name} maxLength={90} placeholder="Tangerine" onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="control">
          <span className="label">Colour</span>
          <div className="colour-row">
            <input type="color" aria-label="Colour" value={colour} onChange={(e) => setColour(e.target.value)} />
            {data.gradients && (
              <>
                <span className="help">to</span>
                <input
                  type="color"
                  aria-label="Second colour for a gradient"
                  value={colour2 || colour}
                  onChange={(e) => setColour2(e.target.value)}
                />
                {colour2 && (
                  <button type="button" className="link" onClick={() => setColour2("")}>
                    No gradient
                  </button>
                )}
              </>
            )}
            <span className="dot big-dot" style={{ background: colour2 ? `linear-gradient(135deg, ${colour}, ${colour2})` : colour }} />
          </div>
        </div>
        <button className="btn" type="submit" disabled={busy}>
          Add colour
        </button>
      </form>

      <section className="block">
        <h2 className="sub">The colour menu</h2>
        <p className="help">Post the picture and dropdown in a channel. Changes here update it by themselves.</p>
        <div className="bday">
          <select aria-label="Channel" value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">Pick a channel</option>
            {(settings?.channels ?? []).filter((c) => c.postable).map((c) => (
              <option key={c.id} value={c.id}>#{c.name}</option>
            ))}
          </select>
          <button
            className="btn small"
            disabled={busy || !channel}
            onClick={() => run(() => api.postColours(id, channel), "Posted the colour menu.")}
          >
            {data.channel === channel ? "Post it again" : "Post it there"}
          </button>
        </div>
      </section>
      {note && <p className={note.ok ? "note ok" : "note err"} role="status">{note.text}</p>}
    </section>
  );
}

export function Failed({ id, error }: { id: string; error: ApiError }) {
  return (
    <section className="page">
      <Link className="back" to={`/servers/${id}`}>
        Back to the server
      </Link>
      <p className="banner" role="alert">
        {error.message}
      </p>
    </section>
  );
}
