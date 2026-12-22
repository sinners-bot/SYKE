import { Link } from "react-router-dom";

const PAGES = [
  ["settings", "⚙️ Settings", "settings/general"],
  ["colours", "🎨 Colours", "colours"],
  ["rolemenus", "🏷️ Role menus", "rolemenus"],
  ["embeds", "🧩 Embeds", "embeds"],
  ["tickets", "🎫 Tickets", "tickets"],
] as const;

/** The admin pages of one server, as a row of tabs. */
export function AdminNav({ id, current }: { id: string; current: string }) {
  return (
    <nav className="adminnav" aria-label="Manage this server">
      {PAGES.map(([key, label, path]) => (
        <Link key={key} to={`/servers/${id}/${path}`} aria-current={key === current ? "page" : undefined}>
          {label}
        </Link>
      ))}
    </nav>
  );
}

export function LoginFirst() {
  return (
    <section className="page">
      <h1 className="title">Log in first</h1>
      <a className="btn" href="/api/auth/login">
        Log in with Discord
      </a>
    </section>
  );
}
