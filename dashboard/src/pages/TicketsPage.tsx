import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, type Me, type Ticket, type Tickets } from "../api";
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

  const channels = data.mode === "channels";

  async function run(thread: string, work: () => Promise<Tickets>, done: string) {
    setBusy(thread);
    try {
      const out = await work();
      setData(out);
      const gone = out.said?.includes("deleted") ? " The channel is deleted in a few seconds." : "";
      setNote({ ok: true, text: done + gone });
    } catch (e) {
      setNote({ ok: false, text: (e as ApiError).message });
    } finally {
      setBusy("");
    }
  }

  function close(t: Ticket) {
    const reason = prompt(`Close ticket #${t.number}? Add a reason (optional):`, "");
    if (reason === null) return;
    run(t.thread, () => api.closeTicket(id, t.thread, reason),
      `Closed #${t.number}. The transcript went to your log channel and the member.`);
  }

  function remove(t: Ticket) {
    if (!confirm(`Delete ticket #${t.number}'s channel? This can't be undone. The transcript is already saved.`)) return;
    run(t.thread, () => api.deleteTicket(id, t.thread), `Deleted #${t.number}.`);
  }

  return (
    <section className="page">
      <Link className="back" to={`/servers/${id}`}>
        Back to the server
      </Link>
      <AdminNav id={id} current="tickets" />
      <h1 className="title">Tickets</h1>
      <p className="lede">
        {data.open.length} open, {data.closed.length} closed, {data.counter} opened in total.{" "}
        {channels ? "Each ticket has its own private channel." : "Tickets open as private threads."}{" "}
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
              {t.topic && <p className="t-topic">{t.topic}</p>}
              <p className="help">
                Opened by {t.member}
                {t.claimed ? `, claimed by ${t.claimed}` : ", not claimed yet"}
              </p>
              <div className="actions">
                <a className="btn small ghost" href={t.url} target="_blank" rel="noreferrer">
                  Open in Discord
                </a>
                <button className="btn small" disabled={busy === t.thread} onClick={() => close(t)}>
                  {busy === t.thread ? "Closing…" : "Close ticket"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {data.closed.length > 0 && (
        <>
          <h2 className="t-section">Closed</h2>
          <p className="help">
            You keep closed tickets, so they wait here. The member can't see them any more. Reopen one to let
            them back in, or delete the channel.
          </p>
          <ul className="tickets closed">
            {data.closed.map((t) => (
              <li key={t.thread}>
                <div className="t-head">
                  <strong>#{String(t.number).padStart(4, "0")}</strong>
                  <span className="tag">{KIND[t.kind] ?? t.kind}</span>
                  {t.closed_at ? <span className="help">closed {ago(t.closed_at)}</span> : null}
                </div>
                {t.topic && <p className="t-topic">{t.topic}</p>}
                <p className="help">
                  Opened by {t.member}
                  {t.closed_by ? `, closed by ${t.closed_by}` : ""}
                  {t.reason ? `: ${t.reason}` : ""}
                </p>
                <div className="actions">
                  <a className="btn small ghost" href={t.url} target="_blank" rel="noreferrer">
                    Open in Discord
                  </a>
                  <button className="btn small" disabled={busy === t.thread}
                    onClick={() => run(t.thread, () => api.reopenTicket(id, t.thread), `Reopened #${t.number}.`)}>
                    Reopen
                  </button>
                  <button className="btn small ghost danger" disabled={busy === t.thread} onClick={() => remove(t)}>
                    {busy === t.thread ? "Working…" : "Delete"}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
      <h2 className="t-section">Transcripts</h2>
      {(data.transcripts ?? []).length === 0 ? (
        <p className="help">Closed tickets show up here. Each one keeps its whole conversation.</p>
      ) : (
        <ul className="transcripts">
          {data.transcripts.map((t) => (
            <li key={t.id}>
              <a href={t.url} target="_blank" rel="noreferrer">
                <strong>#{String(t.number).padStart(4, "0")}</strong> {t.member}
              </a>
              <span className="help">
                {t.messages} message{t.messages === 1 ? "" : "s"}, closed {ago(t.at)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {note && <p className={note.ok ? "note ok" : "note err"} role="status">{note.text}</p>}
    </section>
  );
}
