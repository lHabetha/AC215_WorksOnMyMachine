// "/assessor": Earthgrep's assessor mode. A town assessor types an address and gets that property's spring 2023 and
// spring 2025 aerial photos side by side with what changed; or asks about an area and works through a ranked list.
// The address bar holds the state (route.ts). Wide screens: list, photos, facts and map side by side. Narrow ones:
// one pane at a time. docs/assessor/CONTRACT.md is the API this is written against.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { getSession, SessionExpired, signOut, type UserInfo } from "../api/client";
import { EARTH } from "../components/Bits";
import ModeSwitch from "../components/ModeSwitch";
import {
  getMeta,
  NO_FILTERS,
  putReview,
  type Card,
  type Filters,
  type Finding,
  type Meta,
  type Rect,
  type Review,
  type ReviewStatus,
} from "./api";
import AssessorMap from "./AssessorMap";
import Compare, { type CompareHandle, type Mode } from "./compare/Compare";
import { bboxOfRings } from "./compare/view";
import PrintSheet from "./PrintSheet";
import PropertyPanel, { ReviewBar, type Saving } from "./PropertyPanel";
import { listPath, parseList, propertyPath, ROOT } from "./route";
import SearchBox from "./SearchBox";
import { problemOf, useList, usePoints, useProperty, warmProperty, type Problem } from "./useData";
import WorkList, { HomePanel, ProblemNote } from "./WorkList";
import { ATTRIBUTION, count, flights, place, REVIEW_ORDER, TEXT, tone, verdict } from "./words";
import "./assessor.css";

const WIDE = "(min-width: 1000px)";
const typing = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));

function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const change = () => setOn(m.matches);
    m.addEventListener("change", change);
    return () => m.removeEventListener("change", change);
  }, [query]);
  return on;
}

/** A small choice kept in this browser (outlines on or off), or for this visit only (how to compare: the next
 * property opens the way the last one was looked at). Nothing personal, nothing surprising. */
function useKept<T extends string>(
  key: string,
  start: T,
  allowed: readonly T[],
  visitOnly = false,
): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const v = (visitOnly ? sessionStorage : localStorage).getItem(key) as T | null;
      return v && allowed.includes(v) ? v : start;
    } catch {
      return start;
    }
  });
  const keep = useCallback(
    (v: T) => {
      setValue(v);
      try {
        (visitOnly ? sessionStorage : localStorage).setItem(key, v);
      } catch {
        // private windows: the choice lasts until the page closes
      }
    },
    [key, visitOnly],
  );
  return [value, keep];
}

export default function AssessorPage() {
  const navigate = useNavigate();
  const { id = null } = useParams();
  const [params] = useSearchParams();
  const search = params.toString();
  const query = useMemo(() => parseList(new URLSearchParams(search)), [search]);
  const wide = useMedia(WIDE);

  // ---- the session: the same sign-in as the rest of the app ----
  const [user, setUser] = useState<UserInfo | null>(null);
  const [searchPath, setSearchPath] = useState("/app");
  const [expired, setExpired] = useState(false);
  const [off, setOff] = useState(false);
  const go = useRef(navigate);
  useEffect(() => {
    go.current = navigate;
  }, [navigate]);
  const toSignIn = useCallback(
    () => go.current("/try", { replace: true, state: { next: window.location.pathname + window.location.search } }),
    [],
  );
  // Asked once, when the mode opens. A session that ends later shows a line with a Sign in button instead of
  // throwing the assessor out of what they were doing.
  useEffect(() => {
    let live = true;
    getSession()
      .then((s) => {
        if (!live) return;
        if (!s.authenticated || s.user?.email_verified === false) return toSignIn();
        setUser(s.user ?? null);
        if (s.features?.harness === "v2") setSearchPath("/app2");
        // This server has no assessor release: say so, and make no further calls.
        if (s.features && s.features.assessor === false) setOff(true);
      })
      .catch((e: unknown) => live && e instanceof SessionExpired && toSignIn());
    return () => {
      live = false;
    };
  }, [toSignIn]);

  // ---- what the release holds ----
  const [metaState, setMetaState] = useState<{ meta: Meta | null; problem: Problem | null }>({
    meta: null,
    problem: null,
  });
  const [metaTry, setMetaTry] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    getMeta(ctl.signal)
      .then((meta) => !ctl.signal.aborted && setMetaState({ meta, problem: null }))
      .catch((e: unknown) => !ctl.signal.aborted && setMetaState({ meta: null, problem: problemOf(e) }));
    return () => ctl.abort();
  }, [metaTry]);
  const { meta } = metaState;
  const names = useMemo(() => flights(meta), [meta]);
  const years = useMemo<[string, string]>(() => [names.beforeYear, names.afterYear], [names]);

  const list = useList(query);
  const inForce: Filters | null = list ? list.filters : NO_FILTERS;
  const points = usePoints(metaState.problem ? null : inForce, metaTry);
  const prop = useProperty(id);
  // Opened from a list of one kind (pools): that finding comes first and is number 1, as the list's card said.
  const listKinds = list?.filters?.kinds;
  const property = useMemo(() => {
    const p = prop?.property ?? null;
    if (!p || !listKinds?.length || !p.findings?.length) return p;
    const hit = (f: Finding) => (listKinds.includes(f.kind) ? 0 : 1);
    return { ...p, findings: [...p.findings].sort((a, b) => hit(a) - hit(b)) };
  }, [prop?.property, listKinds]);

  const problems = [metaState.problem, list?.problem, prop?.problem];
  if (!expired && problems.includes("expired")) setExpired(true);

  // ---- reviews: shown at once, saved behind; a failed save goes back to what was there ----
  const [marks, setMarks] = useState<Record<string, Review | null>>({});
  const [saving, setSaving] = useState<{ id: string; state: Saving } | null>(null);
  const reviewOf = useCallback((c: Pick<Card, "id" | "review">) => (c.id in marks ? marks[c.id] : c.review), [marks]);
  const review = property ? reviewOf(property) : null;
  const mark = useCallback(
    (target: string, was: Review | null, status: ReviewStatus | null, note: string) => {
      const now: Review | null = status
        ? { status, note, by: was?.by ?? user?.name ?? "", at: new Date().toISOString() }
        : null;
      setMarks((m) => ({ ...m, [target]: now }));
      setSaving({ id: target, state: "saving" });
      putReview(target, status, note)
        .then((saved) => {
          setMarks((m) => ({ ...m, [target]: status ? (saved ?? now) : null }));
          setSaving({ id: target, state: "idle" });
        })
        .catch((e: unknown) => {
          setMarks((m) => ({ ...m, [target]: was }));
          setSaving({ id: target, state: "failed" });
          if (e instanceof SessionExpired) setExpired(true);
        });
    },
    [user],
  );

  // ---- the open property: which picture, how to compare ----
  // A wide window opens with the two photos side by side, so a change is seen at once, before and after; a
  // phone opens with the divider, which runs through the finding. The assessor's own choice then stays.
  const [mode, setMode] = useKept<Mode>("eg.assessor.mode", wide ? "side" : "slider", ["slider", "side", "flip"], true);
  const [outlines, setOutlines] = useKept<"on" | "off">("eg.assessor.outlines", "on", ["on", "off"]);
  const [shown, setShown] = useState<{ id: string; view: number; startAt: Rect | null } | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [pane, setPane] = useState<"list" | "map">("list");
  const compare = useRef<CompareHandle>(null);
  const note = useRef<HTMLTextAreaElement>(null);

  const views = property?.views ?? [];
  const firstView = property?.findings?.[0]?.view ?? views[0]?.view ?? 0;
  const viewNo = shown && shown.id === id ? shown.view : firstView;
  const photo = views.find((v) => v.view === viewNo) ?? views[0] ?? null;
  // A property with findings opens on them: all the outlines in this picture, with ground around them (the
  // whole property is one click away). Without an outline the card's `focus` is the place to look.
  const openAt = useMemo(() => {
    if (!property || !photo) return null;
    const rings = (property.findings ?? []).filter((f) => f.view === photo.view && f.shape && f.shape.length >= 3);
    if (rings.length) return bboxOfRings(rings.map((f) => f.shape!));
    const first = property.findings?.[0];
    return first && first.view === photo.view && property.focus ? property.focus : null;
  }, [property, photo]);
  const startAt = (shown && shown.id === id ? shown.startAt : null) ?? openAt;
  // A property without photos (not checked yet): the map takes the photos' place, with both flights to switch.
  const mapOnly = !!id && !!property && !photo;
  const unchecked = !!property && tone(property.status) === "unchecked";
  // The small map beside a property: on where the window is tall enough for the facts and the map together.
  const [locator, setLocator] = useState(() => window.innerHeight >= 960);
  // The numbers on the photo are the numbers in the list of findings.
  const numbered = useMemo(() => {
    const all = property?.findings ?? [];
    return all.map((f) => (f.view === photo?.view ? f : { ...f, shape: null }));
  }, [property, photo]);

  const look = useCallback(
    (f: Finding) => {
      const rect = f.shape ? bboxOfRings([f.shape]) : null;
      if (!rect || !id) return;
      if (f.view !== photo?.view) setShown({ id, view: f.view, startAt: rect });
      else compare.current?.lookAt(rect);
    },
    [id, photo],
  );

  // ---- moving through the list ----
  const items = useMemo(() => list?.items ?? [], [list?.items]);
  const index = id ? items.findIndex((c) => c.id === id) : -1;
  const wantNext = useRef(false);
  const open = useCallback(
    (to: string, replace = false) => navigate(propertyPath(to, query), { replace }),
    [navigate, query],
  );
  const next = useCallback(() => {
    if (!list) return;
    if (index + 1 < items.length) open(items[index + 1].id, !!id);
    else if (list.next !== null) {
      wantNext.current = true;
      list.loadMore();
    }
  }, [list, index, items, open, id]);
  const previous = useCallback(() => {
    if (index > 0) open(items[index - 1].id, true);
  }, [index, items, open]);
  useEffect(() => {
    if (!wantNext.current || index + 1 >= items.length) return;
    wantNext.current = false;
    open(items[index + 1].id, !!id);
  }, [items, index, open, id]);
  useEffect(() => {
    const ahead = items[index + 1];
    if (id && ahead) warmProperty(ahead.id);
  }, [items, index, id]);
  const close = useCallback(() => navigate(listPath(query)), [navigate, query]);

  // ---- keys ----
  const keys = useRef<(e: KeyboardEvent) => void>(() => undefined);
  useEffect(() => {
    keys.current = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape" && !typing(e.target) && id) return close();
      if (typing(e.target)) return;
      const k = e.key.toLowerCase();
      if (k === "/") {
        e.preventDefault();
        document.querySelector<HTMLInputElement>(".asr .sb input")?.focus();
      } else if (k === "j") next();
      else if (k === "k") previous();
      else if (k === "o") setOutlines(outlines === "on" ? "off" : "on");
      else if (k === "m" && id && wide && !mapOnly) setLocator((on) => !on);
      else if (id && property && ["1", "2", "3"].includes(k)) {
        const status = REVIEW_ORDER[Number(k) - 1];
        // Nothing was found on a property that was not checked: there is nothing to confirm or dismiss.
        if (unchecked && status !== "follow_up") return;
        mark(id, review, review?.status === status ? null : status, review?.note ?? "");
      } else if (k === "n" && review) {
        e.preventDefault();
        note.current?.focus();
      }
    };
  });
  useEffect(() => {
    const on = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  // A property that opens takes the keyboard's place when the control that opened it is gone from view (the list
  // row on a phone) or nothing had it: the next Tab starts at the property, and a screen reader says its address.
  useEffect(() => {
    if (!id || !property) return;
    const had = document.activeElement as HTMLElement | null;
    if (had && had !== document.body && had.offsetParent !== null) return;
    document.querySelector<HTMLElement>(".asr .facts-head h1")?.focus({ preventScroll: true });
  }, [id, property]);

  useEffect(() => {
    document.title = property && id ? `${property.address} · Earthgrep Assessor` : "Earthgrep Assessor";
    return () => {
      document.title = "Earthgrep";
    };
  }, [property, id]);

  const view = id ? "property" : list ? "list" : "home";
  const boxText =
    query.kind === "question" ? query.q : id && view === "property" && !list ? (property?.address ?? "") : "";
  const position = index >= 0 && list ? `${count(index + 1)} of ${count(list.total)}` : null;
  const problemHere = prop?.problem && prop.problem !== "expired" ? prop.problem : null;

  return (
    <div
      className="asr"
      data-view={view}
      data-list={list ? "yes" : "no"}
      data-pane={pane}
      data-photos={mapOnly ? "no" : undefined}
      data-locator={locator ? "on" : "off"}
    >
      <header className="top">
        <Link to={ROOT} className="brand" aria-label="Earthgrep Assessor, first view">
          <svg viewBox="34 36 344 152" aria-hidden="true">
            <polyline points="84,77 48,121 84,165" />
            <path d={EARTH} />
            <polyline points="281,77 313,121 281,165" />
            <rect x="321" y="173" width="53" height="13" />
          </svg>
          <span>{TEXT.product}</span>
        </Link>
        <SearchBox
          shown={boxText}
          autoFocus={view === "home" && wide}
          onOpen={(s) => navigate(propertyPath(s.id))}
          onAsk={(q) => {
            setPane("list");
            navigate(listPath({ kind: "question", q }));
          }}
          onProblem={(e) => e instanceof SessionExpired && setExpired(true)}
        />
        <div className="top-end">
          <ModeSwitch mode="assessor" searchPath={searchPath} />
          <button
            type="button"
            className="link"
            title={user?.email}
            onClick={() =>
              signOut()
                .catch(() => undefined)
                .finally(() => navigate("/try"))
            }
          >
            Sign out
          </button>
        </div>
      </header>

      {expired && (
        <div className="banner" role="alert">
          {TEXT.expired}
          <button type="button" className="btn" onClick={toSignIn}>
            {TEXT.signIn}
          </button>
        </div>
      )}

      {off ? (
        <main className="wall">
          <div className="problem" role="alert">
            <p>{TEXT.notHere}</p>
            <Link className="btn" to={searchPath}>
              Go to Search
            </Link>
          </div>
        </main>
      ) : metaState.problem && metaState.problem !== "expired" ? (
        <main className="wall">
          <ProblemNote problem={metaState.problem} onRetry={() => setMetaTry((n) => n + 1)} />
        </main>
      ) : (
        <div className="body">
          <aside className="col-list" aria-label={list ? "Work list" : "Start"}>
            {list ? (
              <WorkList
                list={list}
                query={query}
                meta={meta}
                years={years}
                selected={id}
                hovered={hovered}
                reviewOf={reviewOf}
                onFilters={(filters) => navigate(listPath({ kind: "filters", filters }))}
                onHover={setHovered}
              />
            ) : meta ? (
              <HomePanel
                meta={meta}
                flightsLine={`Aerial photos from ${names.before.toLowerCase()} and ${names.after.toLowerCase()}, compared for each property.`}
              />
            ) : (
              <p className="quiet" role="status">
                Loading
              </p>
            )}
          </aside>

          {id && !mapOnly && (
            <main className="col-compare" aria-label="Photos">
              {photo && property ? (
                <Compare
                  key={`${property.id}/${photo.view}`}
                  ref={compare}
                  photo={photo}
                  findings={numbered}
                  names={names}
                  mode={mode}
                  onMode={setMode}
                  outlines={outlines === "on"}
                  onOutlines={(on) => setOutlines(on ? "on" : "off")}
                  active={active}
                  startAt={startAt}
                  gaps={tone(property.status) === "unchecked"}
                  views={views}
                  onView={(v) => setShown({ id, view: v, startAt: null })}
                />
              ) : (
                <div className="cmp cmp-empty">
                  <div className="cmp-tools" />
                  <div className="cmp-stage">
                    {problemHere && <ProblemNote problem={problemHere} onRetry={prop?.retry} />}
                  </div>
                </div>
              )}
            </main>
          )}

          {id && (
            <aside className="col-facts" aria-label="Property">
              <div className="facts-nav">
                <button type="button" className="btn small back" onClick={close}>
                  {list ? "List" : "Close"}
                </button>
                {list && (
                  <>
                    <button
                      type="button"
                      className="btn small"
                      onClick={previous}
                      disabled={index <= 0}
                      title="Previous (K)"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      className="btn small"
                      onClick={next}
                      disabled={index < 0 ? items.length === 0 : index + 1 >= items.length && list.next === null}
                      title="Next (J)"
                    >
                      Next
                    </button>
                    {position && <span className="facts-pos">{position}</span>}
                  </>
                )}
                {!mapOnly && (
                  <button
                    type="button"
                    className="btn small end locator-toggle"
                    aria-pressed={locator}
                    title="Small map (M)"
                    onClick={() => setLocator((on) => !on)}
                  >
                    Map
                  </button>
                )}
                <button
                  type="button"
                  className={mapOnly ? "btn small end" : "btn small"}
                  onClick={() => window.print()}
                  disabled={!property}
                >
                  {TEXT.print}
                </button>
              </div>
              {property ? (
                <>
                  <PropertyPanel
                    p={property}
                    meta={meta}
                    view={photo?.view ?? 0}
                    active={active}
                    onActive={setActive}
                    onLook={look}
                    mapOnly={mapOnly}
                  />
                  <ReviewBar
                    key={property.id}
                    only={unchecked ? "follow_up" : undefined}
                    review={review}
                    saving={saving?.id === property.id ? saving.state : "idle"}
                    onReview={(status, text) => mark(property.id, review, status, text)}
                    noteRef={note}
                  />
                </>
              ) : problemHere ? (
                <div className="facts-body">
                  {!photo && wide ? null : <ProblemNote problem={problemHere} onRetry={prop?.retry} />}
                </div>
              ) : (
                <div className="facts-body" aria-busy="true">
                  {/* Opened from the list: what the list already knows shows at once. */}
                  {items[index] && (
                    <>
                      <header className="facts-head">
                        <h1 tabIndex={-1}>{items[index].address}</h1>
                        <p className="facts-place">{place(items[index])}</p>
                      </header>
                      <section className="verdict" aria-label="Result">
                        <p className="verdict-text">{verdict(items[index])}</p>
                      </section>
                    </>
                  )}
                  <p className="quiet" role="status">
                    Loading
                  </p>
                </div>
              )}
            </aside>
          )}

          <section className="col-map" aria-label="Map">
            <AssessorMap
              meta={meta}
              points={points}
              property={id ? property : null}
              selected={id}
              hovered={hovered}
              small={!!id && wide && !mapOnly}
              names={names}
              onOpen={(to) => open(to)}
              onHover={setHovered}
            />
          </section>

          {!id && (
            <nav className="tabs" aria-label="Panes">
              <button type="button" aria-pressed={pane === "list"} onClick={() => setPane("list")}>
                {list ? "List" : "Start"}
              </button>
              <button type="button" aria-pressed={pane === "map"} onClick={() => setPane("map")}>
                Map
              </button>
            </nav>
          )}
        </div>
      )}

      <footer className="credit">
        <span>Photos and parcels: </span>
        {meta?.attribution || ATTRIBUTION}
      </footer>

      {property && id && <PrintSheet p={property} meta={meta} view={photo?.view ?? 0} review={review} names={names} />}
    </div>
  );
}
