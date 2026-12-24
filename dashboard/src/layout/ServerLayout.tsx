import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { ChevronDown, Ellipsis, X } from "lucide-react";
import { api, ApiError, type Me, type ServerCard, type ServerDetail } from "../api";
import { Glyph } from "../ui/icons";
import { Failed, Skeleton } from "../ui/kit";
import { Icon } from "../pages/Servers";

export type ServerContext = { me: Me; detail: ServerDetail; refresh: () => void };

export function useServer() {
  return useOutletContext<ServerContext>();
}

type Item = { to: string; label: string; icon: string; end?: boolean };
type Group = { title: string | null; items: Item[] };

const ADMIN_NAV: Group[] = [
  { title: null, items: [
    { to: "", label: "Overview", icon: "overview", end: true },
    { to: "features", label: "Features", icon: "features" },
  ] },
  { title: "SYKE", items: [
    { to: "yap", label: "Yap and personality", icon: "message-circle" },
    { to: "company", label: "SYKE Inc.", icon: "company" },
  ] },
  { title: "Community", items: [
    { to: "tickets", label: "Tickets", icon: "tickets" },
    { to: "levels", label: "Chat levels", icon: "trending-up" },
    { to: "giveaways", label: "Giveaways", icon: "gift" },
    { to: "autoreplies", label: "Auto-replies", icon: "autoreplies" },
    { to: "rolemenus", label: "Role menus", icon: "rolemenus" },
    { to: "colours", label: "Colours", icon: "colours" },
    { to: "studio", label: "Embed studio", icon: "embeds" },
  ] },
  { title: "Members", items: [
    { to: "settings/welcome", label: "Welcome cards", icon: "welcome" },
    { to: "settings/verify", label: "Verification", icon: "verify" },
    { to: "settings/autorole", label: "Auto-role", icon: "autorole" },
    { to: "settings/joinleave", label: "Joins and leaves", icon: "joinleave" },
    { to: "settings/birthdays", label: "Birthdays", icon: "birthdays" },
    { to: "settings/boosts", label: "Boosts", icon: "boosts" },
  ] },
  { title: "Channels", items: [
    { to: "settings/starboard", label: "Starboard", icon: "starboard" },
    { to: "settings/channels", label: "Media and threads", icon: "channels" },
    { to: "settings/voicemaster", label: "VoiceMaster", icon: "voicemaster" },
    { to: "settings/confessions", label: "Confessions", icon: "confessions" },
    { to: "settings/games", label: "Counting and word chain", icon: "games" },
    { to: "settings/bump", label: "Bump reminder", icon: "bump" },
  ] },
  { title: "Safety", items: [
    { to: "settings/automod", label: "Automod", icon: "automod" },
    { to: "settings/protection", label: "Protection", icon: "protection" },
    { to: "settings/logs", label: "Logs", icon: "logs" },
  ] },
  { title: "Server", items: [
    { to: "settings/general", label: "General settings", icon: "general" },
    { to: "me", label: "Your page", icon: "users" },
  ] },
];

const MEMBER_NAV: Group[] = [
  { title: null, items: [
    { to: "", label: "Overview", icon: "overview", end: true },
    { to: "me", label: "Your page", icon: "users" },
  ] },
];

const TABS: Item[] = [
  { to: "", label: "Overview", icon: "overview", end: true },
  { to: "features", label: "Features", icon: "features" },
  { to: "yap", label: "Yap", icon: "message-circle" },
  { to: "tickets", label: "Tickets", icon: "tickets" },
];

let serverList: ServerCard[] | null = null;

export default function ServerLayout({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const [detail, setDetail] = useState<ServerDetail | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [menu, setMenu] = useState(false);
  const [tick, setTick] = useState(0);
  const location = useLocation();

  useEffect(() => {
    if (!me?.user) return;
    setError(null);
    api.server(id).then(setDetail).catch(setError);
  }, [id, me, tick]);

  useEffect(() => setMenu(false), [location.pathname]);
  useEffect(() => {
    document.body.classList.toggle("menu-open", menu);
    return () => document.body.classList.remove("menu-open");
  }, [menu]);

  if (me && !me.user) {
    return (
      <section className="page narrow">
        <h1 className="page-title">Log in first</h1>
        <p className="page-lede">This server's dashboard is for its members. Log in with Discord to open it.</p>
        <a className="btn" href={`${api.loginUrl}?next=${encodeURIComponent(location.pathname)}`}>
          Log in with Discord
        </a>
      </section>
    );
  }
  if (error) {
    return (
      <section className="page narrow">
        <Link className="back" to="/servers">
          Your servers
        </Link>
        <h1 className="page-title">Can't open this server</h1>
        <Failed text={error.message} retry={() => setTick((t) => t + 1)} />
      </section>
    );
  }
  if (!me || !detail || detail.server.id !== id) {
    return (
      <div className="app">
        <aside className="side">
          <Skeleton rows={8} />
        </aside>
        <main className="main">
          <Skeleton rows={4} />
        </main>
      </div>
    );
  }

  const groups = detail.admin ? ADMIN_NAV : MEMBER_NAV;
  const base = `/servers/${id}`;
  const context: ServerContext = { me, detail, refresh: () => setTick((t) => t + 1) };

  return (
    <div className="app">
      <aside className={`side${menu ? " open" : ""}`} aria-label="Server menu">
        <div className="side-top">
          <Switcher current={detail} />
          <button className="icon-btn side-close" type="button" onClick={() => setMenu(false)} aria-label="Close menu">
            <X size={20} aria-hidden="true" />
          </button>
        </div>
        <nav className="side-nav">
          {groups.map((g) => (
            <div key={g.title ?? "top"} className="nav-group">
              {g.title && <p className="nav-title">{g.title}</p>}
              {g.items.map((item) => (
                <NavLink key={item.to} to={item.to ? `${base}/${item.to}` : base} end={item.end}
                  className={({ isActive }) => `nav-item${isActive ? " on" : ""}`}>
                  <Glyph name={item.icon} />
                  <span>{item.label}</span>
                </NavLink>
              ))}
            </div>
          ))}
          <div className="nav-group">
            <NavLink to="/install" className="nav-item">
              <Glyph name="install" />
              <span>Get the app</span>
            </NavLink>
          </div>
        </nav>
      </aside>
      {menu && <button className="scrim" type="button" aria-label="Close menu" onClick={() => setMenu(false)} />}
      <main className="main" id="main">
        <Outlet context={context} />
      </main>
      {detail.admin && (
        <nav className="tabs-bottom" aria-label="Quick menu">
          {TABS.map((t) => (
            <NavLink key={t.to} to={t.to ? `${base}/${t.to}` : base} end={t.end}
              className={({ isActive }) => (isActive ? "on" : undefined)}>
              <Glyph name={t.icon} size={20} />
              <span>{t.label}</span>
            </NavLink>
          ))}
          <button type="button" onClick={() => setMenu(true)} aria-expanded={menu}>
            <Ellipsis size={20} aria-hidden="true" />
            <span>More</span>
          </button>
        </nav>
      )}
      {!detail.admin && (
        <button className="menu-fab" type="button" onClick={() => setMenu(true)} aria-label="Open menu">
          <Ellipsis size={20} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

function Switcher({ current }: { current: ServerDetail }) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState<ServerCard[] | null>(serverList);
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    if (!open || list) return;
    api.servers().then((l) => {
      serverList = l.servers;
      setList(l.servers);
    }).catch(() => setList([]));
  }, [open, list]);

  const rest = useMemo(() => (list ?? []).filter((s) => s.id !== current.server.id), [list, current]);
  const page = location.pathname.split("/").slice(3).join("/");

  return (
    <div className="switcher">
      <button type="button" className="switcher-btn" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        aria-haspopup="menu">
        <Icon server={current.server} size={36} />
        <span className="switcher-text">
          <span className="switcher-name">{current.server.name}</span>
          <span className="switcher-sub">
            {current.server.members.toLocaleString()} members · {current.admin ? "admin" : "member"}
          </span>
        </span>
        <ChevronDown size={18} aria-hidden="true" />
      </button>
      {open && (
        <div className="switcher-menu" role="menu">
          {list === null && <p className="muted small pad">Loading your servers…</p>}
          {rest.map((s) => (
            <button key={s.id} role="menuitem" type="button" onClick={() => {
              setOpen(false);
              navigate(`/servers/${s.id}${s.admin && page ? `/${page}` : ""}`);
            }}>
              <Icon server={s} size={26} />
              <span>{s.name}</span>
            </button>
          ))}
          <Link role="menuitem" to="/servers" onClick={() => setOpen(false)} className="switcher-all">
            All your servers
          </Link>
        </div>
      )}
    </div>
  );
}
