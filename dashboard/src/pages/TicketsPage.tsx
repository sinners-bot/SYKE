import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, type Me, type Tickets } from "../api";
import { Loading } from "./Servers";
import { AdminNav, LoginFirst } from "./AdminNav";
import { Failed } from "./ColoursPage";

const KIND = { support: "🎫 Support", verify: "✅ Verification", nsfw: "🔞 NSFW access" } as Record<string, string>;

function ago(at: number) {
  const s = Math.max(0, Date.now() / 1000 - at);
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

export default function TicketsPage({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const [data, setData] = useState<Tickets | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState("");

  useEffect(() => {
    if (!me?.user) return;
    api.tickets(id).then(setData).catch(setError);
  }, [id, me]);

  if (me && !me.user) return <LoginFirst />;
  if (error) return <Failed id={id} error={error} />;
  if (!data) return <Loading />;

  async function close(thread: string, number: number) {
    const reason = prompt(`Close ticket #${number}? Add a reason (optional):`, "");
    if (reason === null) return;
    setBusy(thread);
    try {
      const out = await api.closeTicket(id, thread, reason);
      setData(out);
      setNote({ ok: true, text: `Closed #${number}. The transcript went to your log channel and the member.` });
    } catch (e) {
      setNote({ ok: false, text: (e as ApiError).message });
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="page">
      <Link className="back" to={`/servers/${id}`}>
        Back to the server
      </Link>
      <AdminNav id={id} current="tickets" />
      <h1 className="title">Tickets</h1>
      <p className="lede">
        {data.open.length} open, {data.counter} opened in total.{" "}
        <Link to={`/servers/${id}/settings/tickets`}>Ticket settings</Link>
      </p>
      {!data.channel && <p className="banner">Tickets are off. Pick a ticket channel in the ticket settings.</p>}
      {data.open.length === 0 ? (
        <p className="help">No open tickets. Nice.</p>
      ) : (
        <ul className="tickets">
          {data.open.map((t) => (
            <li key={t.thread}>
              <div className="t-head">
                <strong>#{String(t.number).padStart(4, "0")}</strong>
                <span className="tag">{KIND[t.kind] ?? t.kind}</span>
                <span className="help">{ago(t.at)}</span>
              </div>
              <p className="t-topic">{t.topic}</p>
              <p className="help">
                Opened by {t.member}
                {t.claimed ? `, claimed by ${t.claimed}` : ", not claimed yet"}
              </p>
              <div className="actions">
                <a className="btn small ghost" href={t.url} target="_blank" rel="noreferrer">
                  Open in Discord
                </a>
                <button className="btn small" disabled={busy === t.thread} onClick={() => close(t.thread, t.number)}>
                  {busy === t.thread ? "Closing…" : "Close ticket"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {note && <p className={note.ok ? "note ok" : "note err"} role="status">{note.text}</p>}
    </section>
  );
}
