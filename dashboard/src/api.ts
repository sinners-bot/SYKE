// Talks to SYKE through this site's own /api (vercel.json forwards it to the bot), so the login cookie stays ours.

export type User = { id: string; name: string; avatar: string; owner?: boolean };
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
  studio?: boolean;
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
export type Section = { key: string; icon: string; name: string; blurb: string; fields: Field[]; action: string | null;
  studio?: string | null };
export type ChannelChoice = { id: string; name: string; category: string | null; postable: boolean };
export type RoleChoice = { id: string; name: string; colour: string | null; assignable: boolean };
export type Colour = { id: string; name: string; colours: string[]; gradient: boolean; label: string };
export type MyPage = {
  colour: { current: Colour | null; palette: Colour[]; gradients: boolean };
  badges: { unlocked: { key: string; emoji: string; name: string; how: string; at: number }[]; total: number };
  birthday: { month: number; day: number } | null;
  voicemail: { name: string; text: string; at: number; heard: boolean }[];
  games: { counting: number; wordchain: number };
  wallet: { balance: number; season: number; earned: number; singular: string; plural: string; shop: string;
    rank: number | null; of: number } | null;
  said?: string;
};
export type Board = { title: string; unit: string; rows: { rank: number; name: string; avatar: string; value: number }[] };
export type Boards = { server: { id: string; name: string; members: number; icon: string | null }; boards: Board[] };
export type PlaceChoice = { id: string; name: string; category?: string | null };
/** One of the server's own emojis: `tag` is what gets stored and sent, like <:blob:123>. */
export type ServerEmoji = { id: string; name: string; tag: string; url: string; animated: boolean };

export type Settings = {
  sections: Section[];
  channels: ChannelChoice[];
  roles: RoleChoice[];
  voices: PlaceChoice[];
  categories: PlaceChoice[];
  emojis: ServerEmoji[];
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
  look: Look;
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
export type Look = {
  title: string; text: string; colour: string | null; image: string; thumbnail: string; footer: string;
  nofooter?: boolean;
};
export type Control = { type: "button" | "select" | "reaction"; label: string; emoji?: string; style?: string };
export type StudioPanel = {
  key: string; name: string; icon: string; about: string; kind: "embed" | "card"; look: Look;
  defaults: { title: string; text: string; footer: string; colour: string; thumbnail: string };
  controls: Control[]; fields: (keyof Look)[]; corners: string[]; limits: Record<string, number>; emoji: string;
  tokens: string[]; channel: { id: string; name: string } | null;
  embedFields?: { name: string; value: string }[];
  lines?: { id: string; emoji: string; role: string; colour: string | null; label: string }[];
  swatches?: string[];
};
export type Media = { id: string; url: string; kind: string; size: number; width: number; height: number;
  name: string; created: number };
/** SYKE's own animated banners for the usual self-role menus, served by the dashboard. */
export type Banner = { key: string; name: string; url: string };
export type Library = { media: Media[]; uploads: boolean; maxBytes: number; maxFiles: number; used: number;
  count: number; banners?: Banner[] };
export type Studio = Library & { panels: StudioPanel[] };

export type ServerDetail = {
  server: { id: string; name: string; members: number; icon: string | null; prefix: string; public: boolean };
  admin: boolean;
  systems: System[];
};

export type Feature = { key: string; name: string; icon: string; about: string; group: string; default: boolean;
  on: boolean };
export type Features = { groups: { key: string; title: string }[]; features: Feature[] };
export type Named = { name: string; count: number };
export type Insights = {
  days: string[]; since: string | null; timezone: string;
  activity: { messages: number[]; total: number; change: number | null; hours: number[]; channels: Named[];
    members: (Named & { id: string; avatar: string | null })[]; active_members: number };
  members: { count: number; joins: number[]; leaves: number[]; net: number; invites: Named[] };
  moderation: { cases: number[]; total: number; actions: Named[]; automod: Named[]; security: Named[] };
  syke: { yaps: number[]; yap_kinds: Named[]; commands: Named[]; command_total: number;
    tickets: { closed: number; per_day: number[]; first_response: number | null; rating: number | null;
      ratings: number } };
};
export type Level = { n: number; name: string; about: string };
export type YapChannel = { id: string; name: string; on: boolean; nsfw: boolean; category: string | null;
  can_talk: boolean; talk: number | null; freaky: number | null; edge: number | null };
export type Yap = {
  on: boolean; answers: boolean; talk: number; talk_levels: Level[]; freaky: number; freaky_levels: Level[];
  edge: number; edge_levels: Level[]; channels: YapChannel[];
  habits: { key: string; name: string; about: string; on: boolean }[];
  custom: { lines: string[]; gifs: string[] };
  gifs: { url: string; blocked: boolean; added: boolean }[]; blocked_gifs: string[];
  stickers: { id: string; name: string; url: string; blocked: boolean; added: boolean }[];
  corpus: { messages: number; members: number; tracked: number };
};
export type Line = { id: string; text: string; at: number | null; author: string };
export type Lines = { lines: Line[]; more: boolean; offset: number; q: string };
export type Person = { id: string; name: string; avatar: string | null };
export type Levels = {
  on: boolean; stack: boolean; ranked: number;
  rewards: { level: number; role: string; name: string; colour: string | null }[];
  board: (Person & { place: number; xp: number; level: number; messages: number; progress: number })[];
};
export type Giveaway = {
  id: number; prize: string; details: string; winners: number; state: "running" | "ended" | "cancelled";
  ends_at: number; created_at: number; channel: string; entries: number; required_role: string | null;
  host: string | null; winner_names: string[]; url: string | null;
};
export type Giveaways = { on: boolean; giveaways: Giveaway[] };
export type EcoPerk = { key: string; name: string; about: string; on: boolean; price: number; days: number;
  timed: boolean; available: boolean; why: string; usage: string };
export type EcoItemType = "role" | "channel" | "background" | "frame" | "title" | "other";
export type EcoItem = { id?: string; name: string; type: EcoItemType; price: number; about: string; category: string;
  role: string | null; channel: string | null; asset: number | null; title: string; thumb?: string | null;
  creator?: string | null;
  days: number; stock: number | null; once: boolean };
export type MyLook = { on: boolean; preview: string | null; shop?: string;
  owned: { item: string; kind: string; kindName: string; name: string; wearing: boolean }[] };
export type EcoBounty = { id: number; task: string; reward: number; kind: string; goal: number; paidBy: string;
  until: number; poster: Person };
export type EcoIdea = { singular: string; plural: string; icon: string; shop: string; style: string; styleName: string;
  why: string; preview: string };
export type Economy = {
  on: boolean;
  theme: { singular: string; plural: string; icon: string; shop: string; style: string; styleName: string;
    accent: string | null };
  preview: string;
  totals: { wallets: number; money: number; earned: number };
  top: (Person & { amount: number })[];
  season: { id: string; label: string; ends: number | null; length: string; reset: boolean };
  perks: EcoPerk[];
  items: EcoItem[];
  goal: { id: number; name: string; target: number; raised: number; givers: (Person & { amount: number })[] } | null;
  bounties: EcoBounty[];
  tagline: string;
  salaries: EcoSalary[];
};
export type EcoSalary = { role: string; amount: number; period: "daily" | "weekly" };
export type StaffRow = Person & { handled: number; claimed: number; closed: number; first_response: number | null;
  rating: number | null; ratings: number };
export type TicketStats = {
  closed: number; first_response: number | null; resolution: number | null; rating: number | null; ratings: number;
  staff: StaffRow[]; days: string[]; per_day: number[]; autoclose: number; ratings_on: boolean;
  feedback: { number: number; rating: number; comment: string; member: string; at: number }[];
};
export type Responder = { trigger: string; response: string; match: string; reply: boolean; delete: boolean;
  channels: string[] };
export type Trigger = { trigger: string; emojis: string[]; match: string; channels: string[] };
export type ReactRule = { emojis: string[]; channels: string[]; only: "all" | "media" };
export type AutoReplies = {
  responders: Responder[]; triggers: Trigger[]; rules: ReactRule[]; modes: string[]; emojis: ServerEmoji[];
};


// The owner panel
export type OPerson = { id: string; name: string; avatar: string | null; colour: string | null; bot: boolean };
export type OAttachment = { url: string; name: string; type: "image" | "video" | "audio" | "file"; size: number;
  width: number | null; height: number | null; spoiler: boolean };
export type OEmbed = {
  type: string; title: string | null; url: string | null; description: string | null; colour: string | null;
  author: { name: string; url: string | null; icon: string | null } | null;
  fields: { name: string; value: string; inline: boolean }[]; image: string | null; thumbnail: string | null;
  video: string | null; footer: { text: string; icon: string | null } | null; timestamp: number | null;
  provider: string | null;
};
export type OComponent = { kind: "button" | "select" | "text" | "image" | "separator"; label?: string; url?: string | null;
  style?: string; emoji?: string | null; text?: string; disabled?: boolean };
export type OReaction = { emoji: string; url: string | null; count: number; me: boolean };
export type OMessage = {
  id: string; channel: string; author: OPerson; at: number; edited: number | null; content: string;
  mentions: { users: Record<string, string>; roles: Record<string, { name: string; colour: string | null }>;
    channels: Record<string, string> };
  reply: { id: string; author: OPerson | null; text: string; attachment?: boolean; embed?: boolean;
    deleted?: boolean } | null;
  attachments: OAttachment[]; embeds: OEmbed[]; stickers: { name: string; url: string | null }[];
  components: OComponent[];
  forwards: { content: string; attachments: OAttachment[]; embeds: OEmbed[]; stickers: { name: string; url: string | null }[] }[];
  reactions: OReaction[]; system: string | null; pinned: boolean;
  deleted?: boolean; history?: string[];
};
export type OServerCard = { id: string; name: string; icon: string | null; members: number; hour: number; voice: number;
  watched: number; stored: number; prefix: string };
export type OServers = { servers: OServerCard[]; count: number; members: number; hour: number; dms: number };
export type OServer = OServerCard & {
  owner: string; emojis: number;
  activity: { hour: number; day: number; peopleHour: number; peopleDay: number; buckets: number[]; since: number };
  busiest: { id: string; name: string; count: number }[];
  voiceNow: { id: string; name: string; members: (OPerson & { muted: boolean; streaming: boolean })[] }[];
  newest: (OPerson & { joined: number })[];
  channels: { id: string; name: string; readable: boolean; tracked: boolean; today: number; category: string | null }[];
  timezone: string; restrictKinds: { key: string; label: string }[];
};
export type OVoiceMember = OPerson & { deaf: boolean; mute: boolean; live: boolean; video: boolean };
export type OLayout = {
  id: string; name: string; icon: string | null;
  groups: { name: string | null; channels: { id: string; name: string; kind: "text" | "thread" | "voice";
    readable?: boolean; members?: OVoiceMember[] }[] }[];
  members: { name: string; people: OPerson[] }[];
};
export type OChannelPage = {
  channel: { id: string; name: string; topic: string | null; canSend: boolean; readable: boolean };
  seq: number; messages: OMessage[]; stored?: { author: string; content: string }[];
};
export type OEvent = { seq: number; t: "new" | "edit" | "del" | "rx"; id: string; message?: OMessage; before?: string | null;
  reactions?: OReaction[] };
export type OMedia = { name: string; avatar: string | null; at: number; message: string; url: string;
  type: "image" | "video" | "audio" | "file"; gif: boolean; open?: string };
export type OSearch = { total: number; capped?: boolean; scanned?: boolean; terms?: string[]; more?: boolean; empty?: boolean;
  results: { id: string; author: string; content: string; at: number | null; channel: { id: string; name: string } }[] };
export type OMember = {
  id: string; inServer: boolean; name: string; username: string | null; avatar: string | null;
  roles: { name: string; colour: string }[];
  stats: { stored: number; accountAge: string; inServerFor: string; created: number | null; joined: number | null;
    firstSeen: number | null; lastSeen: number | null; cases: number };
  young: boolean; badges: string[]; permissions: string[]; boosting: number | null;
  invited: { kind: string; code: string | null; id: string | null; name: string | null } | null;
  mutual: { id: string; name: string }[]; hours: number[]; peak: [number, number] | null; timezone: string;
  topChannels: { id: string; name: string | null; count: number }[];
  restrictions: { kind: string; ends: number | null }[];
  history: { number: number; moderator: string; action: string; reason: string | null; duration: number | null;
    at: number }[];
};
export type OAlts = { name: string; young: (OPerson & { age: string; noAvatar: boolean })[]; bursts: OPerson[][];
  inviters: { id: string; name: string; count: number }[] };
export type OMemory = { name: string; message?: string;
  archive: { messages: number; authors: number; channels: number; first: number | null; last: number | null;
    exports: { name: string; size: string; at: number }[] };
  gifs: { url: string; image: string | null; label: string }[];
  stickers: { id: string; name: string; url: string | null }[] };
export type OAnnounce = { name: string; title: string; body: string; channels: { id: string; name: string }[] };
export type OFeedItem = {
  seq: number; kind: "msg" | "edit" | "del" | "rx" | "join" | "leave" | "voice"; at: number;
  guild: { id: string; name: string }; channel: { id: string; name: string } | null; user: OPerson | null;
  message?: { id: string; content: string; attachments: number; embeds: number }; before?: string | null;
  quote?: { author: string; avatar: string | null; content: string; attachments: number; authorId: string } | null;
  purge?: number | null; emoji?: { name: string; url: string | null }; verb?: string; messageId?: string;
  age?: number | null; what?: string; place?: string; moved_from?: string | null;
};
export type OLive = { seq: number; events: OFeedItem[]; guilds: { id: string; name: string }[];
  channels: { id: string; name: string }[] };
export type ODMs = { people: { id: string; name: string; username: string | null; avatar: string | null;
  last: number | null; count: number; blacklisted: boolean }[] };
export type ODM = { person: { id: string; name: string; username: string; avatar: string | null }; messages: OMessage[] };
export type Done = { ok: boolean; message: string };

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

async function upload(path: string, file: Blob, name: string): Promise<Library & { item: Media }> {
  const res = await fetch(`/api${path}`, {
    method: "POST", credentials: "same-origin", body: file,
    headers: { Accept: "application/json", "Content-Type": file.type || "application/octet-stream",
      "X-Syke-Request": "1", "X-File-Name": name.replace(/[^\w .-]/g, "").slice(0, 80) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const fallback = res.status === 413 ? "That picture is too big to upload. Use a smaller one, or paste a link."
      : "SYKE didn't answer. Try again in a moment.";
    throw new ApiError(res.status, data.error || fallback, data.field);
  }
  return data;
}

export const api = {
  me: () => get<Me>("/me"),
  owner: {
    servers: () => get<OServers>("/owner"),
    server: (g: string) => get<OServer>(`/owner/servers/${g}`),
    layout: (g: string) => get<OLayout>(`/owner/servers/${g}/layout`),
    settings: (g: string, body: { prefix?: string; timezone?: string; track?: string; untrack?: string }) =>
      call<Done>(`/owner/servers/${g}/settings`, { method: "POST", body: JSON.stringify(body) }),
    moderate: (g: string, body: { user: string; action: string; duration?: string; reason?: string; kinds?: string[] }) =>
      call<Done>(`/owner/servers/${g}/moderate`, { method: "POST", body: JSON.stringify(body) }),
    act: (g: string, what: "rescan" | "clear" | "leave") => call<Done>(`/owner/servers/${g}/${what}`, { method: "POST", body: "{}" }),
    emojis: (g: string) => get<{ name: string; emojis: { id: string; name: string; url: string; animated: boolean }[];
      stickers: { id: string; name: string; url: string | null }[] }>(`/owner/servers/${g}/emojis`),
    member: (g: string, u: string) => get<OMember>(`/owner/servers/${g}/members/${u}`),
    alts: (g: string) => get<OAlts>(`/owner/servers/${g}/alts`),
    memory: (g: string) => get<OMemory>(`/owner/servers/${g}/memory`),
    forget: (g: string, kind: "gif" | "sticker", value: string) =>
      call<OMemory>(`/owner/servers/${g}/memory/remove`, { method: "POST", body: JSON.stringify({ kind, value }) }),
    exportMemory: (g: string) => call<OMemory>(`/owner/servers/${g}/memory/export`, { method: "POST", body: "{}" }),
    exportUrl: (g: string, name: string) => `/api/owner/servers/${g}/memory/exports/${encodeURIComponent(name)}`,
    announce: (g: string) => get<OAnnounce>(`/owner/servers/${g}/announce`),
    postAnnouncement: (g: string, body: { channel: string; title: string; body: string }) =>
      call<Done>(`/owner/servers/${g}/announce`, { method: "POST", body: JSON.stringify(body) }),
    messages: (g: string, c: string, q: { before?: string; after?: string; around?: string } = {}) =>
      get<OChannelPage>(`/owner/servers/${g}/channels/${c}/messages?${new URLSearchParams(q as Record<string, string>)}`),
    events: (g: string, c: string, since: number) =>
      get<{ seq: number; events: OEvent[] }>(`/owner/servers/${g}/channels/${c}/events?since=${since}`),
    media: (g: string, c: string, before?: string | null) =>
      get<{ items: OMedia[]; oldest: string | null; done: boolean }>(
        `/owner/servers/${g}/channels/${c}/media${before ? `?before=${before}` : ""}`),
    reactions: (g: string, c: string, m: string) =>
      get<{ groups: { emoji: string; url: string | null; count: number; users: OPerson[] }[] }>(
        `/owner/servers/${g}/channels/${c}/messages/${m}/reactions`),
    say: (g: string, c: string, body: { content: string; reply_to?: string; ping?: boolean }) =>
      call<{ ok: boolean; message: OMessage | null }>(`/owner/servers/${g}/channels/${c}/say`,
        { method: "POST", body: JSON.stringify(body) }),
    search: (g: string, q: { q: string; channel?: string; here?: string; sort?: string; skip?: string }) =>
      get<OSearch>(`/owner/servers/${g}/search?${new URLSearchParams(q as Record<string, string>)}`),
    suggest: (g: string, f: string, q: string) =>
      get<{ items: { value: string; label: string; sub: string; icon: string | null }[] }>(
        `/owner/servers/${g}/suggest?${new URLSearchParams({ f, q })}`),
    live: (guild: string | null, since: number) =>
      get<OLive>(`/owner/live?${new URLSearchParams({ ...(guild ? { guild } : {}), since: String(since) })}`),
    dms: () => get<ODMs>("/owner/dms"),
    dm: (u: string, q: { before?: string; after?: string } = {}) =>
      get<ODM>(`/owner/dms/${u}?${new URLSearchParams(q as Record<string, string>)}`),
  },
  servers: () => get<ServerList>("/servers"),
  server: (id: string) => get<ServerDetail>(`/servers/${encodeURIComponent(id)}`),
  settings: (id: string) => get<Settings>(`/servers/${encodeURIComponent(id)}/settings`),
  save: (id: string, section: string, changes: Record<string, FieldValue>) =>
    call<{ section: Section; changed: number }>(`/servers/${encodeURIComponent(id)}/settings/${section}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    }),
  studio: (id: string) => get<Studio>(`/servers/${encodeURIComponent(id)}/studio`),
  saveLook: (id: string, panel: string, look: Look) =>
    call<{ panel: StudioPanel; said: string }>(`/servers/${encodeURIComponent(id)}/studio/${panel}`,
      { method: "PUT", body: JSON.stringify(look) }),
  uploadMedia: (id: string, file: Blob, name: string) => upload(`/servers/${encodeURIComponent(id)}/media`, file, name),
  deleteMedia: (id: string, mid: string) =>
    call<Library>(`/servers/${encodeURIComponent(id)}/media/${mid}`, { method: "DELETE" }),
  linkMedia: (id: string, url: string) =>
    call<{ url: string }>(`/servers/${encodeURIComponent(id)}/media/link`, { method: "POST", body: JSON.stringify({ url }) }),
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
  features: (id: string) => get<Features>(`/servers/${id}/features`),
  setFeatures: (id: string, changes: Record<string, boolean>) =>
    call<Features>(`/servers/${id}/features`, { method: "PATCH", body: JSON.stringify(changes) }),
  insights: (id: string, days: number) => get<Insights>(`/servers/${id}/insights?days=${days}`),
  yap: (id: string) => get<Yap>(`/servers/${id}/yap`),
  setYap: (id: string, body: { talk?: number; freaky?: number; edge?: number; habits?: Record<string, boolean> }) =>
    call<Yap>(`/servers/${id}/yap`, { method: "PATCH", body: JSON.stringify(body) }),
  setYapChannel: (id: string, channel: string, body: Partial<Pick<YapChannel, "on" | "talk" | "freaky" | "edge">>) =>
    call<Yap>(`/servers/${id}/yap/channels/${channel}`, { method: "PUT", body: JSON.stringify(body) }),
  blockYap: (id: string, body: { gif?: string; sticker?: string; unblock?: boolean }) =>
    call<Yap>(`/servers/${id}/yap/block`, { method: "POST", body: JSON.stringify(body) }),
  addYap: (id: string, kind: "lines" | "gifs" | "stickers", value: string) =>
    call<Yap>(`/servers/${id}/yap/custom`, { method: "POST", body: JSON.stringify({ kind, value }) }),
  removeYap: (id: string, kind: "lines" | "gifs" | "stickers", value: string) =>
    call<Yap>(`/servers/${id}/yap/custom`, { method: "DELETE", body: JSON.stringify({ kind, value }) }),
  lines: (id: string, q: string, offset: number) =>
    get<Lines>(`/servers/${id}/yap/lines?q=${encodeURIComponent(q)}&offset=${offset}`),
  forgetLine: (id: string, mid: string) => call<{ ok: boolean }>(`/servers/${id}/yap/lines/${mid}`, { method: "DELETE" }),
  levels: (id: string) => get<Levels>(`/servers/${id}/levels`),
  setRewards: (id: string, rewards: { level: number; role: string }[], stack: boolean) =>
    call<Levels>(`/servers/${id}/levels/rewards`, { method: "PUT", body: JSON.stringify({ rewards, stack }) }),
  resetLevels: (id: string, user: string) =>
    call<Levels>(`/servers/${id}/levels/reset`, { method: "POST", body: JSON.stringify({ user }) }),
  giveaways: (id: string) => get<Giveaways>(`/servers/${id}/giveaways`),
  createGiveaway: (id: string, body: { channel: string; prize: string; details: string; seconds: number;
    winners: number; role: string | null }) =>
    call<Giveaways>(`/servers/${id}/giveaways`, { method: "POST", body: JSON.stringify(body) }),
  giveawayAction: (id: string, gw: number, act: "end" | "reroll" | "cancel") =>
    call<Giveaways>(`/servers/${id}/giveaways/${gw}/${act}`, { method: "POST", body: "{}" }),
  economy: (id: string) => get<Economy>(`/servers/${id}/economy`),
  economyIdeas: (id: string) => call<{ ideas: EcoIdea[] }>(`/servers/${id}/economy/suggest`, { method: "POST", body: "{}" }),
  economyTheme: (id: string, idea: Partial<EcoIdea>) =>
    call<Economy>(`/servers/${id}/economy/theme`, { method: "POST", body: JSON.stringify(idea) }),
  economyPerks: (id: string, perks: Record<string, { on: boolean; price: number; days: number }>) =>
    call<Economy>(`/servers/${id}/economy/perks`, { method: "PUT", body: JSON.stringify(perks) }),
  economyItems: (id: string, items: EcoItem[]) =>
    call<Economy>(`/servers/${id}/economy/items`, { method: "PUT", body: JSON.stringify({ items }) }),
  economyGoal: (id: string, name: string, target: number) =>
    call<Economy>(`/servers/${id}/economy/goal`, { method: "POST", body: JSON.stringify({ name, target }) }),
  endEconomyGoal: (id: string) => call<Economy>(`/servers/${id}/economy/goal`, { method: "DELETE" }),
  economyBounty: (id: string, body: { task: string; reward: number; kind: string; goal: number; channel: string }) =>
    call<Economy>(`/servers/${id}/economy/bounties`, { method: "POST", body: JSON.stringify(body) }),
  removeEconomyBounty: (id: string, bid: number) =>
    call<Economy>(`/servers/${id}/economy/bounties/${bid}`, { method: "DELETE" }),
  economyAsset: async (id: string, kind: "background" | "frame", file: Blob) => {
    const res = await fetch(`/api/servers/${encodeURIComponent(id)}/economy/assets?kind=${kind}`, {
      method: "POST", credentials: "same-origin", body: file,
      headers: { Accept: "application/json", "Content-Type": file.type || "application/octet-stream",
        "X-Syke-Request": "1" },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError(res.status, data.error || "That picture didn't upload. Try another.", data.field);
    return data as { asset: number; thumb: string };
  },
  myLook: (id: string) => get<MyLook>(`/servers/${encodeURIComponent(id)}/me/look`),
  wear: (id: string, body: { item?: string; slot?: string }) =>
    call<MyLook>(`/servers/${encodeURIComponent(id)}/me/look`, { method: "PUT", body: JSON.stringify(body) }),
  economySalaries: (id: string, salaries: EcoSalary[]) =>
    call<Economy>(`/servers/${id}/economy/salaries`, { method: "PUT", body: JSON.stringify({ salaries }) }),
  resetEconomy: (id: string) => call<Economy>(`/servers/${id}/economy/reset`, { method: "POST", body: "{}" }),
  ticketStats: (id: string, days: number) => get<TicketStats>(`/servers/${id}/tickets/stats?days=${days}`),
  autoReplies: (id: string) => get<AutoReplies>(`/servers/${id}/autoreplies`),
  saveAutoReplies: (id: string, kind: "responders" | "triggers" | "rules", items: unknown[]) =>
    call<AutoReplies>(`/servers/${id}/autoreplies/${kind}`, { method: "PUT", body: JSON.stringify({ items }) }),
  action: (id: string, name: string) =>
    call<{ ok: boolean }>(`/servers/${encodeURIComponent(id)}/actions/${name}`, { method: "POST" }),
  logout: () =>
    fetch("/api/auth/logout", { method: "POST", credentials: "same-origin", headers: { "X-Syke-Request": "1" } }),
  loginUrl: "/api/auth/login",
};
