import { useState } from "react";
import { Link } from "react-router-dom";
import { ExternalLink, FileText, Lock, RotateCcw, Star, Trash2 } from "lucide-react";
import { api, type Ticket, type TicketStats, type Tickets } from "../api";
import { useServer } from "../layout/ServerLayout";
import { TimeChart } from "../ui/charts";
import {
  Card, Empty, Failed, Note, PageHead, Segmented, Skeleton, Stat, Tabs, type Notice, ago, span, useLoad,
} from "../ui/kit";

const KIND: Record<string, string> = { support: "Support", verify: "Verification", nsfw: "NSFW access" };
type View = "open" | "closed" | "transcripts" | "stats";

export default function TicketsPage() {
  const { detail } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.tickets(id), [id]);
  const [view, setView] = useState<View>("open");
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState("");

  async function run(thread: string, work: () => Promise<Tickets>, done: string) {
    setBusy(thread);
    try {
      const out = await work();
      setData(out);
      const gone = out.said?.includes("deleted") ? " The channel is deleted in a few seconds." : "";
      setNote({ ok: true, text: done + gone });
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message });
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
    <>
      <PageHead title="Tickets" lede={data ? `${data.counter} opened in total. ${data.mode === "channels" ?
        "Each ticket gets its own private channel." : "Tickets open as private threads."}` : undefined}
        actions={<>
          <Link className="btn small ghost" to={`/servers/${id}/studio?panel=tickets`}>Design the panel</Link>
          <Link className="btn small ghost" to={`/servers/${id}/settings/tickets`}>Ticket settings</Link>
        </>} />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={5} />}
      {data && (
        <>
          <Tabs label="Tickets" value={view} onChange={setView} tabs={[
            { value: "open", label: "Open", count: data.open.length },
            { value: "closed", label: "Closed", count: data.closed.length },
            { value: "transcripts", label: "Transcripts", count: data.transcripts.length },
            { value: "stats", label: "Staff stats" },
          ]} />
          {view === "open" && (
            <Card>
              {data.open.length === 0 ? (
                <Empty title="No open tickets">{data.channel ? "All quiet." :
                  "Set up a ticket panel in Ticket settings so members can reach you."}</Empty>
              ) : (
                <ul className="ticket-list">
                  {data.open.map((t) => (
                    <li key={t.thread}>
                      <TicketHead t={t} />
                      <p className="muted small">
                        Opened by {t.member} {ago(t.at)}{t.claimed ? ` · claimed by ${t.claimed}` : " · not claimed yet"}
                      </p>
                      <div className="row-actions">
                        <a className="btn small ghost" href={t.url} target="_blank" rel="noreferrer">
                          <ExternalLink size={15} aria-hidden="true" /> Open in Discord
                        </a>
                        <button className="btn small" type="button" disabled={busy === t.thread} onClick={() => close(t)}>
                          <Lock size={15} aria-hidden="true" /> {busy === t.thread ? "Closing…" : "Close"}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
          {view === "closed" && (
            <Card sub="Only kept when “Keep closed tickets” is on. The member can't see these any more.">
              {data.closed.length === 0 ? <Empty title="Nothing waiting">Closed tickets are deleted after their
                transcript is saved.</Empty> : (
                <ul className="ticket-list">
                  {data.closed.map((t) => (
                    <li key={t.thread}>
                      <TicketHead t={t} />
                      <p className="muted small">
                        Opened by {t.member}{t.closed_by ? `, closed by ${t.closed_by}` : ""}
                        {t.closed_at ? ` ${ago(t.closed_at)}` : ""}{t.reason ? `: ${t.reason}` : ""}
                      </p>
                      <div className="row-actions">
                        <button className="btn small" type="button" disabled={busy === t.thread}
                          onClick={() => run(t.thread, () => api.reopenTicket(id, t.thread), `Reopened #${t.number}.`)}>
                          <RotateCcw size={15} aria-hidden="true" /> Reopen
                        </button>
                        <button className="btn small ghost danger" type="button" disabled={busy === t.thread}
                          onClick={() => remove(t)}>
                          <Trash2 size={15} aria-hidden="true" /> Delete
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
          {view === "transcripts" && (
            <Card sub="The whole conversation of every closed ticket. Only staff and the member can open them.">
              {data.transcripts.length === 0 ? <Empty title="No transcripts yet" /> : (
                <ul className="transcripts">
                  {data.transcripts.map((t) => (
                    <li key={t.id}>
                      <a href={t.url} target="_blank" rel="noreferrer">
                        <FileText size={16} aria-hidden="true" />
                        <strong>#{String(t.number).padStart(4, "0")}</strong> {t.member}
                      </a>
                      <span className="muted small">
                        {t.messages} message{t.messages === 1 ? "" : "s"}, closed {ago(t.at)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
          {view === "stats" && <Stats id={id} />}
        </>
      )}
    </>
  );
}

function TicketHead({ t }: { t: Ticket }) {
  return (
    <div className="t-head">
      <strong>#{String(t.number).padStart(4, "0")}</strong>
      <span className="chip">{KIND[t.kind] ?? t.kind}</span>
      {t.topic && <span className="t-topic">{t.topic}</span>}
    </div>
  );
}

function Stats({ id }: { id: string }) {
  const [days, setDays] = useState(30);
  const { data, error, reload } = useLoad<TicketStats>(() => api.ticketStats(id, days), [id, days]);
  if (error) return <Failed text={error} retry={reload} />;
  if (!data) return <Skeleton rows={5} />;
  return (
    <>
      <div className="stat-bar">
        <Segmented label="Time range" value={days} onChange={setDays}
          options={[{ value: 7, label: "7 days" }, { value: 30, label: "30 days" }, { value: 90, label: "90 days" }]} />
      </div>
      <div className="stats">
        <Stat label="Closed" value={data.closed} />
        <Stat label="First reply" value={span(data.first_response)} hint="median time until staff answered" />
        <Stat label="Time to close" value={span(data.resolution)} hint="median" />
        <Stat label="Rating" value={data.rating ? `${data.rating.toFixed(1)}★` : "—"}
          hint={data.ratings_on ? `${data.ratings} rating${data.ratings === 1 ? "" : "s"}` : "ratings are off"} />
      </div>
      <Card title="Closed per day">
        <TimeChart days={data.days} series={[{ name: "Closed", values: data.per_day }]} caption="Tickets closed per day"
          height={170} />
      </Card>
      <Card title="Staff" sub="Who helped, how fast, and how members rated it">
        {data.staff.length === 0 ? <Empty title="No staff activity yet" /> : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Staff</th>
                  <th scope="col" className="num">Handled</th>
                  <th scope="col" className="num">First reply</th>
                  <th scope="col" className="num">Rating</th>
                </tr>
              </thead>
              <tbody>
                {data.staff.map((s) => (
                  <tr key={s.id}>
                    <th scope="row">
                      <span className="person">
                        {s.avatar ? <img src={s.avatar} alt="" width={24} height={24} /> : <span className="bl-ava" />}
                        {s.name}
                      </span>
                    </th>
                    <td className="num">{s.handled}</td>
                    <td className="num">{span(s.first_response)}</td>
                    <td className="num">{s.rating ? `${s.rating.toFixed(1)}★ (${s.ratings})` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="What members said">
        {data.feedback.length === 0 ? <Empty title="No ratings yet">{data.ratings_on ? "Members rate their ticket from the closing DM." :
          "Switch on “Ask for a rating” in Ticket settings."}</Empty> : (
          <ul className="feedback">
            {data.feedback.map((f) => (
              <li key={f.number}>
                <span className="stars" aria-label={`${f.rating} out of 5 stars`}>
                  {Array.from({ length: 5 }, (_, i) => (
                    <Star key={i} size={14} aria-hidden="true" className={i < f.rating ? "lit" : undefined} />
                  ))}
                </span>
                <span>{f.comment || <span className="muted">No comment</span>}</span>
                <span className="muted small">#{String(f.number).padStart(4, "0")} · {f.member} · {ago(f.at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
