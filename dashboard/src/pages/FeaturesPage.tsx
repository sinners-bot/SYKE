import { useState } from "react";
import { api, type Feature, type Features } from "../api";
import { useServer } from "../layout/ServerLayout";
import { Glyph } from "../ui/icons";
import { Card, Failed, Note, PageHead, Skeleton, Toggle, type Notice, useLoad } from "../ui/kit";

export default function FeaturesPage() {
  const { detail, refresh } = useServer();
  const id = detail.server.id;
  const { data, setData, error, reload } = useLoad(() => api.features(id), [id]);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState<Notice>(null);

  async function flip(f: Feature, on: boolean) {
    if (!data) return;
    setBusy(f.key);
    const before = data;
    setData({ ...data, features: data.features.map((x) => (x.key === f.key ? { ...x, on } : x)) });
    try {
      setData(await api.setFeatures(id, { [f.key]: on }));
      setNote({ ok: true, text: `${f.name} is ${on ? "on" : "off"}.` });
      refresh();
    } catch (e) {
      setData(before);
      setNote({ ok: false, text: (e as Error).message });
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <PageHead
        title="Features"
        lede="Switch whole parts of SYKE on or off for this server. Off means its commands are refused and it stops
          doing that thing on its own. Admin tools always stay on."
      />
      <Note note={note} onDone={() => setNote(null)} />
      {error && <Failed text={error} retry={reload} />}
      {!data && !error && <Skeleton rows={6} />}
      {data && <Board data={data} busy={busy} onFlip={flip} />}
    </>
  );
}

function Board({ data, busy, onFlip }: { data: Features; busy: string; onFlip: (f: Feature, on: boolean) => void }) {
  return (
    <>
      {data.groups.map((g) => {
        const items = data.features.filter((f) => f.group === g.key);
        if (!items.length) return null;
        const on = items.filter((f) => f.on).length;
        return (
          <Card key={g.key} title={g.title} sub={`${on} of ${items.length} on`}>
            <ul className="feature-grid">
              {items.map((f) => (
                <li key={f.key} className={`feature${f.on ? " on" : ""}`}>
                  <span className="feature-icon">
                    <Glyph name={f.icon} size={20} />
                  </span>
                  <span className="feature-text">
                    <span className="feature-name" id={`f-${f.key}`}>
                      {f.name}
                      {!f.default && !f.on && <span className="chip">Off until you switch it on</span>}
                    </span>
                    <span className="feature-about">{f.about}</span>
                  </span>
                  <Toggle on={f.on} label={f.name} busy={busy === f.key} onChange={(next) => onFlip(f, next)} />
                </li>
              ))}
            </ul>
          </Card>
        );
      })}
    </>
  );
}
