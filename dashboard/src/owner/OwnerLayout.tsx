import { Suspense } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { Crown } from "lucide-react";
import { api, type Me } from "../api";
import { Skeleton } from "../ui/kit";

/** The owner panel's frame: SYKE's owners only (the bot checks too, on every request). */
export default function OwnerLayout({ me }: { me: Me | null }) {
  const location = useLocation();
  const chat = /^\/owner\/servers\/\d+\/channels\//.test(location.pathname);
  if (!me) return <main id="main" className="shell"><p className="muted">Loading…</p></main>;
  if (!me.user) {
    return (
      <main id="main" className="shell">
        <section className="page narrow">
          <h1 className="page-title">Log in first</h1>
          <a className="btn" href={`${api.loginUrl}?next=${encodeURIComponent(location.pathname)}`}>Log in with Discord</a>
        </section>
      </main>
    );
  }
  if (!me.user.owner) {
    return (
      <main id="main" className="shell">
        <section className="page narrow">
          <h1 className="page-title">Owners only</h1>
          <p className="page-lede">This is SYKE's owner panel. Only SYKE's owners can open it.</p>
        </section>
      </main>
    );
  }
  return (
    <main id="main" className={chat ? "main o-chat-shell" : "main o-shell"}>
      {!chat && (
        <nav className="o-nav" aria-label="Owner panel">
          <span className="o-nav-mark"><Crown size={16} aria-hidden="true" /> Owner panel</span>
          <NavLink to="/owner" end>Servers</NavLink>
          <NavLink to="/owner/live">Live feed</NavLink>
          <NavLink to="/owner/dms">DMs</NavLink>
        </nav>
      )}
      <Suspense fallback={<Skeleton rows={8} />}><Outlet /></Suspense>
    </main>
  );
}
