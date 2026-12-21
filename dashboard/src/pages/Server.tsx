import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, type Me, type ServerDetail, type System } from "../api";
import { Icon, Loading } from "./Servers";

const GROUPS = ["Members", "Community", "Fun", "Safety"];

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

      {admin ? (
        <>
          <p className="lede">
            {on} of {systems.length} SYKE systems are on here. Changing them from this page comes in the next update;
            for now, run <code>{server.prefix}setupwizard</code> in the server.
          </p>
          <div className="board">
            {GROUPS.map((group) => {
              const items = systems.filter((s) => s.group === group);
              return items.length ? <Group key={group} name={group} items={items} /> : null;
            })}
          </div>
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

function Group({ name, items }: { name: string; items: System[] }) {
  return (
    <section className="group" aria-label={name}>
      <h2 className="group-name">{name}</h2>
      <ul>
        {items.map((s) => (
          <li key={s.key} className={s.on ? "switch is-on" : "switch"}>
            <span className={s.on ? "lamp on" : "lamp"} aria-hidden="true" />
            <span className="switch-icon" aria-hidden="true">
              {s.icon}
            </span>
            <span className="switch-main">
              <span className="switch-name">{s.name}</span>
              {s.detail ? <span className="switch-detail">{s.detail}</span> : null}
            </span>
            <span className="state">{s.on ? "On" : "Off"}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
