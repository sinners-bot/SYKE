import { useState } from "react";
import { Link } from "react-router-dom";
import { CircleCheck, Circle } from "lucide-react";
import { api, type Insights, type System } from "../api";
import { useServer } from "../layout/ServerLayout";
import { BarList, Columns, Spark, TimeChart } from "../ui/charts";
import { Card, Failed, PageHead, Segmented, Skeleton, Stat, fmt, span, useLoad } from "../ui/kit";

const RANGES = [
  { value: 7, label: "7 days" },
  { value: 30, label: "30 days" },
  { value: 90, label: "90 days" },
];
const HOURS = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, "0")}:00`);
const PAGE: Record<string, string> = { colors: "colours", rolemenus: "rolemenus", yap: "yap", levels: "levels",
  giveaways: "giveaways", tickets: "tickets" };

/** What a new server should set up first, in order; done when the system is on. */
const SETUP = [
  { key: "logs", label: "Pick a log channel", why: "Every change and moderation action gets reported there." },
  { key: "verify", label: "Turn on verification", why: "New people press a button (or open a ticket) to get in." },
  { key: "welcome", label: "Welcome new members", why: "A card for everyone who gets verified." },
  { key: "tickets", label: "Set up tickets", why: "Members can reach staff privately." },
  { key: "automod", label: "Switch on automod", why: "Spam, invites and blocked words get removed." },
  { key: "yap", label: "Let SYKE yap", why: "Pick a channel where SYKE joins the conversation." },
];

export default function Overview() {
  const { detail } = useServer();
  if (!detail.admin) return <MemberView />;
  return <AdminView />;
}

function AdminView() {
  const { detail } = useServer();
  const id = detail.server.id;
  const [days, setDays] = useState(30);
  const { data, error, reload } = useLoad(() => api.insights(id, days), [id, days]);
  const systems = detail.systems;
  const todo = SETUP.filter((s) => systems.some((x) => x.key === s.key));
  const done = todo.filter((s) => systems.find((x) => x.key === s.key)?.on).length;

  return (
    <>
      <PageHead
        title={detail.server.name}
        lede={data ? <>Since {data.since ? new Date(`${data.since}T12:00:00Z`).toLocaleDateString() : "today"} ·
          times in {data.timezone.replace("_", " ")}</> : "How your server is doing."}
        actions={<Segmented label="Time range" value={days} options={RANGES} onChange={setDays} />}
      />
      {done < todo.length && <Checklist todo={todo} systems={systems} done={done} id={id} />}
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={6} />}
      {data && <Numbers data={data} id={id} />}
      <Card title="What's running" sub={`${systems.filter((s) => s.on).length} of ${systems.length} systems are on`}>
        <Systems items={systems} id={id} admin />
      </Card>
    </>
  );
}

function Checklist({ todo, systems, done, id }: {
  todo: typeof SETUP; systems: System[]; done: number; id: string;
}) {
  return (
    <Card title="Get set up" sub={`${done} of ${todo.length} done`} className="checklist">
      <div className="progress" aria-hidden="true">
        <span style={{ width: `${(done / todo.length) * 100}%` }} />
      </div>
      <ol>
        {todo.filter((step) => !systems.find((x) => x.key === step.key)?.on).map((step) => {
          const sys = systems.find((x) => x.key === step.key)!;
          const to = PAGE[sys.key] ? `/servers/${id}/${PAGE[sys.key]}` : sys.section ? `/servers/${id}/settings/${sys.section}` : null;
          return (
            <li key={step.key} className={sys.on ? "done" : undefined}>
              {sys.on ? <CircleCheck size={20} aria-hidden="true" /> : <Circle size={20} aria-hidden="true" />}
              <span>
                <strong>{step.label}</strong>
                <span className="muted small">{step.why}</span>
              </span>
              {!sys.on && to && (
                <Link className="btn small" to={to}>
                  Set up
                </Link>
              )}
              <span className="sr-only">{sys.on ? "Done" : "Not done yet"}</span>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

function Numbers({ data, id }: { data: Insights; id: string }) {
  const a = data.activity;
  const m = data.members;
  const t = data.syke.tickets;
  const joins = m.joins.reduce((x, y) => x + y, 0);
  const leaves = m.leaves.reduce((x, y) => x + y, 0);
  const quiet = a.total === 0;
  return (
    <>
      <div className="stats">
        <div className="stat-wrap">
          <Stat label="Messages" value={fmt(a.total)} delta={a.change} hint="counted from when SYKE started counting" />
          <Spark values={a.messages} />
        </div>
        <Stat label="People chatting" value={fmt(a.active_members)} hint={`of ${fmt(m.count)} members`} />
        <Stat label="Member change" value={`${m.net > 0 ? "+" : m.net < 0 ? "−" : ""}${fmt(Math.abs(m.net))}`}
          hint={`${fmt(joins)} joined, ${fmt(leaves)} left`} />
        <Stat label="Tickets closed" value={fmt(t.closed)}
          hint={t.rating ? `${t.rating.toFixed(1)}★ from ${t.ratings} rating${t.ratings === 1 ? "" : "s"}` :
            t.first_response ? `first reply in ${span(t.first_response)}` : "no ratings yet"} />
      </div>

      <div className="grid-2">
        <Card title="Messages per day" sub={quiet ? "Counting starts now: check back tomorrow." : undefined}
          className="span-2">
          <TimeChart days={data.days} series={[{ name: "Messages", values: a.messages }]}
            caption="Messages per day" height={220} />
        </Card>
        <Card title="Busiest hours" sub={`In ${data.timezone.replace("_", " ")}`}>
          <Columns labels={HOURS} values={a.hours} caption="Messages by hour of the day" />
        </Card>
        <Card title="Joins and leaves">
          <TimeChart days={data.days} series={[{ name: "Joined", values: m.joins }, { name: "Left", values: m.leaves }]}
            caption="People who joined and left per day" height={170} />
        </Card>
        <Card title="Top channels">
          <BarList items={a.channels} caption="Messages per channel" empty="No messages counted yet." />
        </Card>
        <Card title="Most active members">
          <BarList items={a.members} caption="Messages per member" empty="No messages counted yet." />
        </Card>
        <Card title="Moderation" sub={`${data.moderation.total} case${data.moderation.total === 1 ? "" : "s"}`}
          actions={<Link className="link" to={`/servers/${id}/settings/automod`}>Automod</Link>}>
          <BarList items={[...data.moderation.actions, ...data.moderation.automod.map((x) => ({
            name: `automod: ${x.name}`, count: x.count }))]} caption="Moderation cases by type"
            empty="No cases in this period. Quiet is good." />
          {data.moderation.security.length > 0 && (
            <p className="muted small">
              Protection stepped in {data.moderation.security.reduce((x, y) => x + y.count, 0)} time(s).
            </p>
          )}
        </Card>
        <Card title="Invites" sub="Who brought new people in">
          <BarList items={m.invites} caption="Joins per inviter" empty="SYKE needs Manage Server to see invites." />
        </Card>
        <Card title="SYKE in chat" actions={<Link className="link" to={`/servers/${id}/yap`}>Yap settings</Link>}>
          <TimeChart days={data.days} series={[{ name: "Times SYKE chimed in", values: data.syke.yaps }]}
            caption="How often SYKE joined the chat on its own" height={150} />
        </Card>
        <Card title="Commands used" sub={`${fmt(data.syke.command_total)} in total`}>
          <BarList items={data.syke.commands} caption="Most used commands" empty="No commands used yet." />
        </Card>
      </div>
    </>
  );
}

export function Systems({ items, id, admin }: { items: System[]; id: string; admin?: boolean }) {
  const groups = [...new Set(items.map((s) => s.group))];
  return (
    <div className="systems">
      {groups.map((g) => (
        <div key={g} className="sys-group">
          <p className="nav-title">{g}</p>
          <ul>
            {items.filter((s) => s.group === g).map((s) => {
              const to = admin ? (PAGE[s.key] ? `/servers/${id}/${PAGE[s.key]}` :
                s.section ? `/servers/${id}/settings/${s.section}` : null) : null;
              const body = (
                <>
                  <span className={`lamp${s.on ? " on" : ""}`} aria-hidden="true" />
                  <span className="sys-name">{s.name}</span>
                  {s.detail && <span className="sys-detail">{s.detail}</span>}
                  <span className="sr-only">{s.on ? "on" : "off"}</span>
                </>
              );
              return <li key={s.key}>{to ? <Link to={to}>{body}</Link> : <span>{body}</span>}</li>;
            })}
          </ul>
        </div>
      ))}
    </div>
  );
}

function MemberView() {
  const { detail } = useServer();
  const { server, systems } = detail;
  return (
    <>
      <PageHead title={server.name} lede={`${server.members.toLocaleString()} members. Here's what SYKE runs here.`} />
      <Link className="callout" to={`/servers/${server.id}/me`}>
        <span className="lamp on" aria-hidden="true" />
        <span>
          <strong>Your page</strong>
          <span className="muted small">Your colour, birthday, badges, wallet and voicemail</span>
        </span>
      </Link>
      {server.public && (
        <p className="muted">
          This server's <Link to={`/leaderboards/${server.id}`}>leaderboards</Link> are public. Share the link.
        </p>
      )}
      <Card title="Switched on here">
        {systems.length ? <Systems items={systems} id={server.id} /> : <p className="muted">Nothing yet.</p>}
      </Card>
    </>
  );
}
