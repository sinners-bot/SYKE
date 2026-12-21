import { Link, useSearchParams } from "react-router-dom";
import { api, type Me } from "../api";

const LOGIN_PROBLEMS: Record<string, string> = {
  expired: "That login took too long, so it expired. Log in again.",
  failed: "Discord didn't let the login through. Log in again.",
  cancelled: "You cancelled the login. Nothing was shared.",
};

export default function Home({ me }: { me: Me | null }) {
  const [params] = useSearchParams();
  const problem = LOGIN_PROBLEMS[params.get("login") || ""];

  return (
    <section className="page home">
      {problem && (
        <p className="banner" role="alert">
          {problem}
        </p>
      )}
      <h1 className="hero">
        I run the server.
        <br />
        You press the buttons.
      </h1>
      <p className="lede">
        This is SYKE's dashboard. Log in with Discord to see the servers you share with SYKE, check what's switched on,
        and change its settings where you're an admin.
      </p>
      <div className="actions">
        {me?.user ? (
          <Link className="btn" to="/servers">
            Open your servers
          </Link>
        ) : (
          <a className="btn" href={api.loginUrl}>
            Log in with Discord
          </a>
        )}
        {me?.invite && (
          <a className="btn ghost" href={me.invite} target="_blank" rel="noreferrer">
            Add SYKE to a server
          </a>
        )}
      </div>

      <dl className="offers">
        <div>
          <dt>
            <span className="lamp on" aria-hidden="true" /> Your servers
          </dt>
          <dd>Every server you share with SYKE, and the ones you run that it hasn't joined yet.</dd>
        </div>
        <div>
          <dt>
            <span className="lamp on" aria-hidden="true" /> What's switched on
          </dt>
          <dd>Tickets, colours, confessions, counting, protection: see each server's setup at a glance.</dd>
        </div>
        <div>
          <dt>
            <span className="lamp" aria-hidden="true" /> Settings and leaderboards
          </dt>
          <dd>Changing settings here and public leaderboards come next. Until then, use !setupwizard in Discord.</dd>
        </div>
      </dl>
      <p className="fine">
        Logging in shares your Discord name, picture and server list with SYKE. It never sees your messages or DMs here.
      </p>
    </section>
  );
}
