import { describe, expect, it } from "vitest";
import {
  fit,
  fitClosed,
  initialLayout,
  loadLayout,
  MAP_MIN,
  mapWidth,
  PANES,
  resize,
  saveLayout,
  toggle,
} from "./layout";

const openLayout = (w: number) => ({ ...initialLayout(w), resultsOpen: true });

describe("layout", () => {
  it("starts with the chats folded below 1,400 px", () => {
    expect(openLayout(1600).chatsOpen).toBe(true);
    expect(openLayout(1280).chatsOpen).toBe(false);
    expect(openLayout(1280).chat).toBe(420);
  });

  it("leaves the map its 400 px by shrinking, then folding", () => {
    const wide = { ...openLayout(1600), chat: 700, results: 500 };
    const l = fit(wide, 1600);
    expect(mapWidth(l, 1600)).toBeGreaterThanOrEqual(MAP_MIN);
    expect(l.results).toBe(PANES.results.min); // results shrink first
    expect(l.chatsOpen).toBe(true);

    const small = fit(openLayout(1600), 1100);
    expect(mapWidth(small, 1100)).toBeGreaterThanOrEqual(MAP_MIN);
    expect(small.chatsOpen).toBe(false); // everything at its minimum, then the chats fold
    expect(small.resultsOpen).toBe(true);
  });

  it("keeps a layout that fits as it is", () => {
    const l = openLayout(1600);
    expect(fit(l, 1600)).toEqual(l);
  });

  it("clamps a drag to min, max and the map's room", () => {
    const l = openLayout(1600);
    expect(resize(l, "chat", 100, 1600).chat).toBe(360);
    expect(resize(l, "chat", 900, 1600).chat).toBe(620); // 1600 - 260 - 320 - 400
    expect(resize(l, "chat", 900, 1800).chat).toBe(720);
    // at 1,400 px: 1400 - 260 - 320 - 400 = 420 left for the chat
    expect(resize(l, "chat", 700, 1400).chat).toBe(420);
    expect(resize(l, "results", 333.4, 1600).results).toBe(333);
  });

  it("folds and opens", () => {
    const l = initialLayout(1600);
    expect(l.resultsOpen).toBe(false); // results start folded
    expect(toggle(l, "results").resultsOpen).toBe(true);
    expect(toggle(l, "chats", true).chatsOpen).toBe(true);
    expect(mapWidth(l, 1600)).toBe(1600 - 260 - 420 - 44);
  });

  it("saves and loads, and survives broken storage", () => {
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
    };
    const l = { ...initialLayout(1600), chat: 500, resultsOpen: false };
    saveLayout(l, storage);
    expect(loadLayout(1600, storage)).toEqual(l);

    store.set("eg.app2.layout.v2", JSON.stringify({ chat: 9999, chats: "x", resultsOpen: 3 }));
    expect(loadLayout(1600, storage)).toEqual({ ...initialLayout(1600), chat: 720 });
    store.set("eg.app2.layout.v2", "{not json");
    expect(loadLayout(1000, storage)).toEqual(initialLayout(1000));
    expect(loadLayout(1000, null)).toEqual(initialLayout(1000));
  });
});

describe("fitClosed", () => {
  const saved = { chats: 260, chat: 420, results: 320, chatsOpen: false, resultsOpen: true };
  it("drops the chat column, keeps the chats sidebar open and leaves the saved layout alone", () => {
    const l = fitClosed(saved, 1400);
    expect(l).toMatchObject({ chat: 0, chatsOpen: true, chats: 260, results: 320 });
    expect(saved).toMatchObject({ chat: 420, chatsOpen: false });
  });
  it("in a narrow window the panes shrink, then the results fold, and the sidebar stays", () => {
    expect(fitClosed(saved, 960)).toMatchObject({ chatsOpen: true, resultsOpen: true, results: 300 });
    expect(fitClosed(saved, 800)).toMatchObject({ chatsOpen: true, resultsOpen: false });
  });
});
