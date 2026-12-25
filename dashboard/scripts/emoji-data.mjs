// Builds src/ui/emoji-data.json, the emoji picker's list: every emoji up to Emoji 15.0 (what Discord and the bot's
// `emoji` library accept), grouped like Discord's picker, with names and search words.
// Sources: unicode-emoji-json (names and groups) and emojilib (keywords), both MIT. Run: node scripts/emoji-data.mjs
import { readFileSync, writeFileSync } from "node:fs";

const groups = JSON.parse(readFileSync("node_modules/unicode-emoji-json/data-by-group.json", "utf8"));
const words = JSON.parse(readFileSync("node_modules/emojilib/dist/emoji-en-US.json", "utf8"));
const SHORT = { "Smileys & Emotion": "Smileys", "People & Body": "People", "Animals & Nature": "Nature",
  "Food & Drink": "Food", "Travel & Places": "Travel", "Activities": "Activities", "Objects": "Objects",
  "Symbols": "Symbols", "Flags": "Flags" };
const ORDER = ["Smileys", "People", "Nature", "Food", "Activities", "Travel", "Objects", "Symbols", "Flags"];

const out = groups.map((g) => ({
  name: SHORT[g.name] ?? g.name,
  items: g.emojis.filter((e) => Number(e.emoji_version) <= 15.0).map((e) => {
    const own = new Set(e.name.toLowerCase().split(/[\s_:-]+/));
    const extra = [...new Set((words[e.emoji] ?? []).flatMap((w) => w.toLowerCase().split(/[\s_:-]+/)))]
      .filter((w) => w && !own.has(w) && /^[a-z0-9]+$/.test(w));
    return extra.length ? [e.emoji, e.name, extra.join(" ")] : [e.emoji, e.name];
  }),
})).sort((a, b) => ORDER.indexOf(a.name) - ORDER.indexOf(b.name));

writeFileSync("src/ui/emoji-data.json", JSON.stringify(out));
console.log(out.map((g) => `${g.name} ${g.items.length}`).join(", "));
