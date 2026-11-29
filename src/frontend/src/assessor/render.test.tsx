// What the screens say, checked on their HTML (no browser): semantics a keyboard or screen reader needs, and the
// rules about words ("No visible change" for status none only; uncertain results marked, not hidden).
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { cardOf, listOf, metaOf, world } from "../mocks/assessor/data";
import { NO_FILTERS, type Property } from "./api";
import PrintSheet from "./PrintSheet";
import PropertyPanel, { ReviewBar } from "./PropertyPanel";
import SearchBox from "./SearchBox";
import type { ListState } from "./useData";
import WorkList, { HomePanel, ProblemNote } from "./WorkList";
import { ATTRIBUTION, ON_SITE } from "./words";

const w = world();
const meta = metaOf(w);
const names = { before: "Spring 2023", after: "Spring 2025" };
const byStatus = (status: string) => w.samples.find((s) => s.property.status === status)!.property;
const html = (node: React.ReactNode) => renderToStaticMarkup(<MemoryRouter>{node}</MemoryRouter>);
const noop = () => undefined;

function panel(p: Property) {
  return html(<PropertyPanel p={p} meta={meta} view={0} active={null} onActive={noop} onLook={noop} />);
}
function listState(over: Partial<ListState> = {}): ListState {
  const l = listOf(w, NO_FILTERS, {}, 0, 50);
  const coverage = l.coverage ?? null;
  return {
    key: "?all=1",
    problem: null,
    words: null,
    understood: true,
    filters: NO_FILTERS,
    total: l.total,
    likely: l.likely,
    coverage,
    items: l.items,
    next: l.next_offset,
    more: "idle",
    loading: false,
    loadMore: noop,
    retry: noop,
    ...over,
  };
}
const list = (state: ListState) =>
  html(
    <WorkList
      list={state}
      query={{ kind: "filters", filters: NO_FILTERS }}
      meta={meta}
      years={["2023", "2025"]}
      selected={null}
      hovered={null}
      reviewOf={(c) => c.review}
      onFilters={noop}
      onHover={noop}
    />,
  );

describe("the one input", () => {
  it("is a combobox with a label and a list it controls", () => {
    const h = html(<SearchBox shown="" onOpen={noop} onAsk={noop} />);
    expect(h).toContain('role="combobox"');
    expect(h).toContain('aria-autocomplete="list"');
    expect(h).toContain('aria-expanded="false"');
    expect(h).toMatch(/aria-controls="([^"]+)"[\s\S]*<ul id="\1"[^>]*role="listbox"/);
    expect(h).toMatch(/<label[^>]*>Address or question<\/label>/);
    expect(h).toContain('role="search"');
  });
});

describe("one property", () => {
  it("a change: the sentence, how sure, the finding, the record with its year, the on-site line", () => {
    const p = w.samples.find((s) => s.property.kinds.includes("pool") && s.property.status === "changed")!.property;
    const h = panel(p);
    expect(h).toContain(p.summary);
    expect(h).toContain("Change found · High confidence");
    expect(h).toContain("Look here");
    expect(h).toMatch(/Town record <span>fiscal year 20\d\d<\/span>/);
    expect(h).toContain(ON_SITE);
    expect(h).not.toMatch(/no visible change/i);
  });
  it("no change: said plainly, with how sure, and nothing else", () => {
    const h = panel(byStatus("none"));
    expect(h).toContain("No visible change.");
    expect(h).toContain("High confidence");
    expect(h).not.toContain("Change found");
    expect(h).not.toContain(ON_SITE);
    expect(h).not.toContain("Look here");
  });
  it("uncertain: marked as uncertain", () => {
    const h = panel(byStatus("unsure"));
    expect(h).toContain("Uncertain");
    expect(h).toContain("The tool is not sure");
    expect(h).not.toMatch(/no visible change/i);
  });
  it("not checked: never No visible change, even if the API's sentence says so; no confidence", () => {
    const p = { ...byStatus("not_checked"), summary: "No visible change." };
    const h = panel(p);
    expect(h).not.toMatch(/no visible change/i);
    expect(h).toContain("Not checked");
    expect(h).not.toContain("confidence");
    expect(h).toContain("no values for this parcel"); // its record is empty in the sample
  });
  it("shows a kind it has never heard of by its label, and copes with missing lists", () => {
    const p = w.samples.find((s) => s.property.kinds.includes("seawall"))!.property;
    expect(panel(p)).toContain("Seawall");
    const bare = { ...p, findings: undefined, views: undefined } as unknown as Property;
    expect(() => panel(bare)).not.toThrow();
  });
  it("sums of several records say so", () => {
    const p = w.samples.find((s) => s.property.record.records > 1)!.property;
    expect(panel(p)).toContain(`Sums of ${p.record.records} records`);
  });
  it("the three marks are toggle buttons; the note comes with a mark", () => {
    const none = html(<ReviewBar review={null} saving="idle" onReview={noop} />);
    expect(none.match(/aria-pressed="false"/g)).toHaveLength(3);
    expect(none).toContain("Not reviewed");
    expect(none).not.toContain("<textarea");
    const done = html(
      <ReviewBar
        review={{ status: "follow_up", note: "Call the owner's builder", by: "Dev", at: "2026-11-28T10:00:00Z" }}
        saving="idle"
        onReview={noop}
      />,
    );
    expect(done).toMatch(/aria-pressed="true"[^>]*>Follow up/);
    expect(done).toContain("<textarea");
    expect(done).toContain("Follow up, by Dev, Nov 28, 2026");
    expect(html(<ReviewBar review={null} saving="failed" onReview={noop} />)).toContain("Not saved");
  });
  it("on paper: address, both photos, findings, record, credit and the on-site line", () => {
    const p = byStatus("changed");
    const h = html(<PrintSheet p={p} meta={meta} view={p.views[0].view} review={null} names={names} />);
    expect(h).toContain(p.address);
    expect(h).toContain(p.views[0].before_url.replace(/&/g, "&amp;"));
    expect(h).toContain(p.views[0].after_url.replace(/&/g, "&amp;"));
    expect(h).toContain("Spring 2023");
    expect(h).toContain("Spring 2025");
    expect(h).toContain("Town record");
    expect(h).toContain(ATTRIBUTION);
    expect(h).toContain(ON_SITE);
    expect(h).toContain("Not reviewed");
  });
});

describe("the work list", () => {
  it("lists every result, the uncertain ones under their own heading and marked", () => {
    const state = listState();
    const h = list(state);
    expect(h.match(/class="row"/g)).toHaveLength(state.items.length);
    expect(h).toMatch(/Uncertain <span>\d+<\/span>/);
    const unsure = state.items.filter((c) => c.status === "unsure").length;
    expect(h.match(/data-tone="unsure">Uncertain</g)).toHaveLength(unsure);
    expect(h).toContain(`${state.total} properties: ${state.likely} likely, ${unsure} uncertain`);
    expect(h).toContain("Export CSV");
    expect(h).toContain('href="/api/v1/assessor/changes.csv"');
    expect(h).toContain('aria-label="Place"');
  });
  it("links each row to its property, keeping the list", () => {
    const state = listState();
    expect(list(state)).toContain(`href="/assessor/p/${state.items[0].id}?all=1"`);
  });
  it("shows a review mark on the row", () => {
    const state = listState();
    const first = state.items[0];
    const items = [
      { ...first, review: { status: "confirmed" as const, note: "", by: "Dev", at: "" } },
      ...state.items.slice(1),
    ];
    expect(list({ ...state, items })).toContain('data-review="confirmed">Confirmed<');
  });
  it("nothing found, loading, and trouble each say so in a few words", () => {
    const none = { total: 0, likely: 0, items: [], next: null };
    expect(list(listState({ ...none, coverage: null }))).toContain("Nothing found");
    // an area the comparison has not reached, or only partly, is never "nothing found"
    const part = list(listState({ ...none, coverage: { checked: 7576, parcels: 26873 } }));
    expect(part).toContain("None among the 7,576 properties checked so far");
    expect(part).not.toContain("Nothing found");
    const unreached = list(listState({ ...none, coverage: { checked: 0, parcels: 7571 } }));
    expect(unreached).toContain("has not been checked yet");
    expect(unreached).toContain("Every address can be looked up");
    expect(unreached).not.toContain("Nothing found");
    // only new building outlines were checked there: pools have not been looked for, which is not "none"
    const spot = { checked: 0, spot_checked: 46, parcels: 7571 };
    const chatham = { ...NO_FILTERS, town_id: meta.towns[0].id };
    const pools = list(listState({ ...none, coverage: spot, filters: { ...chatham, kinds: ["pool"] } }));
    expect(pools).toContain(`Pools have not been looked for in ${meta.towns[0].name} yet`);
    expect(pools).toContain("Only new building outlines checked so far");
    expect(pools).not.toMatch(/None among|Nothing found|not been checked/);
    const all = list(listState({ ...none, coverage: spot, filters: chatham }));
    expect(all).toContain(`No new buildings found in ${meta.towns[0].name} so far`);
    expect(all).toContain("Pools, decks and other changes have not been looked for yet");
    expect(list(listState({ coverage: spot, filters: chatham }))).toContain(
      "Only new building outlines checked so far",
    );
    expect(list(listState({ coverage: { checked: 7576, spot_checked: 300, parcels: 26873 } }))).toContain(
      "7,576 of 26,873 properties checked so far",
    );
    expect(list(listState({ loading: true, items: [] }))).toContain("Searching");
    const off = list(listState({ problem: "offline", items: [], total: 0 }));
    expect(off).toContain("Cannot reach Earthgrep");
    expect(off).toContain("Try again");
    expect(list(listState({ understood: false }))).toContain("Could not read the question");
  });
  it("a card with unknown values does not break a row", () => {
    const odd = {
      ...cardOf(byStatus("changed"), {}),
      status: "weird",
      kinds: ["x_y"],
      area_sqft: null,
      focus: null,
      village: null,
      confidence_label: "",
    };
    expect(() => list(listState({ items: [odd], total: 1, likely: 0 }))).not.toThrow();
  });
});

describe("a property the comparison has not reached (the API's answer without photos)", () => {
  const base = byStatus("changed");
  const bare: Property = {
    ...base,
    status: "not_checked",
    summary: "Not checked yet.",
    confidence: 0,
    confidence_label: "Low",
    kinds: [],
    area_sqft: null,
    before_url: "",
    after_url: "",
    focus: null,
    views: [],
    findings: [],
    area_lot_sqft: 278_645_842,
    record: {
      ...base.record,
      use: "United States Government",
      year_built: null,
      bld_area: 0,
      res_area: 0,
      stories: null,
      style: null,
      units: 0,
      bldg_val: 0,
      other_val: 0,
      land_val: 17_001_400,
      total_val: 17_001_400,
    },
  };
  it("says so, points at the map, and never says there is no change", () => {
    const h = html(<PropertyPanel p={bare} meta={meta} view={0} active={null} onActive={noop} onLook={noop} mapOnly />);
    expect(h).toContain("Not checked yet.");
    expect(h).toContain("switch between 2023 and 2025");
    expect(h).not.toMatch(/no visible change/i);
    expect(h).not.toContain("confidence");
    expect(h).toContain("6,397 acres");
  });
  it("leaves out what the record does not describe, and keeps the money, $0 included", () => {
    const h = html(<PropertyPanel p={bare} meta={meta} view={0} active={null} onActive={noop} onLook={noop} />);
    for (const gone of ["Year built", "Building area", "Living area", "Stories", "Style", "Units"])
      expect(h).not.toContain(`<dt>${gone}</dt>`);
    expect(h).toContain("<dt>Use</dt>");
    expect(h).toMatch(/<dt>Other structures<\/dt><dd>\$0<\/dd>/);
    expect(h).toMatch(/<dt>Total<\/dt><dd>\$17,001,400<\/dd>/);
  });
  it("offers only Follow up: there is nothing to confirm or dismiss", () => {
    const h = html(<ReviewBar review={null} saving="idle" onReview={noop} only="follow_up" />);
    expect(h).toContain("Follow up");
    expect(h).not.toContain("Confirmed");
    expect(h).not.toContain("Not a change");
  });
});

describe("how a property was checked", () => {
  const p = byStatus("changed");
  const with_ = (method: string, status = p.status, whole = true) =>
    panel({ ...p, status, checked: { ...p.checked, method, whole } });
  it("is one quiet line, and stands out when only a part was checked", () => {
    expect(with_("Claude first look, then a close-up check")).toContain(
      '<p class="verdict-how">Checked: Claude first look, then a close-up check.</p>',
    );
    // the API's flag decides, not the wording
    expect(with_("Only new building outlines were checked here, not the whole property")).not.toContain("data-partial");
    expect(with_("Only new building outlines were checked here, not the whole property", p.status, false)).toContain(
      '<p class="verdict-how" data-partial="true">Only new building outlines were checked here, not the whole property.</p>',
    );
  });
  it("is not shown for a property that was not checked", () => {
    expect(with_("not checked", "not_checked")).not.toContain("verdict-how");
    expect(with_("anything", "not_checked")).not.toContain("verdict-how");
  });
});

describe("first view and trouble", () => {
  it("offers the towns and the kinds of change from the release, with counts", () => {
    const h = html(
      <HomePanel
        meta={meta}
        flightsLine="Aerial photos from spring 2023 and spring 2025, compared for each property."
      />,
    );
    expect(h).toContain("Barnstable");
    expect(h).toContain('href="/assessor?town=20"');
    expect(h).toContain('href="/assessor?kinds=pool"');
    expect(h).toContain("spring 2023 and spring 2025");
  });
  it("says which towns the comparison has not reached, and offers no empty lists", () => {
    const real = {
      ...meta,
      towns: meta.towns.map((t) => ({ ...t, checked: 0, spot_checked: 0, changed: 0, unsure: 0 })),
      kinds: meta.kinds.map((k) => ({ ...k, count: 0 })),
    };
    const h = html(<HomePanel meta={real} flightsLine="" />);
    expect(h).toContain("Not checked yet");
    expect(h).toContain("The comparison has not run yet");
    expect(h).not.toContain("0 likely");
    expect(h).not.toContain("href=");
    expect(h).not.toContain("Kinds of change");
  });
  it("a town with only spot checks shows its changes, says so, and is a link", () => {
    const real = {
      ...meta,
      towns: meta.towns.map((t, i) => (i ? { ...t, checked: 0, spot_checked: 46, changed: 3, unsure: 1 } : t)),
    };
    const h = html(<HomePanel meta={real} flightsLine="" />);
    expect(h).toMatch(
      /href="\/assessor\?town=\d+"[^>]*><span>[^<]+<\/span><span class="n">3 likely, 1 uncertain<span class="way-spot">New buildings only/,
    );
    expect(h).not.toContain("Not checked yet");
  });
  it("names each kind of trouble; a missing release and an ended session have no dead Retry", () => {
    expect(html(<ProblemNote problem="norelease" onRetry={noop} />)).toContain("not loaded yet");
    expect(html(<ProblemNote problem="expired" onRetry={noop} />)).not.toContain("Try again");
    expect(html(<ProblemNote problem="notfound" onRetry={noop} />)).toContain("not in the comparison");
    expect(html(<ProblemNote problem="failed" onRetry={noop} />)).toContain("Try again");
  });
});
