// What a search found, in words: titles and lines for the column and the card. No DOM, so it is unit-tested.
import type { JobView } from "../state/events";
import type { Kind, Place } from "../state/places";

export function plural(noun: string, n = 2) {
  if (n === 1) return noun;
  const words = noun.split(" ");
  const last = words.pop() ?? "";
  const many = /[^aeiou]y$/.test(last)
    ? `${last.slice(0, -1)}ies`
    : /(s|x|z|ch|sh)$/.test(last)
      ? `${last}es`
      : /(ing|land|wood)$/.test(last)
        ? last
        : `${last}s`;
  return [...words, many].join(" ");
}

export const capitalise = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export const count = (n: number, noun: string) => `${n.toLocaleString("en-US")} ${plural(noun, n)}`;
export const withArticle = (noun: string) => `${/^[aeiou]/i.test(noun) ? "an" : "a"} ${noun}`;

/** The kind of place a search looked for, in lower case ("golf course"), or null before it is read. */
export const nounOf = (view: JobView | null) => view?.plan?.concept_label?.toLowerCase() ?? null;

/** "l40-2024" -> 2024 */
export const yearOf = (layer: string | null | undefined) => {
  const m = /(\d{4})$/.exec(layer ?? "");
  return m ? Number(m[1]) : null;
};

export function placeTitle(p: Place, noun: string | null) {
  const what = noun ?? "place";
  if (p.name) return p.name;
  if (p.kind === "example" || p.kind === "mapped") return `Unnamed ${what}`;
  return `Possible ${what}`;
}

const MAP_SAYS: Record<Kind, string> = {
  example: "Example the search learned from",
  mapped: "Mapped, found without being shown it",
  new: "Not on the map",
  found: "",
};
const CHECK_SAYS: Record<string, string> = {
  confirmed: "Confirmed on the aerial image",
  rejected: "Rejected on the aerial image",
  uncertain: "Unclear on the aerial image",
};

/** One line under a place's name: what the map says of it, and the agent's check when there is one. */
export function placeLine(p: Place) {
  return [MAP_SAYS[p.kind], CHECK_SAYS[p.check.status]].filter(Boolean).join(". ") || "Found by the vector search";
}

const MAP_CARD: Record<Kind, string> = {
  example: "Mapped in OpenStreetMap; one of the examples the search learned from.",
  mapped: "Mapped in OpenStreetMap. The search found it without being shown it.",
  new: "Not on the map. The vector search found it from its likeness to the examples; check it on the image.",
  found: "The vector search found it from its likeness to the examples; check it on the image.",
};

/** The card's sentence about a place. */
export function placeAbout(p: Place) {
  return MAP_CARD[p.kind];
}

export const question = (noun: string | null) =>
  noun ? `Is this ${withArticle(noun)}?` : "Is this what you are looking for?";

/** "Of the top 50: 8 are mapped places the search was not shown, 8 are not on the map, 34 are examples it learned
 * from." Only when the search labelled its places. */
export function labelNote(places: Place[], top = 50) {
  const head = places.slice(0, top);
  if (!head.length || head.every((p) => p.kind === "found")) return null;
  const n = (k: Kind) => head.filter((p) => p.kind === k).length;
  const parts = [
    `${n("mapped")} ${n("mapped") === 1 ? "is a mapped place" : "are mapped places"} the search was not shown`,
    `${n("new")} ${n("new") === 1 ? "is" : "are"} not on the map`,
  ];
  if (n("example"))
    parts.push(`${n("example")} ${n("example") === 1 ? "is an example" : "are examples"} it learned from`);
  return `${head.length > 1 ? `Of the top ${head.length}` : "The result"}: ${parts.join(", ")}.`;
}

/** "Checked 8 on aerial images: 5 confirmed, 2 uncertain, 1 rejected." */
export function checkNote(places: Place[]) {
  const checked = places.filter((p) => p.check.status !== "unverified");
  if (!checked.length) return null;
  const parts = ["confirmed", "uncertain", "rejected"]
    .map((s) => [s, checked.filter((p) => p.check.status === s).length] as const)
    .filter(([, n]) => n)
    .map(([s, n]) => `${n} ${s}`);
  return `Checked ${checked.length} on aerial images: ${parts.join(", ")}.`;
}
