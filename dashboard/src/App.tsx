import { lazy, useEffect, useState } from "react";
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
import CompanyPage from "./pages/CompanyPage";
import OwnerLayout from "./owner/OwnerLayout";

// The owner panel is only for SYKE's owners: it loads on its own, so everyone else never downloads it.
const OwnerChannel = lazy(() => import("./owner/OwnerChannel"));
const OwnerLive = lazy(() => import("./owner/OwnerLive"));
const page = (name: keyof typeof import("./owner/OwnerPages")) =>
  lazy(() => import("./owner/OwnerPages").then((m) => ({ default: m[name] })));
const OwnerHome = page("OwnerHome");
const OwnerServer = page("OwnerServer");
const OwnerMember = page("OwnerMember");
const OwnerAlts = page("OwnerAlts");
const OwnerMemory = page("OwnerMemory");
const OwnerEconomy = page("OwnerEconomy");
const OwnerAnnounce = page("OwnerAnnounce");
const OwnerEmojis = page("OwnerEmojis");
const OwnerDMs = page("OwnerDMs");
const OwnerDM = page("OwnerDM");

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const inServer = /^\/servers\/\d+/.test(location.pathname);
  const inOwner = location.pathname.startsWith("/owner");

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
    <div className={inServer || inOwner ? "frame wide" : "frame"}>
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
              {me.user.owner && <NavLink to="/owner" className="top-link">Owner</NavLink>}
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
      {me?.user && !inServer && !inOwner && location.pathname !== "/install" && <InstallBanner />}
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
          <Route path="company" element={<CompanyPage />} />
        </Route>
        <Route path="/owner" element={<OwnerLayout me={me} />}>
          <Route index element={<OwnerHome />} />
          <Route path="live" element={<OwnerLive />} />
          <Route path="dms" element={<OwnerDMs />} />
          <Route path="dms/:uid" element={<OwnerDM />} />
          <Route path="servers/:gid" element={<OwnerServer />} />
          <Route path="servers/:gid/live" element={<OwnerLive />} />
          <Route path="servers/:gid/channels/:cid" element={<OwnerChannel />} />
          <Route path="servers/:gid/members/:uid" element={<OwnerMember />} />
          <Route path="servers/:gid/alts" element={<OwnerAlts />} />
          <Route path="servers/:gid/memory" element={<OwnerMemory />} />
          <Route path="servers/:gid/economy" element={<OwnerEconomy />} />
          <Route path="servers/:gid/announce" element={<OwnerAnnounce />} />
          <Route path="servers/:gid/emojis" element={<OwnerEmojis />} />
        </Route>
        <Route path="*" element={<main id="main" className="shell"><NotFound /></main>} />
      </Routes>
      {!inServer && !inOwner && (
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
