// Talks to SYKE through this site's own /api (vercel.json forwards it to the bot), so the login cookie stays ours.

export type User = { id: string; name: string; avatar: string };
export type Me = { user: User | null; invite: string };
export type ServerCard = {
  id: string;
  name: string;
  icon: string | null;
  admin: boolean;
  members?: number;
  invite?: string;
};
export type ServerList = { servers: ServerCard[]; addable: ServerCard[] };
export type System = { key: string; icon: string; name: string; on: boolean; detail?: string; group: string };
export type ServerDetail = {
  server: { id: string; name: string; members: number; icon: string | null; prefix: string };
  admin: boolean;
  systems: System[];
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`/api${path}`, { credentials: "same-origin", headers: { Accept: "application/json" } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data.error || "SYKE didn't answer. Try again in a moment.");
  return data as T;
}

export const api = {
  me: () => get<Me>("/me"),
  servers: () => get<ServerList>("/servers"),
  server: (id: string) => get<ServerDetail>(`/servers/${encodeURIComponent(id)}`),
  logout: () =>
    fetch("/api/auth/logout", { method: "POST", credentials: "same-origin", headers: { "X-Syke-Request": "1" } }),
  loginUrl: "/api/auth/login",
};
