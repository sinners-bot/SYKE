import { useEffect, useState } from "react";
import { Plus, Sparkles, Trash2 } from "lucide-react";
import { api, type EcoIdea, type EcoItem, type EcoItemType, type EcoSalary, type Economy, type Section }
  from "../api";
import { useServer } from "../layout/ServerLayout";
import { Card, Empty, Failed, Note, PageHead, Power, Skeleton, Stat, Toggle, type Notice, fmt, until, useLoad }
  from "../ui/kit";
import { SectionForm, cache, useSettings } from "./SettingsPage";

type Say = (ok: boolean, text: string) => void;

export default function EconomyPage() {
  const { detail, me, refresh } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.economy(id), [id]);
  const { settings, setSettings } = useSettings(id, me);
  const [note, setNote] = useState<Notice>(null);
  const [busy, setBusy] = useState("");
  const say: Say = (ok, text) => setNote({ ok, text });

  async function power(on: boolean) {
    setBusy("power");
    try {
      await api.setFeatures(id, { money: on });
      setData(await api.economy(id));
      say(true, on ? "The economy is on. People start earning as they chat." : "The economy is off.");
      refresh();
    } catch (e) {
      say(false, (e as Error).message);
    } finally {
      setBusy("");
    }
  }

  const section = settings?.sections.find((s) => s.key === "economy");
  const earning = settings?.sections.find((s) => s.key === "earning");
  async function saved(next: Section) {
    if (!settings) return;
    const fresh = { ...settings, sections: settings.sections.map((s) => (s.key === next.key ? next : s)) };
    cache.set(id, fresh);
    setSettings(fresh);
    setData(await api.economy(id));
  }

  return (
    <>
      <PageHead title="Economy" lede="Money in your server's own name and look. People earn it by chatting, hanging out in
        voice, helping newcomers and getting reactions, then spend it on perks, trading cards and the shared pot."
        actions={data && <Power on={data.on} label="Economy" busy={busy === "power"} onChange={power} />} />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={8} />}
      {data && !data.on && (
        <Card className="callout-card">
          <p><strong>The economy is off.</strong> Nobody earns and the money commands are switched off until you turn it
            on with the switch above.</p>
        </Card>
      )}
      {data && (
        <>
          <Look data={data} id={id} onData={setData} say={say} />
          <div className="stat-row">
            <Stat label="In wallets" value={`${fmt(data.totals.money)} ${data.theme.plural}`}
              hint={`${fmt(data.totals.wallets)} people`} />
            <Stat label="Earned so far" value={fmt(data.totals.earned)} hint="all time" />
            <Stat label="Season" value={data.season.length === "off" ? "None" : data.season.label}
              hint={data.season.ends ? `ends ${until(data.season.ends)}` : "money never resets"} />
          </div>
          {earning && settings && (
            <Card title="Ways to earn" sub="On top of chatting, voice, helping newcomers, reactions, kept promises, quiz
              wins and birthdays.">
              <SectionForm bare serverId={id} section={earning} settings={settings} onSaved={saved} />
            </Card>
          )}
          <Salaries data={data} id={id} onData={setData} say={say} />
          <Perks data={data} id={id} onData={setData} say={say} />
          <Items data={data} id={id} onData={setData} say={say} />
          <Pot data={data} id={id} onData={setData} say={say} />
          <Bounties data={data} id={id} onData={setData} say={say} />
          {section && settings && (
            <Card title="The basics" sub="The money's name, how fast people earn, seasons and where SYKE posts.">
              <SectionForm bare serverId={id} section={section} settings={settings} onSaved={saved} />
            </Card>
          )}
          <Card title="Start over" sub="Delete every wallet in the server. Cards, badges and perks stay.">
            <button className="btn small ghost danger" type="button" onClick={async () => {
              if (!confirm(`Delete all ${fmt(data.totals.wallets)} wallets? This can't be undone.`)) return;
              try {
                setData(await api.resetEconomy(id));
                say(true, "Every wallet is gone. Everyone starts again.");
              } catch (e) {
                say(false, (e as Error).message);
              }
            }}>Reset every wallet</button>
          </Card>
        </>
      )}
    </>
  );
}

type Part = { data: Economy; id: string; onData: (d: Economy) => void; say: Say };

function Look({ data, id, onData, say }: Part) {
  const [ideas, setIdeas] = useState<EcoIdea[] | null>(null);
  const [busy, setBusy] = useState(false);

  async function suggest() {
    setBusy(true);
    try {
      setIdeas((await api.economyIdeas(id)).ideas);
    } catch (e) {
      say(false, (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function use(idea: EcoIdea) {
    try {
      onData(await api.economyTheme(id, idea));
      setIdeas(null);
      say(true, `Money here is ${idea.plural} now, and the shop is ${idea.shop}.`);
    } catch (e) {
      say(false, (e as Error).message);
    }
  }

  const t = data.theme;
  return (
    <Card title="The look" sub="Every wallet, shop, receipt, card and podium is drawn like this. Change the name, icon,
      style and colour under Settings, or let SYKE suggest a theme from your server."
      actions={<button className="btn small" type="button" disabled={busy} onClick={suggest}>
        <Sparkles size={15} aria-hidden="true" /> {busy ? "Thinking…" : "Suggest a theme"}</button>}>
      <div className="eco-look">
        <img className="eco-preview" src={data.preview} alt={`A wallet in this server's look: ${t.plural}, ${t.styleName}`}
          width={1000} height={420} />
        <dl className="eco-facts">
          <div><dt>Money</dt><dd>{t.singular} / {t.plural}</dd></div>
          <div><dt>Shop</dt><dd>{t.shop}</dd></div>
          <div><dt>Style</dt><dd>{t.styleName}{t.accent ? `, ${t.accent}` : ", colours from the server icon"}</dd></div>
        </dl>
      </div>
      {ideas && (
        <ul className="eco-ideas" aria-label="Theme ideas">
          {ideas.map((idea, i) => (
            <li key={i}>
              <img src={idea.preview} alt={`${idea.plural} at ${idea.shop}, ${idea.styleName}`} width={1000} height={420} />
              <div className="eco-idea-text">
                <strong>{idea.plural} at {idea.shop}</strong>
                <span className="muted small">{idea.styleName}{idea.why ? `. ${idea.why}` : ""}</span>
              </div>
              <button className="btn small" type="button" onClick={() => use(idea)}>Use this</button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

type SalaryRow = { role: string; amount: string; period: "daily" | "weekly" };

function Salaries({ data, id, onData, say }: Part) {
  const { me } = useServer();
  const { settings } = useSettings(id, me);
  const start = () => data.salaries.map((x) => ({ role: x.role, amount: String(x.amount), period: x.period }));
  const [rows, setRows] = useState<SalaryRow[]>(start);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRows(start()), [data]); // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = JSON.stringify(rows) !== JSON.stringify(start());
  const roles = (settings?.roles ?? []).filter((r) => r.name !== "@everyone");
  const edit = (i: number, patch: Partial<SalaryRow>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function save() {
    setBusy(true);
    try {
      const salaries: EcoSalary[] = rows.filter((r) => r.role).map((r) => ({ role: r.role,
        amount: Number(r.amount) || 0, period: r.period }));
      onData(await api.economySalaries(id, salaries));
      say(true, "Salaries saved.");
    } catch (e) {
      say(false, (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Role salaries" sub={`Pay roles like Mods, VIPs or Boosters every day or week, in
      ${data.theme.plural}.`}>
      {rows.length === 0 && <Empty title="No salaries yet" />}
      <ul className="eco-items">
        {rows.map((row, i) => (
          <li key={i}>
            <label className="grow">
              <span>Role</span>
              <select value={row.role} onChange={(e) => edit(i, { role: e.target.value })}>
                <option value="">Pick a role</option>
                {roles.map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
              </select>
            </label>
            <label>
              <span>Pay</span>
              <input type="number" min={1} inputMode="numeric" value={row.amount}
                onChange={(e) => edit(i, { amount: e.target.value })} />
            </label>
            <label>
              <span>Every</span>
              <select value={row.period} onChange={(e) => edit(i, { period: e.target.value as SalaryRow["period"] })}>
                <option value="daily">Day</option>
                <option value="weekly">Week</option>
              </select>
            </label>
            <button className="icon-btn" type="button" aria-label="Remove this salary"
              onClick={() => setRows(rows.filter((_, j) => j !== i))}><Trash2 size={16} aria-hidden="true" /></button>
          </li>
        ))}
      </ul>
      <div className="row-actions">
        <button className="btn small ghost" type="button" disabled={rows.length >= 15}
          onClick={() => setRows([...rows, { role: "", amount: "100", period: "daily" }])}>
          <Plus size={15} aria-hidden="true" /> Add a salary
        </button>
      </div>
      <div className={`savebar${dirty ? " dirty" : ""}`}>
        <button className="btn" type="button" disabled={!dirty || busy} onClick={save}>
          {busy ? "Saving…" : dirty ? "Save salaries" : "No changes"}</button>
      </div>
    </Card>
  );
}

type PerkRow = { on: boolean; price: string; days: string };

function Perks({ data, id, onData, say }: Part) {
  const start = () => Object.fromEntries(data.perks.map((p) => [p.key, { on: p.on, price: String(p.price),
    days: String(p.days) }])) as Record<string, PerkRow>;
  const [rows, setRows] = useState<Record<string, PerkRow>>(start);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRows(start()), [data]); // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = JSON.stringify(rows) !== JSON.stringify(start());

  async function save() {
    setBusy(true);
    try {
      const body = Object.fromEntries(Object.entries(rows).map(([k, r]) => [k, { on: r.on, price: Number(r.price) || 0,
        days: Number(r.days) || 0 }]));
      onData(await api.economyPerks(id, body));
      say(true, "Perks saved.");
    } catch (e) {
      say(false, (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Perks" sub={`What ${data.theme.shop} sells: the server itself. Set each one's price in
      ${data.theme.plural} and how long it lasts.`}>
      <ul className="eco-perks">
        {data.perks.map((p) => {
          const row = rows[p.key];
          if (!row) return null;
          const set = (patch: Partial<PerkRow>) => setRows({ ...rows, [p.key]: { ...row, ...patch } });
          return (
            <li key={p.key} className={row.on ? "" : "off"}>
              <Toggle on={row.on} label={p.name} onChange={(on) => set({ on })} />
              <span className="eco-perk-text">
                <strong>{p.name}</strong>
                <span className="muted small">{p.on && !p.available ? p.why : p.about}</span>
              </span>
              <label>
                <span>Price</span>
                <input type="number" min={0} inputMode="numeric" value={row.price}
                  onChange={(e) => set({ price: e.target.value })} />
              </label>
              {p.timed ? (
                <label>
                  <span>Days</span>
                  <input type="number" min={1} max={365} inputMode="numeric" value={row.days}
                    onChange={(e) => set({ days: e.target.value })} />
                </label>
              ) : <span className="eco-perk-gap" aria-hidden="true" />}
            </li>
          );
        })}
      </ul>
      <div className={`savebar${dirty ? " dirty" : ""}`}>
        <button className="btn" type="button" disabled={!dirty || busy} onClick={save}>
          {busy ? "Saving…" : dirty ? "Save perks" : "No changes"}</button>
      </div>
    </Card>
  );
}

type ItemRow = { id?: string; name: string; type: EcoItemType; price: string; about: string; category: string;
  role: string; channel: string; asset: number | null; thumb: string | null; title: string; days: string; stock: string;
  once: boolean };

const ITEM_TYPES: { key: EcoItemType; label: string }[] = [
  { key: "role", label: "A role" },
  { key: "channel", label: "Access to a channel" },
  { key: "background", label: "A profile background" },
  { key: "frame", label: "An avatar frame" },
  { key: "title", label: "A title" },
  { key: "other", label: "Something staff hand over" },
];

function Items({ data, id, onData, say }: Part) {
  const { me } = useServer();
  const { settings } = useSettings(id, me);
  const start = () => data.items.map((i) => ({ id: i.id, name: i.name, type: i.type, price: String(i.price),
    about: i.about, category: i.category, role: i.role ?? "", channel: i.channel ?? "", asset: i.asset,
    thumb: i.thumb ?? null, title: i.title, days: i.days ? String(i.days) : "",
    stock: i.stock === null ? "" : String(i.stock), once: i.once })) as ItemRow[];
  const [rows, setRows] = useState<ItemRow[]>(start);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(-1);
  useEffect(() => setRows(start()), [data]); // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = JSON.stringify(rows.map(({ thumb, ...r }) => r)) !==
    JSON.stringify(start().map(({ thumb, ...r }) => r)); // eslint-disable-line @typescript-eslint/no-unused-vars
  const roles = (settings?.roles ?? []).filter((r) => r.assignable);
  const channels = [...(settings?.channels ?? []), ...(settings?.voices ?? []), ...(settings?.categories ?? [])];
  const edit = (i: number, patch: Partial<ItemRow>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function upload(i: number, kind: "background" | "frame", file: File | undefined) {
    if (!file) return;
    setUploading(i);
    try {
      const done = await api.economyAsset(id, kind, file);
      edit(i, { asset: done.asset, thumb: done.thumb });
    } catch (e) {
      say(false, (e as Error).message);
    } finally {
      setUploading(-1);
    }
  }

  async function save() {
    setBusy(true);
    try {
      const items: EcoItem[] = rows.filter((r) => r.name.trim()).map((r) => ({ id: r.id, name: r.name, type: r.type,
        price: Number(r.price) || 0, about: r.about, category: r.category, role: r.role || null,
        channel: r.channel || null, asset: r.asset, title: r.title, days: Number(r.days) || 0,
        stock: r.stock === "" ? null : Number(r.stock), once: r.once }));
      onData(await api.economyItems(id, items));
      say(true, "Items saved.");
    } catch (e) {
      say(false, (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Your own items" sub="Sell whatever you like: roles, access to a channel, profile backgrounds and avatar
      frames you upload, titles, or something staff hand over (they get told in the review channel). Put items in
      sections to organise the shop.">
      {rows.length === 0 && <Empty title="No items yet">A VIP role, the members-only lounge, a background of your
        server's art, a shoutout…</Empty>}
      <ul className="eco-items">
        {rows.map((row, i) => (
          <li key={row.id ?? `new-${i}`}>
            <label className="kind">
              <span>Kind</span>
              <select value={row.type} onChange={(e) => edit(i, { type: e.target.value as EcoItemType })}>
                {ITEM_TYPES.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
              </select>
            </label>
            <label className="grow">
              <span>Name</span>
              <input value={row.name} maxLength={40} onChange={(e) => edit(i, { name: e.target.value })} />
            </label>
            <label>
              <span>Price</span>
              <input type="number" min={0} inputMode="numeric" value={row.price}
                onChange={(e) => edit(i, { price: e.target.value })} />
            </label>
            {row.type === "role" && (
              <label className="grow">
                <span>Role it gives</span>
                <select value={row.role} onChange={(e) => edit(i, { role: e.target.value })}>
                  <option value="">Pick a role</option>
                  {roles.map((r) => <option key={r.id} value={r.id}>@{r.name}</option>)}
                </select>
              </label>
            )}
            {row.type === "channel" && (
              <label className="grow">
                <span>Channel it opens</span>
                <select value={row.channel} onChange={(e) => edit(i, { channel: e.target.value })}>
                  <option value="">Pick a channel</option>
                  {channels.map((c) => <option key={c.id} value={c.id}>{"#"}{c.name}</option>)}
                </select>
              </label>
            )}
            {(row.type === "background" || row.type === "frame") && (
              <span className="eco-upload">
                {data.items.find((x) => x.id === row.id)?.creator && (
                  <span className="muted small">by {data.items.find((x) => x.id === row.id)?.creator}</span>
                )}
                {row.thumb && <img src={row.thumb} alt="" className={row.type === "frame" ? "frame" : ""} />}
                <label className="btn small ghost">
                  {uploading === i ? "Uploading…" : row.asset ? "Replace picture" : "Upload picture"}
                  <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden
                    onChange={(e) => upload(i, row.type as "background" | "frame", e.target.files?.[0])} />
                </label>
                <span className="muted small">{row.type === "frame" ? "A PNG with a see-through middle"
                  : "Wide pictures work best"}</span>
              </span>
            )}
            {row.type === "title" && (
              <label className="grow">
                <span>Title</span>
                <input value={row.title} maxLength={24} placeholder={row.name || "Night Owl"}
                  onChange={(e) => edit(i, { title: e.target.value })} />
              </label>
            )}
            {(row.type === "role" || row.type === "channel") && (
              <label>
                <span>Days</span>
                <input type="number" min={0} max={365} placeholder="Keep" inputMode="numeric" value={row.days}
                  onChange={(e) => edit(i, { days: e.target.value })} />
              </label>
            )}
            <label>
              <span>Stock</span>
              <input type="number" min={0} placeholder="No limit" inputMode="numeric" value={row.stock}
                onChange={(e) => edit(i, { stock: e.target.value })} />
            </label>
            <label className="grow">
              <span>Section</span>
              <input value={row.category} maxLength={30} placeholder="Automatic"
                onChange={(e) => edit(i, { category: e.target.value })} />
            </label>
            <label className="wide">
              <span>Description</span>
              <input value={row.about} maxLength={80} onChange={(e) => edit(i, { about: e.target.value })} />
            </label>
            <span className="inline-toggle">
              <Toggle on={row.once} label="One each" onChange={(once) => edit(i, { once })} />
              <span>One each</span>
            </span>
            <button className="icon-btn" type="button" aria-label={`Remove ${row.name || "this item"}`}
              onClick={() => setRows(rows.filter((_, j) => j !== i))}>
              <Trash2 size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <div className="row-actions">
        <button className="btn small ghost" type="button" disabled={rows.length >= 30} onClick={() => setRows([...rows,
          { name: "", type: "role", price: "500", about: "", category: "", role: "", channel: "", asset: null,
            thumb: null, title: "", days: "", stock: "", once: false }])}>
          <Plus size={15} aria-hidden="true" /> Add an item
        </button>
      </div>
      <div className={`savebar${dirty ? " dirty" : ""}`}>
        <button className="btn" type="button" disabled={!dirty || busy || uploading >= 0} onClick={save}>
          {busy ? "Saving…" : dirty ? "Save items" : "No changes"}</button>
      </div>
    </Card>
  );
}

function Pot({ data, id, onData, say }: Part) {
  const [name, setName] = useState("");
  const [target, setTarget] = useState("5000");
  const goal = data.goal;

  async function start() {
    try {
      onData(await api.economyGoal(id, name, Number(target) || 0));
      setName("");
      say(true, "The goal is up. Everyone can chip in with !pot give.");
    } catch (e) {
      say(false, (e as Error).message);
    }
  }

  async function end() {
    if (!goal || !confirm(`End "${goal.name}" and give everyone their money back?`)) return;
    try {
      onData(await api.endEconomyGoal(id));
      say(true, "The goal is off and everyone got their money back.");
    } catch (e) {
      say(false, (e as Error).message);
    }
  }

  return (
    <Card title="The pot" sub="A goal everyone chips into. When it's full SYKE posts it in the economy channel and you
      deliver.">
      {goal ? (
        <div className="eco-goal">
          <div className="eco-goal-head">
            <strong>{goal.name}</strong>
            <span>{fmt(goal.raised)} / {fmt(goal.target)} {data.theme.plural}</span>
          </div>
          <span className="xpbar" role="progressbar" aria-valuemin={0} aria-valuemax={goal.target}
            aria-valuenow={goal.raised} aria-label={`${goal.name} progress`}>
            <span style={{ width: `${Math.min(100, (goal.raised / goal.target) * 100)}%` }} />
          </span>
          {goal.givers.length > 0 && (
            <p className="muted small">Top givers: {goal.givers.map((g) => `${g.name} (${fmt(g.amount)})`).join(", ")}</p>
          )}
          <button className="btn small ghost danger" type="button" onClick={end}>End and refund</button>
        </div>
      ) : (
        <form className="eco-form" onSubmit={(e) => { e.preventDefault(); start(); }}>
          <label className="grow">
            <span>Goal</span>
            <input value={name} maxLength={60} placeholder="Movie night" onChange={(e) => setName(e.target.value)}
              required />
          </label>
          <label>
            <span>Target</span>
            <input type="number" min={1} inputMode="numeric" value={target} onChange={(e) => setTarget(e.target.value)} />
          </label>
          <button className="btn" type="submit">Start the goal</button>
        </form>
      )}
    </Card>
  );
}

const KINDS: { key: string; label: string; unit: string }[] = [
  { key: "manual", label: "A task people claim", unit: "" },
  { key: "messages", label: "Send messages", unit: "messages" },
  { key: "voice", label: "Time in voice", unit: "minutes" },
  { key: "reactions", label: "Get reactions", unit: "reactions" },
  { key: "welcome", label: "Help newcomers", unit: "newcomers" },
];

function Bounties({ data, id, onData, say }: Part) {
  const { me } = useServer();
  const { settings } = useSettings(id, me);
  const [kind, setKind] = useState("manual");
  const [task, setTask] = useState("");
  const [goal, setGoal] = useState("50");
  const [reward, setReward] = useState("300");
  const [channel, setChannel] = useState("");
  const unit = KINDS.find((k) => k.key === kind)?.unit ?? "";

  async function post() {
    try {
      onData(await api.economyBounty(id, { task, reward: Number(reward) || 0, kind, goal: Number(goal) || 0,
        channel }));
      setTask("");
      say(true, "Bounty posted. The server pays the reward.");
    } catch (e) {
      say(false, (e as Error).message);
    }
  }

  return (
    <Card title="Bounties" sub="Tasks with a reward. Members post their own with !bounty post; these are paid by the
      server. SYKE counts messages, voice time, reactions and newcomers helped himself: the first to get there wins.">
      {data.bounties.length === 0 ? <Empty title="No bounties right now" /> : (
        <ul className="eco-bounties">
          {data.bounties.map((b) => (
            <li key={b.id}>
              <span className="place">#{b.id}</span>
              <span className="grow">
                <strong>{b.task.replace(/<#\d+>/g, "a channel")}</strong>
                <span className="muted small">{b.paidBy === "server" ? "Paid by the server" : `Posted by ${b.poster.name}`}
                  {" · "}ends {until(b.until)}</span>
              </span>
              <span className="eco-reward">{fmt(b.reward)}</span>
              <button className="icon-btn" type="button" aria-label={`Take down bounty ${b.id}`} onClick={async () => {
                try {
                  onData(await api.removeEconomyBounty(id, b.id));
                } catch (e) {
                  say(false, (e as Error).message);
                }
              }}><Trash2 size={15} aria-hidden="true" /></button>
            </li>
          ))}
        </ul>
      )}
      <form className="eco-form" onSubmit={(e) => { e.preventDefault(); post(); }}>
        <label className="kind">
          <span>Kind</span>
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
          </select>
        </label>
        {kind === "manual" ? (
          <label className="grow">
            <span>Task</span>
            <input value={task} maxLength={200} placeholder="Draw the server mascot" required
              onChange={(e) => setTask(e.target.value)} />
          </label>
        ) : (
          <label>
            <span>How many {unit}</span>
            <input type="number" min={1} inputMode="numeric" value={goal} onChange={(e) => setGoal(e.target.value)} />
          </label>
        )}
        <label>
          <span>Reward</span>
          <input type="number" min={1} inputMode="numeric" value={reward} onChange={(e) => setReward(e.target.value)} />
        </label>
        <label className="grow">
          <span>{kind === "messages" ? "Only in" : "Announce in"}</span>
          <select value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">{kind === "messages" ? "Any channel" : "The economy channel"}</option>
            {(settings?.channels ?? []).map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
          </select>
        </label>
        <button className="btn" type="submit">Post bounty</button>
      </form>
    </Card>
  );
}
