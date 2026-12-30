import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, ApiError, type Colour, type Me, type MyLook, type MyPage as Page } from "../api";
import { Loading } from "./Servers";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
  "November", "December"];

function swatch(c: Colour) {
  return c.colours.length > 1 ? `linear-gradient(135deg, ${c.colours.join(", ")})` : c.colours[0];
}

function ago(at: number) {
  const s = Math.max(0, Date.now() / 1000 - at);
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

export default function MyPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [note, setNote] = useState<string>("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!me?.user) return;
    api.myPage(id).then(setPage).catch(setError);
  }, [id, me]);

  if (me && !me.user) {
    return (
      <section className="page">
        <h1 className="page-title">Log in first</h1>
        <a className="btn" href={api.loginUrl}>
          Log in with Discord
        </a>
      </section>
    );
  }
  if (error) {
    return (
      <section className="page">
        <p className="banner" role="alert">
          {error.message}
        </p>
      </section>
    );
  }
  if (!page) return <Loading />;

  async function colour(choice: { role?: string | null; random?: boolean }) {
    setBusy(true);
    try {
      const out = await api.myColour(id, choice);
      setPage(out);
      setNote(out.said ?? "");
    } catch (e) {
      setNote((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  const solids = page.colour.palette.filter((c) => !c.gradient);
  const gradients = page.colour.palette.filter((c) => c.gradient);
  const current = page.colour.current;

  return (
    <section className="page mine">
      <h1 className="page-title">Your page</h1>
      <p className="lede">Only you can see this.</p>

      <section className="block" aria-labelledby="colour-h">
        <h2 className="sub" id="colour-h">
          Name colour
        </h2>
        {page.colour.palette.length === 0 ? (
          <p className="help">This server has no colour list yet.</p>
        ) : (
          <>
            <p className="help">
              {current ? (
                <>
                  You're <strong style={{ color: current.colours[0] }}>{current.name}</strong>. Tap another to switch.
                </>
              ) : (
                "Tap a colour to wear it."
              )}
            </p>
            <Swatches list={solids} current={current} busy={busy} onPick={(c) => colour({ role: c.id })} />
            {gradients.length > 0 && (
              <>
                <h3 className="minor">Gradients</h3>
                <Swatches list={gradients} current={current} busy={busy} onPick={(c) => colour({ role: c.id })} />
              </>
            )}
            <div className="actions">
              <button className="btn ghost small" disabled={busy} onClick={() => colour({ random: true })}>
                Random colour
              </button>
              <button className="btn ghost small" disabled={busy || !current} onClick={() => colour({ role: null })}>
                Remove my colour
              </button>
            </div>
            {note && (
              <p className="note ok" role="status">
                {note}
              </p>
            )}
          </>
        )}
      </section>

      <section className="block stats" aria-label="Your numbers">
        {page.wallet && (
          <>
            <div>
              <span className="big">{page.wallet.balance.toLocaleString()}</span>
              <span className="help">{page.wallet.plural} in your wallet{page.wallet.rank ? `, #${page.wallet.rank}
                of ${page.wallet.of}` : ""}</span>
            </div>
            <div>
              <span className="big">{page.wallet.season.toLocaleString()}</span>
              <span className="help">earned this season</span>
            </div>
          </>
        )}
        <div>
          <span className="big">{page.games.counting.toLocaleString()}</span>
          <span className="help">numbers counted</span>
        </div>
        <div>
          <span className="big">{page.games.wordchain.toLocaleString()}</span>
          <span className="help">words chained</span>
        </div>
      </section>

      <Look id={id} />

      <section className="block" aria-labelledby="badges-h">
        <h2 className="sub" id="badges-h">
          Badges, {page.badges.unlocked.length} of {page.badges.total}
        </h2>
        {page.badges.unlocked.length === 0 ? (
          <p className="help">None yet. Type !achievements in the server to see how to earn them.</p>
        ) : (
          <ul className="badges">
            {page.badges.unlocked.map((b) => (
              <li key={b.key} title={b.how}>
                <span aria-hidden="true">{b.emoji}</span> {b.name}
              </li>
            ))}
          </ul>
        )}
      </section>

      <Birthday id={id} value={page.birthday} onSaved={setPage} />

      <section className="block" aria-labelledby="vm-h">
        <h2 className="sub" id="vm-h">
          Voicemail
        </h2>
        {page.voicemail.length === 0 ? (
          <p className="help">No messages. When you're AFK, people can leave you one.</p>
        ) : (
          <ul className="voicemail">
            {page.voicemail.map((m, i) => (
              <li key={i}>
                <span className="vm-from">
                  {m.name} <span className="help">{ago(m.at)}</span>
                </span>
                <span>{m.text}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </section>
  );
}

function Swatches({
  list,
  current,
  busy,
  onPick,
}: {
  list: Colour[];
  current: Colour | null;
  busy: boolean;
  onPick: (c: Colour) => void;
}) {
  return (
    <ul className="swatches">
      {list.map((c) => {
        const on = current?.id === c.id;
        return (
          <li key={c.id}>
            <button
              type="button"
              className={on ? "sw on" : "sw"}
              aria-pressed={on}
              disabled={busy}
              onClick={() => !on && onPick(c)}
              title={c.label}
            >
              <span className="dot" style={{ background: swatch(c) }} aria-hidden="true" />
              <span className="sw-name">{c.name}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function Birthday({
  id,
  value,
  onSaved,
}: {
  id: string;
  value: { month: number; day: number } | null;
  onSaved: (p: Page) => void;
}) {
  const [month, setMonth] = useState(value?.month ?? 1);
  const [day, setDay] = useState(value?.day ?? 1);
  const [note, setNote] = useState("");

  async function save(clear = false) {
    try {
      onSaved(await api.myBirthday(id, clear ? { clear: true } : { month, day }));
      setNote(clear ? "Birthday removed." : "Birthday saved. SYKE celebrates you on the day.");
    } catch (e) {
      setNote((e as ApiError).message);
    }
  }

  return (
    <section className="block" aria-labelledby="bday-h">
      <h2 className="sub" id="bday-h">
        Birthday
      </h2>
      <p className="help">
        {value ? `Saved: ${value.day} ${MONTHS[value.month - 1]}.` : "Not saved. SYKE wishes you a happy birthday on the day."}
      </p>
      <div className="bday">
        <select aria-label="Day" value={day} onChange={(e) => setDay(Number(e.target.value))}>
          {Array.from({ length: 31 }, (_, i) => (
            <option key={i + 1} value={i + 1}>
              {i + 1}
            </option>
          ))}
        </select>
        <select aria-label="Month" value={month} onChange={(e) => setMonth(Number(e.target.value))}>
          {MONTHS.map((m, i) => (
            <option key={m} value={i + 1}>
              {m}
            </option>
          ))}
        </select>
        <button className="btn small" type="button" onClick={() => save()}>
          Save birthday
        </button>
        {value && (
          <button className="btn small ghost" type="button" onClick={() => save(true)}>
            Remove
          </button>
        )}
      </div>
      {note && (
        <p className="note ok" role="status">
          {note}
        </p>
      )}
    </section>
  );
}


function Look({ id }: { id: string }) {
  const [look, setLook] = useState<MyLook | null>(null);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => {
    let live = true;
    api.myLook(id).then((l) => live && setLook(l)).catch(() => live && setLook(null));
    return () => { live = false; };
  }, [id]);
  if (!look || !look.on) return null;

  async function wear(body: { item?: string; slot?: string }, what: string) {
    setBusy(body.item ?? body.slot ?? "");
    try {
      setLook(await api.wear(id, body));
      setNote(what);
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  const kinds = ["background", "frame", "title", "accent"];
  return (
    <section className="block my-look" aria-labelledby="look-h">
      <h2 className="sub" id="look-h">Your look</h2>
      {look.preview && <img src={look.preview} alt="Your wallet with what you're wearing" width={1000} height={420} />}
      {look.owned.length === 0 ? (
        <p className="help">Backgrounds, avatar frames, titles and card colours from {look.shop ?? "the shop"} show
          here once you buy them (try <code>!backgrounds</code> and <code>!frames</code> in the server).</p>
      ) : kinds.map((kind) => {
        const mine = look.owned.filter((o) => o.kind === kind);
        if (!mine.length) return null;
        const worn = mine.find((o) => o.wearing);
        return (
          <div key={kind}>
            <p className="help">{mine[0].kindName}</p>
            <ul>
              {mine.map((o) => (
                <li key={o.item}>
                  <button className={`btn small${o.wearing ? "" : " ghost"}`} type="button" aria-pressed={o.wearing}
                    disabled={busy !== ""} onClick={() => wear({ item: o.item }, `Wearing ${o.name}.`)}>
                    {o.name}
                  </button>
                </li>
              ))}
              {worn && (
                <li>
                  <button className="btn small ghost" type="button" disabled={busy !== ""}
                    onClick={() => wear({ slot: kind }, `Took off ${worn.name}.`)}>None</button>
                </li>
              )}
            </ul>
          </div>
        );
      })}
      {note && <p className="note ok" role="status">{note}</p>}
    </section>
  );
}
