import { useEffect, useState } from "react";
import { Link, Route, Routes, useNavigate } from "react-router-dom";
import { api, type Me } from "./api";
import Home from "./pages/Home";
import Servers from "./pages/Servers";
import Server from "./pages/Server";
import SettingsPage from "./pages/SettingsPage";
import MyPage from "./pages/MyPage";
import Leaderboards from "./pages/Leaderboards";
import ColoursPage from "./pages/ColoursPage";
import RoleMenusPage from "./pages/RoleMenusPage";
import EmbedsPage from "./pages/EmbedsPage";
import TicketsPage from "./pages/TicketsPage";

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    api.me().then(setMe).catch(() => setFailed(true));
  }, []);

  async function logout() {
    await api.logout();
    setMe((m) => (m ? { ...m, user: null } : m));
    navigate("/");
  }

  return (
    <div className="shell">
      <header className="top">
        <Link to="/" className="mark" aria-label="SYKE home">
          SYKE<span className="eye" aria-hidden="true" />
        </Link>
        <nav className="top-nav">
          {me?.user ? (
            <>
              <Link to="/servers">Servers</Link>
              <span className="who">
                <img src={me.user.avatar} alt="" width={28} height={28} />
                <span>{me.user.name}</span>
              </span>
              <button className="link" onClick={logout}>
                Log out
              </button>
            </>
          ) : (
            me && (
              <a className="btn small" href={api.loginUrl}>
                Log in with Discord
              </a>
            )
          )}
        </nav>
      </header>
      {failed && (
        <p className="banner" role="alert">
          SYKE isn't answering right now, so this page can't load your servers. Try again in a minute.
        </p>
      )}
      <main>
        <Routes>
          <Route path="/" element={<Home me={me} />} />
          <Route path="/servers" element={<Servers me={me} />} />
          <Route path="/servers/:id" element={<Server me={me} />} />
          <Route path="/servers/:id/settings/:section" element={<SettingsPage me={me} />} />
          <Route path="/servers/:id/me" element={<MyPage me={me} />} />
          <Route path="/leaderboards/:id" element={<Leaderboards />} />
          <Route path="/servers/:id/colours" element={<ColoursPage me={me} />} />
          <Route path="/servers/:id/rolemenus" element={<RoleMenusPage me={me} />} />
          <Route path="/servers/:id/embeds" element={<EmbedsPage me={me} />} />
          <Route path="/servers/:id/tickets" element={<TicketsPage me={me} />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <footer className="foot">
        <span>SYKE is a Discord bot. This site never shows your chats or DMs.</span>
      </footer>
    </div>
  );
}

function NotFound() {
  return (
    <section className="page">
      <h1 className="title">Nothing here</h1>
      <p className="lede">That page doesn't exist.</p>
      <Link className="btn" to="/">
        Go home
      </Link>
    </section>
  );
}
