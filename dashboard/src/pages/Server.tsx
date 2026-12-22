import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, type Me, type ServerDetail, type System } from "../api";
import { Icon, Loading } from "./Servers";
import { AdminNav } from "./AdminNav";

const GROUPS = ["Members", "Community", "Fun", "Safety"];
const PAGE: Record<string, string> = { colors: "colours", rolemenus: "rolemenus" };

export default function Server({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const [data, setData] = useState<ServerDetail | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    if (!me?.user) return;
    setData(null);
    api.server(id).then(setData).catch(setError);
  }, [id, me]);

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
        <Link className="back" to="/servers">
          Your servers
        </Link>
        <h1 className="title">Can't open this server</h1>
        <p className="banner" role="alert">
          {error.message}
        </p>
      </section>
    );
  }
  if (!data) return <Loading />;

  const { server, admin, systems } = data;
  const on = systems.filter((s) => s.on).length;

  return (
    <section className="page">
      <Link className="back" to="/servers">
        Your servers
      </Link>
      <div className="server-head">
        <Icon server={server} size={72} />
        <div>
          <h1 className="title">{server.name}</h1>
          <p className="row-sub">
            {server.members.toLocaleString()} members, {admin ? "you're an admin" : "you're a member"}
          </p>
        </div>
      </div>

      <Link className="mine-link" to={`/servers/${server.id}/me`}>
        <span className="lamp on" aria-hidden="true" />
        <span>
          <strong>Your page</strong>
          <span className="help">Your colour, birthday, badges, wallet and voicemail here</span>
        </span>
        <span className="chev" aria-hidden="true">›</span>
      </Link>
      {server.public && (
        <p className="more">
          This server's <Link to={`/leaderboards/${server.id}`}>leaderboards</Link> are public. Share the link.
        </p>
      )}

      {admin ? (
        <>
          <AdminNav id={server.id} current="" />
          <p className="lede">
            {on} of {systems.length} SYKE systems are on here. Open one to change it. Every change shows up in your
            staff log with your name on it.
          </p>
          <div className="board">
            {GROUPS.map((group) => {
              const items = systems.filter((s) => s.group === group);
              return items.length ? <Group key={group} name={group} items={items} serverId={server.id} /> : null;
            })}
          </div>
          <p className="more">
            Also in <Link to={`/servers/${server.id}/settings/general`}>Settings</Link>: prefix and timezone, the
            economy, public leaderboards, join and leave messages, birthdays, boosts, the starboard and bump reminders.
          </p>
        </>
      ) : (
        <>
          <p className="lede">What SYKE runs in {server.name}:</p>
          {systems.length === 0 ? (
            <p className="lede">Nothing yet. The admins haven't switched anything on.</p>
          ) : (
            <div className="board">
              {GROUPS.map((group) => {
                const items = systems.filter((s) => s.group === group);
                return items.length ? <Group key={group} name={group} items={items} /> : null;
              })}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Group({ name, items, serverId }: { name: string; items: System[]; serverId?: string }) {
  return (
    <section className="group" aria-label={name}>
      <h2 className="group-name">{name}</h2>
      <ul>
        {items.map((s) => {
          const inside = (
            <>
              <span className={s.on ? "lamp on" : "lamp"} aria-hidden="true" />
              <span className="switch-icon" aria-hidden="true">
                {s.icon}
              </span>
              <span className="switch-main">
                <span className="switch-name">{s.name}</span>
                {s.detail ? <span className="switch-detail">{s.detail}</span> : null}
              </span>
              <span className="state">{s.on ? "On" : "Off"}</span>
              {serverId && (s.section || PAGE[s.key]) ? <span className="chev" aria-hidden="true">›</span> : null}
            </>
          );
          return (
            <li key={s.key} className={s.on ? "is-on" : undefined}>
              {serverId && (s.section || PAGE[s.key]) ? (
                <Link className="switch" to={`/servers/${serverId}/${PAGE[s.key] ?? `settings/${s.section}`}`}>
                  {inside}
                </Link>
              ) : (
                <div className="switch">{inside}</div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
