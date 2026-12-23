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
        This is SYKE's dashboard. Log in with Discord to see how your server is doing, switch SYKE's features on and
        off, and set up tickets, levels, giveaways and the rest where you're an admin.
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
            <span className="lamp on" aria-hidden="true" /> See how the server's doing
          </dt>
          <dd>Messages, busiest hours, joins and leaves, moderation and tickets, over the last week, month or quarter.</dd>
        </div>
        <div>
          <dt>
            <span className="lamp on" aria-hidden="true" /> Decide what SYKE does
          </dt>
          <dd>Switch whole features on or off, pick where it yaps and how wild it gets, and remove anything it learned.</dd>
        </div>
        <div>
          <dt>
            <span className="lamp on" aria-hidden="true" /> Run the server from your phone
          </dt>
          <dd>Tickets, levels, giveaways, auto-replies, welcome cards and role menus. Add it to your Home Screen like an app.</dd>
        </div>
        <div>
          <dt>
            <span className="lamp on" aria-hidden="true" /> Your page and leaderboards
          </dt>
          <dd>Pick your name colour, save your birthday, hear your voicemail, and see who's on top.</dd>
        </div>
      </dl>
      <p className="fine">
        Logging in shares your Discord name, picture and server list with SYKE. It never sees your messages or DMs here.
      </p>
    </section>
  );
}
