// What the backend offers (GET /health, /concepts, /regions). Concepts and regions are fetched once per page load;
// they are a nicety (prompt chips, state names), so the app works on ids without them.
import { useEffect, useState } from "react";
import { getHealth, listConcepts, listRegions, type Concept, type Health, type Region } from "../api/client";

function once<T>(load: () => Promise<T>) {
  let p: Promise<T> | null = null;
  return () =>
    (p ??= load().catch((e: unknown) => {
      p = null; // try again next time
      throw e;
    }));
}

const concepts = once(() => listConcepts().then((r) => r.concepts));
// The start screen's example searches. The live API sends them as `example_prompts` beside an empty `concepts` (an
// additive field the contract does not list yet); older backends and the mocks have them on each concept.
const prompts = once(() =>
  listConcepts().then((r) => {
    const extra = (r as { example_prompts?: unknown }).example_prompts;
    const top = Array.isArray(extra) ? extra.filter((x): x is string => typeof x === "string") : [];
    return top.length ? top : r.concepts.flatMap((c) => c.example_prompts.slice(0, 1));
  }),
);
const regions = once(() => listRegions().then((r) => r.regions));

function useLoaded<T>(load: () => Promise<T[]>): T[] {
  const [items, setItems] = useState<T[]>([]);
  useEffect(() => {
    let live = true;
    load()
      .then((xs) => live && setItems(xs))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [load]);
  return items;
}

export const useConcepts = (): Concept[] => useLoaded(concepts);
export const useExamplePrompts = (): string[] => useLoaded(prompts);
export const useRegions = (): Region[] => useLoaded(regions);

export const regionName = (list: Region[], id: string) => list.find((r) => r.id === id)?.name ?? id;

/** "Massachusetts", "Ohio and Texas", "12 states", "the contiguous US" (all 49). */
export function regionWords(list: Region[], ids: string[]) {
  if (list.length && ids.length >= list.length) return "the contiguous US";
  if (ids.length > 3) return `${ids.length} states`;
  const names = ids.map((id) => regionName(list, id));
  return names.length <= 1 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
}

/** GET /health every minute while the page is open; null until the first answer or when it fails. */
export function useHealth(): Health | null {
  const [health, setHealth] = useState<Health | null>(null);
  useEffect(() => {
    let live = true;
    const check = () =>
      getHealth()
        .then((h) => live && setHealth(h))
        .catch(() => live && setHealth(null));
    void check();
    const t = setInterval(() => !document.hidden && void check(), 60_000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, []);
  return health;
}
