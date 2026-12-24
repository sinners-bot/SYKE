import { useEffect, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { LogOut } from "lucide-react";
import { api, type Me } from "./api";
import Home from "./pages/Home";
import Servers from "./pages/Servers";
import SettingsPage from "./pages/SettingsPage";
import MyPage from "./pages/MyPage";
import Leaderboards from "./pages/Leaderboards";
import ColoursPage from "./pages/ColoursPage";
import RoleMenusPage from "./pages/RoleMenusPage";
import EmbedsPage from "./pages/EmbedsPage";
import StudioPage from "./pages/StudioPage";
import TicketsPage from "./pages/TicketsPage";
import ServerLayout from "./layout/ServerLayout";
import Overview from "./pages/Overview";
import FeaturesPage from "./pages/FeaturesPage";
import YapPage from "./pages/YapPage";
import LevelsPage from "./pages/LevelsPage";
import GiveawaysPage from "./pages/GiveawaysPage";
import AutoRepliesPage from "./pages/AutoRepliesPage";
import InstallPage, { InstallBanner } from "./pages/InstallPage";

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const inServer = /^\/servers\/\d+/.test(location.pathname);

  useEffect(() => {
    api.me().then(setMe).catch(() => setFailed(true));
  }, []);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [location.pathname]);

  async function logout() {
    await api.logout();
    setMe((m) => (m ? { ...m, user: null } : m));
    navigate("/");
  }

  return (
    <div className={inServer ? "frame wide" : "frame"}>
      <a className="skip" href="#main">Skip to content</a>
      <header className="top">
        <Link to={me?.user ? "/servers" : "/"} className="mark" aria-label="SYKE home">
          <img src="/favicon.svg" alt="" width={28} height={28} />
          <span>SYKE</span>
        </Link>
        <nav className="top-nav" aria-label="Account">
          {me?.user ? (
            <>
              <NavLink to="/servers" end className="top-link">Servers</NavLink>
              <span className="who">
                <img src={me.user.avatar} alt="" width={28} height={28} />
                <span className="who-name">{me.user.name}</span>
              </span>
              <button className="icon-btn" type="button" onClick={logout} aria-label="Log out" title="Log out">
                <LogOut size={18} aria-hidden="true" />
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
      {me?.user && !inServer && location.pathname !== "/install" && <InstallBanner />}
      <Routes>
        <Route path="/" element={<main id="main" className="shell"><Home me={me} /></main>} />
        <Route path="/servers" element={<main id="main" className="shell"><Servers me={me} /></main>} />
        <Route path="/install" element={<main id="main" className="shell"><InstallPage /></main>} />
        <Route path="/leaderboards/:id" element={<main id="main" className="shell"><Leaderboards /></main>} />
        <Route path="/servers/:id" element={<ServerLayout me={me} />}>
          <Route index element={<Overview />} />
          <Route path="features" element={<FeaturesPage />} />
          <Route path="yap" element={<YapPage />} />
          <Route path="levels" element={<LevelsPage />} />
          <Route path="giveaways" element={<GiveawaysPage />} />
          <Route path="autoreplies" element={<AutoRepliesPage />} />
          <Route path="tickets" element={<TicketsPage />} />
          <Route path="settings/:section" element={<SettingsPage me={me} />} />
          <Route path="me" element={<MyPage me={me} />} />
          <Route path="colours" element={<ColoursPage me={me} />} />
          <Route path="rolemenus" element={<RoleMenusPage me={me} />} />
          <Route path="embeds" element={<EmbedsPage me={me} />} />
          <Route path="studio" element={<StudioPage me={me} />} />
        </Route>
        <Route path="*" element={<main id="main" className="shell"><NotFound /></main>} />
      </Routes>
      {!inServer && (
        <footer className="foot">
          <span>SYKE is a Discord bot. This site never shows your chats or DMs.</span>
          <Link to="/install">Get the app</Link>
        </footer>
      )}
    </div>
  );
}

function NotFound() {
  return (
    <section className="page narrow">
      <h1 className="page-title">Nothing here</h1>
      <p className="page-lede">That page doesn't exist.</p>
      <Link className="btn" to="/">
        Go home
      </Link>
    </section>
  );
}
