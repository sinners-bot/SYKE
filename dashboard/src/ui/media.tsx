import { useEffect, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { ImagePlus, Link2, Trash2, Upload, X } from "lucide-react";
import { api, ApiError, type Library, type Media } from "../api";

const ACCEPT = "image/png,image/jpeg,image/gif,image/webp";
const MB = 1024 * 1024;

export const mb = (bytes: number) => `${(bytes / MB).toFixed(bytes < 10 * MB ? 1 : 0)} MB`;

/** Big photos get shrunk in the browser so they fit; GIFs can't be, so they have to fit already. */
async function fit(file: File, max: number): Promise<Blob> {
  if (file.type === "image/gif") {
    if (file.size > max) throw new Error(`GIFs can be ${mb(max)} at most here. Paste a link to bigger ones.`);
    return file;
  }
  const bitmap = await createImageBitmap(file).catch(() => null);
  if (!bitmap) throw new Error("That picture won't open. Try another one.");
  const longest = Math.max(bitmap.width, bitmap.height);
  if (file.size <= max && longest <= 3000) return file;
  const scale = Math.min(1, 2400 / longest);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d")?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  for (const quality of [0.9, 0.8, 0.65, 0.5]) {
    const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/webp", quality));
    const out = blob && blob.type === "image/webp" ? blob
      : await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", quality));
    if (out && out.size <= max) return out;
  }
  throw new Error(`That picture is too big even after shrinking it. Use one under ${mb(max)}.`);
}

/** Uploads, picks from the server's library, or takes a link. Closes with the chosen picture's link. */
export function MediaLibrary({ id, library, setLibrary, open, onClose, onPick }: {
  id: string; library: Library; setLibrary: (l: Library) => void; open: boolean; onClose: () => void;
  onPick: (url: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [link, setLink] = useState("");
  const [over, setOver] = useState(false);

  useEffect(() => {
    const d = dialog.current;
    if (!d) return;
    if (open && !d.open) {
      setError(null);
      setLink("");
      d.showModal();
    } else if (!open && d.open) d.close();
  }, [open]);

  async function send(chosen: File | undefined) {
    if (!chosen) return;
    setError(null);
    if (!ACCEPT.split(",").includes(chosen.type)) {
      setError("Pick a PNG, JPG, GIF or WebP picture.");
      return;
    }
    setBusy("upload");
    try {
      const blob = await fit(chosen, library.maxBytes);
      const out = await api.uploadMedia(id, blob, chosen.name);
      setLibrary(out);
      onPick(out.item.url);
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(null);
      if (file.current) file.current.value = "";
    }
  }

  async function takeLink() {
    setError(null);
    setBusy("link");
    try {
      const out = await api.linkMedia(id, link.trim());
      onPick(out.url);
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  }

  async function remove(item: Media) {
    if (!confirm("Delete this picture? Messages that use it will show a broken picture.")) return;
    setBusy(item.id);
    try {
      setLibrary(await api.deleteMedia(id, item.id));
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setBusy(null);
    }
  }

  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    send(e.dataTransfer.files?.[0]);
  };
  const paste = (e: ClipboardEvent) => {
    const pasted = Array.from(e.clipboardData.files).find((f) => f.type.startsWith("image/"));
    if (pasted) {
      e.preventDefault();
      send(pasted);
    }
  };

  return (
    <dialog ref={dialog} className="sheet" onClose={onClose} onCancel={onClose} onPaste={paste}
      aria-labelledby="media-title">
      <div className="sheet-head">
        <h2 id="media-title">Add a picture or GIF</h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><X size={20} /></button>
      </div>

      {library.uploads ? (
        <div className={`drop${over ? " over" : ""}${busy === "upload" ? " busy" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
          <Upload size={26} aria-hidden="true" />
          <p><strong>{busy === "upload" ? "Uploading…" : "Drop a picture or GIF here"}</strong></p>
          <p className="muted">PNG, JPG, GIF or WebP, up to {mb(library.maxBytes)}. You can paste one too.</p>
          <button type="button" className="btn small" disabled={!!busy} onClick={() => file.current?.click()}>
            Choose from your device
          </button>
          <input ref={file} type="file" accept={ACCEPT} hidden onChange={(e) => send(e.target.files?.[0])} />
        </div>
      ) : (
        <p className="muted">Uploads aren't available on this copy of SYKE. Paste a link instead.</p>
      )}

      <form className="link-row" onSubmit={(e) => { e.preventDefault(); if (link.trim()) takeLink(); }}>
        <label className="label" htmlFor="media-link"><Link2 size={15} aria-hidden="true" /> Or paste a link</label>
        <div className="link-in">
          <input id="media-link" type="url" inputMode="url" placeholder="https://tenor.com/view/… or a picture's link"
            value={link} onChange={(e) => setLink(e.target.value)} />
          <button type="submit" className="btn small" disabled={!link.trim() || !!busy}>
            {busy === "link" ? "Checking…" : "Use link"}
          </button>
        </div>
        <p className="muted small">Tenor, Giphy and Imgur pages work: SYKE finds the GIF on the page.</p>
      </form>

      {error && <p className="note err" role="alert">{error}</p>}

      {(library.banners ?? []).length > 0 && (
        <>
          <div className="lib-head">
            <h3>Banners for role menus</h3>
            <span className="muted small">Animated, made by SYKE</span>
          </div>
          <ul className="lib banners">
            {(library.banners ?? []).map((b) => (
              <li key={b.key}>
                <button type="button" className="lib-pick" onClick={() => onPick(b.url)} disabled={!!busy}
                  aria-label={`Use the ${b.name} banner`}>
                  <img src={b.url} alt="" loading="lazy" />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {library.media.length > 0 && (
        <>
          <div className="lib-head">
            <h3>This server's pictures</h3>
            <span className="muted small">{library.count} of {library.maxFiles} · {mb(library.used)} used</span>
          </div>
          <ul className="lib">
            {library.media.map((m) => (
              <li key={m.id}>
                <button type="button" className="lib-pick" onClick={() => onPick(m.url)} disabled={!!busy}
                  aria-label={`Use ${m.name || "this picture"}, ${m.width} by ${m.height}`}>
                  <img src={m.url} alt="" loading="lazy" />
                  {m.kind === "gif" && <span className="lib-gif">GIF</span>}
                </button>
                <button type="button" className="lib-del" aria-label={`Delete ${m.name || "this picture"}`}
                  disabled={!!busy} onClick={() => remove(m)}>
                  <Trash2 size={15} />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </dialog>
  );
}

/** A picture setting: shows the picture, with Add/Change and Remove. */
export function PicturePicker({ id, label, value, onChange, library, setLibrary, help }: {
  id: string; label: string; value: string; onChange: (url: string) => void; library: Library;
  setLibrary: (l: Library) => void; help?: string;
}) {
  const [open, setOpen] = useState(false);
  const host = (() => {
    try {
      return new URL(value).hostname.replace(/^www\./, "");
    } catch {
      return "";
    }
  })();
  const mine = library.media.find((m) => m.url === value);
  const banner = (library.banners ?? []).find((b) => b.url === value);
  return (
    <div className="control picture">
      <span className="label">{label}</span>
      {value ? (
        <div className="pic-row">
          <img className="pic-thumb" src={value} alt="" />
          <div className="pic-meta">
            <span>{banner ? `${banner.name} banner` : mine ? (mine.name || "Uploaded picture") : host || "Linked picture"}</span>
            <span className="muted small">{banner ? "Animated, made by SYKE" : mine ? `${mine.width} × ${mine.height} · ${mb(mine.size)}`
              : "Link"}</span>
          </div>
          <button type="button" className="btn small ghost" onClick={() => setOpen(true)}>Change</button>
          <button type="button" className="icon-btn" aria-label={`Remove the ${label.toLowerCase()}`}
            onClick={() => onChange("")}><X size={18} /></button>
        </div>
      ) : (
        <button type="button" className="pic-add" onClick={() => setOpen(true)}>
          <ImagePlus size={20} aria-hidden="true" /> Add a picture or GIF
        </button>
      )}
      {help && <span className="help">{help}</span>}
      <MediaLibrary id={id} library={library} setLibrary={setLibrary} open={open} onClose={() => setOpen(false)}
        onPick={(url) => { onChange(url); setOpen(false); }} />
    </div>
  );
}
