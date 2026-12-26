import type { Library, Look } from "../api";
import { PicturePicker } from "./media";
import { Segmented, Toggle } from "./kit";

export const SWATCHES = ["#ffc738", "#9c8248", "#5865f2", "#3ba55c", "#1fb88f", "#8b5cf6", "#f47b67", "#ed4245", "#eb459e", "#ffffff", "#23272a"];
const CORNER_LABEL: Record<string, string> = { avatar: "Avatar", icon: "Server icon", none: "None" };
const KEYWORDS = ["avatar", "icon", "none"];

/** The corner picture as a link (or null), from the setting and SYKE's default for it. */
export function cornerUrl(value: string, fallback: string, icons: { avatar?: string | null; icon?: string | null }) {
  const corner = value || fallback;
  if (corner === "avatar") return icons.avatar ?? null;
  if (corner === "icon") return icons.icon ?? null;
  return corner.startsWith("http") ? corner : null;
}

/** Colour, big picture, corner picture and footer: the part of a message's look every panel shares. */
export function LookFields({ id, look, set, defaults, corners, fields, footerLimit = 300, library, setLibrary, prefix = "lk" }: {
  id: string;
  look: Look;
  set: (patch: Partial<Look>) => void;
  defaults: { colour: string; thumbnail: string; footer: string };
  corners: string[];
  fields: (keyof Look)[];
  footerLimit?: number;
  library: Library;
  setLibrary: (l: Library) => void;
  prefix?: string;
}) {
  const has = (f: keyof Look) => fields.includes(f);
  const corner = look.thumbnail || defaults.thumbnail;
  const colour = (look.colour || defaults.colour).toLowerCase();
  return (
    <>
      {has("colour") && (
        <div className="control">
          <span className="label">Colour</span>
          <div className="swatches">
            {SWATCHES.map((c) => (
              <button key={c} type="button" className={`swatch${colour === c ? " on" : ""}`} style={{ background: c }}
                aria-label={`Use ${c}`} aria-pressed={colour === c} onClick={() => set({ colour: c })} />
            ))}
            <label className="swatch custom" title="Any colour">
              <input type="color" aria-label="Pick any colour" value={look.colour || defaults.colour}
                onChange={(e) => set({ colour: e.target.value })} />
            </label>
            {look.colour && <button type="button" className="link small" onClick={() => set({ colour: null })}>SYKE's colour</button>}
          </div>
        </div>
      )}

      {has("image") && (
        <PicturePicker id={id} label="Big picture" value={look.image} library={library} setLibrary={setLibrary}
          onChange={(url) => set({ image: url })} help="Shown big under the text. GIFs play in Discord." />
      )}

      {has("thumbnail") && (
        <div className="control">
          <span className="label">Corner picture</span>
          <Segmented label="Corner picture" value={KEYWORDS.includes(corner) ? corner : "custom"}
            onChange={(v) => set({ thumbnail: v === "custom" ? (look.thumbnail.startsWith("http") ? look.thumbnail : "custom") : v })}
            options={[...corners.map((c) => ({ value: c, label: CORNER_LABEL[c] ?? c })), { value: "custom", label: "Picture" }]} />
          {!KEYWORDS.includes(corner) && (
            <PicturePicker id={id} label="Corner picture" value={corner === "custom" ? "" : corner} library={library}
              setLibrary={setLibrary} onChange={(url) => set({ thumbnail: url || defaults.thumbnail })} />
          )}
        </div>
      )}

      {has("footer") && (
        <div className="control">
          <div className="label-row">
            <label className="label" htmlFor={`${prefix}-footer`}>
              Footer <span className="count">{look.footer.length}/{footerLimit}</span>
            </label>
            <span className="inline-toggle">
              <span className="muted small">Show</span>
              <Toggle on={!look.nofooter} label="Show the footer" onChange={(on) => set({ nofooter: !on })} />
            </span>
          </div>
          <input id={`${prefix}-footer`} value={look.footer} maxLength={footerLimit} disabled={!!look.nofooter}
            placeholder={defaults.footer || "Small text at the bottom"} onChange={(e) => set({ footer: e.target.value })} />
        </div>
      )}
    </>
  );
}
