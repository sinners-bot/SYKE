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
export type System = {
  key: string;
  icon: string;
  name: string;
  on: boolean;
  detail?: string;
  group: string;
  section?: string;
};
export type FieldValue = string | number | boolean | string[] | null;
export type Field = {
  key: string;
  anyRole?: boolean;
  type:
    | "channel" | "channels" | "voice" | "category" | "role" | "roles" | "bool" | "text" | "longtext" | "number"
    | "words" | "timezone" | "colour" | "select" | "url" | "emoji";
  label: string;
  help: string;
  value: FieldValue;
  max: number | null;
  min: number;
  placeholder: string;
  options: { value: string; label: string }[] | null;
};
export type Section = { key: string; icon: string; name: string; blurb: string; fields: Field[]; action: string | null };
export type ChannelChoice = { id: string; name: string; category: string | null; postable: boolean };
export type RoleChoice = { id: string; name: string; colour: string | null; assignable: boolean };
export type Colour = { id: string; name: string; colours: string[]; gradient: boolean; label: string };
export type MyPage = {
  colour: { current: Colour | null; palette: Colour[]; gradients: boolean };
  wallet: { cash: number; bank: number; chips: number; rank: number | null };
  badges: { unlocked: { key: string; emoji: string; name: string; how: string; at: number }[]; total: number };
  birthday: { month: number; day: number } | null;
  voicemail: { name: string; text: string; at: number; heard: boolean }[];
  games: { counting: number; wordchain: number };
  said?: string;
};
export type Board = { title: string; unit: string; rows: { rank: number; name: string; avatar: string; value: number }[] };
export type Boards = { server: { id: string; name: string; members: number; icon: string | null }; boards: Board[] };
export type PlaceChoice = { id: string; name: string; category?: string | null };
export type Settings = {
  sections: Section[];
  channels: ChannelChoice[];
  roles: RoleChoice[];
  voices: PlaceChoice[];
  categories: PlaceChoice[];
};
export type Palette = { palette: Colour[]; channel: string | null; gradients: boolean; max: number };
export type MenuItem = { role: string; emoji: string; label: string };
export type RoleMenu = {
  number: number;
  channel: string;
  title: string;
  text: string;
  style: "buttons" | "dropdown" | "reactions";
  exclusive: boolean;
  items: MenuItem[];
  posted: boolean;
};
export type Menus = { menus: RoleMenu[]; maxMenus: number; maxItems: number; warning?: string };
export type EmbedField = { name: string; value: string; inline: boolean };
export type EmbedSpec = {
  title?: string; description?: string; colour?: string; url?: string; author?: string; footer?: string;
  image?: string; thumbnail?: string; fields?: EmbedField[]; timestamp?: boolean;
};
export type EmbedDraft = { content?: string; embed: EmbedSpec; buttons: { label: string; url: string }[] };
export type Ticket = {
  thread: string; number: number; kind: string; topic: string; at: number; member: string; claimed: string | null;
  url: string; closed_at?: number | null; closed_by?: string | null; reason?: string | null;
};
export type TranscriptRow = { id: string; number: number; name: string; member: string; messages: number; at: number;
  url: string };
export type Tickets = {
  open: Ticket[]; closed: Ticket[]; transcripts: TranscriptRow[]; channel: string | null;
  mode: "channels" | "threads"; counter: number; said?: string;
};
export type ServerDetail = {
  server: { id: string; name: string; members: number; icon: string | null; prefix: string; public: boolean };
  admin: boolean;
  systems: System[];
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public field?: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    credentials: "same-origin",
    ...init,
    headers: { Accept: "application/json", ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.method && init.method !== "GET" ? { "X-Syke-Request": "1" } : {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data.error || "SYKE didn't answer. Try again in a moment.", data.field);
  return data as T;
}

const get = <T,>(path: string) => call<T>(path);

export const api = {
  me: () => get<Me>("/me"),
  servers: () => get<ServerList>("/servers"),
  server: (id: string) => get<ServerDetail>(`/servers/${encodeURIComponent(id)}`),
  settings: (id: string) => get<Settings>(`/servers/${encodeURIComponent(id)}/settings`),
  save: (id: string, section: string, changes: Record<string, FieldValue>) =>
    call<{ section: Section; changed: number }>(`/servers/${encodeURIComponent(id)}/settings/${section}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    }),
  boards: (id: string) => get<Boards>(`/public/${encodeURIComponent(id)}`),
  myPage: (id: string) => get<MyPage>(`/servers/${encodeURIComponent(id)}/me`),
  myColour: (id: string, choice: { role?: string | null; random?: boolean }) =>
    call<MyPage>(`/servers/${encodeURIComponent(id)}/me/colour`, { method: "POST", body: JSON.stringify(choice) }),
  myBirthday: (id: string, value: { month: number; day: number } | { clear: true }) =>
    call<MyPage>(`/servers/${encodeURIComponent(id)}/me/birthday`, { method: "PUT", body: JSON.stringify(value) }),
  palette: (id: string) => get<Palette>(`/servers/${id}/colours`),
  addColour: (id: string, body: { colour?: string; colour2?: string; holographic?: boolean; name: string }) =>
    call<Palette>(`/servers/${id}/colours`, { method: "POST", body: JSON.stringify(body) }),
  deleteColour: (id: string, role: string) => call<Palette>(`/servers/${id}/colours/${role}`, { method: "DELETE" }),
  defaultColours: (id: string) => call<Palette>(`/servers/${id}/colours/defaults`, { method: "POST" }),
  postColours: (id: string, channel: string) =>
    call<Palette>(`/servers/${id}/colours/panel`, { method: "POST", body: JSON.stringify({ channel }) }),
  menus: (id: string) => get<Menus>(`/servers/${id}/rolemenus`),
  createMenu: (id: string, body: Partial<RoleMenu> & { channel: string }) =>
    call<Menus>(`/servers/${id}/rolemenus`, { method: "POST", body: JSON.stringify(body) }),
  saveMenu: (id: string, n: number, body: Partial<RoleMenu>) =>
    call<Menus>(`/servers/${id}/rolemenus/${n}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteMenu: (id: string, n: number) => call<Menus>(`/servers/${id}/rolemenus/${n}`, { method: "DELETE" }),
  sendEmbed: (id: string, body: EmbedDraft & { channel?: string; link?: string }) =>
    call<{ ok: boolean; url: string; edited: boolean }>(`/servers/${id}/embeds/send`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  loadEmbed: (id: string, link: string) =>
    get<EmbedDraft>(`/servers/${id}/embeds/message?link=${encodeURIComponent(link)}`),
  savedEmbeds: (id: string) => get<{ saved: { name: string; data: EmbedDraft }[] }>(`/servers/${id}/embeds/saved`),
  saveEmbeds: (id: string, saved: { name: string; data: EmbedDraft }[]) =>
    call<{ saved: { name: string; data: EmbedDraft }[] }>(`/servers/${id}/embeds/saved`, {
      method: "PUT",
      body: JSON.stringify({ saved }),
    }),
  tickets: (id: string) => get<Tickets>(`/servers/${id}/tickets`),
  closeTicket: (id: string, thread: string, reason: string) =>
    call<Tickets>(`/servers/${id}/tickets/${thread}/close`, { method: "POST", body: JSON.stringify({ reason }) }),
  reopenTicket: (id: string, thread: string) =>
    call<Tickets>(`/servers/${id}/tickets/${thread}/reopen`, { method: "POST", body: "{}" }),
  deleteTicket: (id: string, thread: string) =>
    call<Tickets>(`/servers/${id}/tickets/${thread}/delete`, { method: "POST", body: "{}" }),
  action: (id: string, name: string) =>
    call<{ ok: boolean }>(`/servers/${encodeURIComponent(id)}/actions/${name}`, { method: "POST" }),
  logout: () =>
    fetch("/api/auth/logout", { method: "POST", credentials: "same-origin", headers: { "X-Syke-Request": "1" } }),
  loginUrl: "/api/auth/login",
};
