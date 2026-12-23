import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { api, ApiError, type Me, type ServerCard, type ServerList } from "../api";

export function Icon({ server, size = 44 }: { server: Pick<ServerCard, "name" | "icon">; size?: number }) {
  if (server.icon) return <img className="gicon" src={server.icon} alt="" width={size} height={size} />;
  const initials = server.name
    .split(/\s+/)
    .map((w) => w[0])
    .join("")
    .slice(0, 3);
  return (
    <span className="gicon blank" style={{ width: size, height: size }} aria-hidden="true">
      {initials}
    </span>
  );
}

export default function Servers({ me }: { me: Me | null }) {
  const [list, setList] = useState<ServerList | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    if (me && !me.user) return;
    if (!me) return;
    api.servers().then(setList).catch(setError);
  }, [me]);

  if (me && !me.user) {
    return (
      <section className="page">
        <h1 className="title">Your servers</h1>
        <p className="lede">Log in with Discord to see the servers you share with SYKE.</p>
        <a className="btn" href={api.loginUrl}>
          Log in with Discord
        </a>
      </section>
    );
  }
  if (error) {
    return (
      <section className="page">
        <h1 className="title">Your servers</h1>
        <p className="banner" role="alert">
          {error.message}
        </p>
      </section>
    );
  }
  if (!list) return <Loading />;

  return (
    <section className="page">
      <h1 className="title">Your servers</h1>
      {list.servers.length > 0 && (
        <p className="lede">Servers you run open the control panel. Anywhere else, you see your own page.</p>
      )}
      {list.servers.length === 0 ? (
        <p className="lede">SYKE isn't in any of your servers yet. Add it to one you run and it shows up here.</p>
      ) : (
        <ul className="rows">
          {list.servers.map((s) => (
            <li key={s.id}>
              <Link className="row" to={`/servers/${s.id}`}>
                <Icon server={s} />
                <span className="row-main">
                  <span className="row-name">{s.name}</span>
                  <span className="row-sub">{s.members?.toLocaleString()} members</span>
                </span>
                <span className={s.admin ? "tag admin" : "tag"}>{s.admin ? "Admin" : "Member"}</span>
                <ChevronRight className="row-go" size={18} aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      )}

      {list.addable.length > 0 && (
        <>
          <h2 className="sub">Servers you run without SYKE</h2>
          <ul className="rows">
            {list.addable.map((s) => (
              <li key={s.id} className="row still">
                <Icon server={s} />
                <span className="row-main">
                  <span className="row-name">{s.name}</span>
                </span>
                <a className="btn small ghost" href={s.invite} target="_blank" rel="noreferrer">
                  Add SYKE
                </a>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="fine">
        Missing a server? The list is from when you logged in. <a href={api.loginUrl}>Log in again</a> to refresh it.
      </p>
    </section>
  );
}

export function Loading() {
  return (
    <section className="page" aria-busy="true">
      <p className="loading">Asking SYKE…</p>
    </section>
  );
}
