// The search column, as in the prototype: the question, the search under way, what went wrong, and what it found
// (a title, a line, the notes, the places with their satellite pictures). Everything comes from the job's events.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Concept, Health, Region, UserInfo } from "../api/client";
import { regionWords } from "../lib/catalog";
import { fmtHa, fmtMs, useCountdown } from "../lib/format";
import { placeImages } from "../lib/imagery";
import { capitalise, checkNote, count, nounOf, placeLine, placeTitle, plural, yearOf } from "../lib/words";
import type { Turn } from "../state/conversations";
import { draft } from "../state/conversations";
import { phaseText, type JobView } from "../state/events";
import type { Mark } from "../state/marks";
import { placeKey, type Place } from "../state/places";
import { Menu, Thumb, Wordmark } from "./Bits";

const MAX = 500; // characters per question (contract 4.3)
const MORE_K = 200; // the most places a search may ask for (contract 4.3)
const KINDS_SHOWN = 16; // kinds offered when a question names none the search knows (the search lists its main ones first)

interface Props {
  turn: Turn | null; // the search shown; null on the start screen
  view: JobView | null;
  places: Place[];
  regions: Region[];
  concepts: Concept[];
  health: Health | null;
  busy: boolean;
  marks: Record<string, Mark>;
  selectedId: string | null;
  past: string[]; // earlier questions, newest first
  badge?: ReactNode; // the mock backend's badge, in development only
  user: UserInfo | null; // who is signed in (null until the session is read)
  onSearch: (text: string, more?: boolean) => void;
  onShow: (text: string) => void; // an earlier search, as it was
  onSelect: (id: string) => void;
  onResume: () => void;
  onStop: () => void;
  onStartOver: () => void;
  onDownload: (kind: "csv" | "geojson") => void;
  onSignOut: () => void;
  onUsers: () => void; // admins: the accounts page
}

export default function SearchColumn(props: Props) {
  const { turn, view, places, health, busy } = props;
  const [text, setText] = useState(() => turn?.text ?? draft.get());
  const [seen, setSeen] = useState(turn?.client_msg_id);
  if (turn?.client_msg_id !== seen) {
    // another search is shown: the box holds its question
    setSeen(turn?.client_msg_id);
    if (turn) setText(turn.text);
  }
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => draft.set(text), [text]);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    // Grow with the question, up to five lines; again when a new width or the web font changes how it wraps.
    const fit = () => {
      el.style.height = "auto";
      el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
    };
    fit();
    let width = el.clientWidth;
    const resized = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fit();
    });
    resized.observe(el);
    void document.fonts.ready.then(fit);
    return () => resized.disconnect();
  }, [text]);

  const limited = turn?.send_error?.code === "rate_limited" ? turn : null;
  const wait = useCountdown(
    limited?.refused_at && limited.send_error?.retry_after_s
      ? limited.refused_at + limited.send_error.retry_after_s * 1000
      : null,
  );
  const ask = (t: string) => {
    const q = t.trim().slice(0, MAX);
    if (!q || busy || wait > 0) return;
    box.current?.blur();
    props.onSearch(q);
  };
  const fill = (t: string) => {
    setText(t);
    requestAnimationFrame(() => {
      box.current?.focus();
      box.current?.setSelectionRange(t.length, t.length);
    });
  };

  const running =
    !!turn && (turn.status === "sending" || ((turn.status === "queued" || turn.status === "running") && !turn.end));
  const down = health && (health.status === "down" || health.search !== "up");

  return (
    <aside className="column" aria-label="Search">
      <header className="brand">
        <a
          className="home"
          href="/app"
          aria-label="earthgrep, start over"
          onClick={(e) => {
            e.preventDefault();
            props.onStartOver();
          }}
        >
          <Wordmark />
        </a>
        <div className="brand-tools">
          {props.badge}
          <Menu title="Past searches and your account" label="Menu">
            {(close) => (
              <>
                {props.user && (
                  <p className="truncate px-3 pt-1 pb-2 text-[12px] text-muted">
                    Signed in as <span className="text-ink-2">{props.user.name}</span> ({props.user.email})
                  </p>
                )}
                {props.past.length > 0 && <p className="px-3 pt-1.5 pb-1 text-[12px] text-muted">Past searches</p>}
                <div className="max-h-72 overflow-y-auto">
                  {props.past.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => {
                        close();
                        props.onShow(q);
                      }}
                      className="block w-full truncate px-3 py-1.5 text-left text-[13px] text-ink hover:bg-raised"
                    >
                      {q}
                    </button>
                  ))}
                </div>
                {props.user?.role === "admin" && (
                  <button
                    type="button"
                    onClick={() => {
                      close();
                      props.onUsers();
                    }}
                    className="mt-1 w-full border-t border-line px-3 py-2 text-left text-[13px] text-ink-2 hover:bg-raised"
                  >
                    Manage accounts
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    close();
                    props.onSignOut();
                  }}
                  className="w-full border-t border-line px-3 py-2 text-left text-[13px] text-ink-2 hover:bg-raised"
                >
                  Sign out
                </button>
              </>
            )}
          </Menu>
        </div>
      </header>
      {down && (
        <p className="status-line" role="status">
          {health.search === "loading" ? "Search is starting up, try again in a few minutes." : "Search is offline."}
        </p>
      )}

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          ask(text);
        }}
      >
        <label className="sr-only" htmlFor="q">
          What are you looking for?
        </label>
        <textarea
          id="q"
          ref={box}
          rows={1}
          value={text}
          maxLength={MAX}
          autoComplete="off"
          spellCheck={false}
          placeholder="Search the planet"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              ask(text);
            }
          }}
        />
        <button className="send" type="submit" aria-label="Search" disabled={busy || wait > 0 || !text.trim()}>
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="M10 15.5V4.5M5 9.5l5-5 5 5" />
          </svg>
        </button>
      </form>
      {text.length >= MAX - 100 && (
        <p className="count-hint num">
          {text.length} of {MAX} characters
        </p>
      )}

      {!turn && <Start concepts={props.concepts} onSearch={ask} />}
      {turn && running && <Progress turn={turn} view={view} onStop={props.onStop} />}
      {turn && <Problem turn={turn} view={view} wait={wait} onResume={props.onResume} onFill={fill} />}
      {turn && view?.results && <Found {...props} turn={turn} view={view} places={places} />}

      <p className="attrib">
        The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).
        Imagery: Esri, Vantor, Earthstar Geographics, and the GIS User Community. Mapped places: © OpenStreetMap
        contributors (ODbL).
      </p>
    </aside>
  );
}

function Start({ concepts, onSearch }: { concepts: Concept[]; onSearch: (t: string) => void }) {
  const prompts = concepts.flatMap((c) => c.example_prompts.slice(0, 1)).slice(0, 6);
  return (
    <section className="start">
      {prompts.length > 0 && (
        <div className="chips" aria-label="Example searches">
          {prompts.map((p) => (
            <button key={p} type="button" className="chip" onClick={() => onSearch(p)}>
              {capitalise(p)}
            </button>
          ))}
        </div>
      )}
      <p className="about">
        Earthgrep finds places that look alike from space, anywhere in the contiguous US. It sees sites from about half
        a hectare up: farms, mines, airports, solar plants, not cars or single houses.
      </p>
    </section>
  );
}

/** Seconds since the job began, ticking while it runs. */
function useElapsed(since: string | undefined) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return since ? Math.max(0, Math.floor((now - Date.parse(since)) / 1000)) : 0;
}

function Progress({ turn, view, onStop }: { turn: Turn; view: JobView | null; onStop: () => void }) {
  const secs = useElapsed(turn.events[0]?.at);
  const steps = view?.tools ?? [];
  return (
    <div className="progress" role="status">
      <span className="spinner" aria-hidden="true" />
      <div className="progress-body">
        <p>
          Looking for “{turn.text}”… <span className="num">{secs} s</span>
        </p>
        <p className="hint">
          {turn.status === "sending" ? "Sending the question." : phaseText(view?.phase ?? null, view?.detail ?? null)}
        </p>
        {steps.length > 0 && <Steps steps={steps.slice(-5)} />}
        {secs >= 20 && (
          <p className="hint">
            It finds example places, looks at them and searches the whole area; that can take a minute or two.
          </p>
        )}
      </div>
      <button type="button" className="link" onClick={onStop}>
        Cancel
      </button>
    </div>
  );
}

function Steps({ steps }: { steps: { name: string; summary: string; ms?: number | null }[] }) {
  return (
    <ol className="steps">
      {steps.map((s, i) => (
        <li key={i} title={s.name}>
          <span>{s.summary}</span>
          <span className="ms num">{fmtMs(s.ms)}</span>
        </li>
      ))}
    </ol>
  );
}

/** Everything that keeps a search from its answer, with the one thing to do about it. */
function Problem(props: {
  turn: Turn;
  view: JobView | null;
  wait: number;
  onResume: () => void;
  onFill: (t: string) => void;
}) {
  const { turn, view, wait, onResume, onFill } = props;
  const refused = turn.send_error;
  const failed = view?.error;
  if (refused) {
    const title =
      refused.code === "rate_limited"
        ? "Too many searches right now."
        : refused.code === "search_unavailable"
          ? "Search is starting up."
          : "Earthgrep couldn't run that search.";
    return (
      <Box title={title} text={refused.message}>
        {refused.code !== "validation_error" &&
          (wait > 0 ? (
            <p className="hint num">You can search again in {wait} s.</p>
          ) : (
            <button type="button" className="ghost" onClick={onResume}>
              Try again
            </button>
          ))}
      </Box>
    );
  }
  if (failed) {
    const available = (failed.details?.available ?? []) as { id: string; label: string }[];
    if (failed.code === "concept_unknown")
      return (
        <Box
          title={failed.message}
          text={
            available.length > KINDS_SHOWN ? "Some of the kinds it can search for:" : "It can search for these so far:"
          }
        >
          {available.slice(0, KINDS_SHOWN).map((c) => (
            <button
              key={c.id}
              type="button"
              className="chip"
              onClick={() => onFill(`${plural(c.label.toLowerCase())} in `)}
            >
              {c.label}
            </button>
          ))}
        </Box>
      );
    if (failed.code === "region_unknown")
      return <Box title={failed.message} text="Earthgrep searches the contiguous US states only." />;
    return (
      <Box title={failed.message} text="The search stopped before it found anything.">
        <button type="button" className="ghost" onClick={onResume}>
          Try again
        </button>
      </Box>
    );
  }
  if (turn.end === "timeout")
    return (
      <Box waiting title="Still working…" text="This search is taking longer than ten minutes.">
        <button type="button" className="ghost" onClick={onResume}>
          Keep waiting
        </button>
      </Box>
    );
  if (turn.end === "stopped")
    return (
      <Box waiting title="Stopped waiting." text="The search may still finish.">
        <button type="button" className="ghost" onClick={onResume}>
          Keep waiting
        </button>
      </Box>
    );
  if (turn.end === "network")
    return (
      <Box title="Earthgrep can't be reached." text="Check the connection, then try again.">
        <button type="button" className="ghost" onClick={onResume}>
          Try again
        </button>
      </Box>
    );
  if (turn.end === "expired")
    return (
      <Box waiting title="This search has expired." text="Results are kept for 24 hours.">
        <button type="button" className="ghost" onClick={onResume}>
          Search again
        </button>
      </Box>
    );
  return null;
}

function Box({
  title,
  text,
  waiting = false,
  children,
}: {
  title: string;
  text: string;
  waiting?: boolean;
  children?: ReactNode;
}) {
  return (
    <div className={`problem ${waiting ? "waiting" : ""}`} role={waiting ? "status" : "alert"}>
      <p className="problem-title">{title}</p>
      <p className="problem-text">{text}</p>
      {children && <div className="actions">{children}</div>}
    </div>
  );
}

/** What the search found: the summary and the places. */
function Found(props: Props & { turn: Turn; view: JobView }) {
  const { turn, view, places, regions, marks, selectedId } = props;
  const results = view.results!;
  const noun = nounOf(view);
  const ids = results.stats?.regions ?? view.plan?.regions ?? [];
  const where = ids.length ? regionWords(regions, ids) : null;
  const year = yearOf(results.stats?.layer ?? view.plan?.layer);
  const kept = view.seeds.filter((s) => s.kept).length;
  const examples = kept || Number(places[0]?.site.properties.details?.examples) || 0;
  const title = noun ? `${capitalise(plural(noun))}${where ? ` in ${where}` : ""}` : capitalise(turn.text);
  const line =
    `The ${count(places.length, "place")} that look most like ${noun ? plural(noun) : "your question"}` +
    `${year ? ` in ${year} satellite data` : ""}, best first.` +
    (examples ? ` The search learned from ${count(examples, "example")}.` : "");
  const notes = [checkNote(places)].filter(Boolean) as string[];
  const k = turn.options?.k ?? view.plan?.k ?? places.length;
  const rows = useRef(new Map<string, HTMLLIElement>());
  useEffect(() => {
    if (selectedId) rows.current.get(selectedId)?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);

  return (
    <>
      <section className="summary">
        <h1 className="summary-title">{title}</h1>
        <p className="summary-line">{line}</p>
        {(notes.length > 0 || view.messages.length > 0) && (
          <div className="notes">
            {notes.map((n) => (
              <p key={n}>{n}</p>
            ))}
            {view.messages.map((m, i) =>
              m.format === "markdown" ? (
                <div key={i} className={m.role === "system" ? "system" : ""}>
                  {/* No raw HTML (no rehype-raw): agent text is never trusted markup (contract 4.4). */}
                  <Markdown
                    remarkPlugins={[remarkGfm]}
                    skipHtml
                    components={{
                      a: ({ href, children }) => (
                        <a href={href} target="_blank" rel="noopener noreferrer">
                          {children}
                        </a>
                      ),
                    }}
                  >
                    {m.text}
                  </Markdown>
                </div>
              ) : (
                <p key={i} className={m.role === "system" ? "system" : ""}>
                  {m.text}
                </p>
              ),
            )}
          </div>
        )}
        {(view.tools.length > 0 || view.seeds.length > 0) && <How view={view} />}
        <div className="summary-actions">
          <span>
            Download{" "}
            <button type="button" className="link" onClick={() => props.onDownload("csv")}>
              CSV
            </button>{" "}
            or{" "}
            <button type="button" className="link" onClick={() => props.onDownload("geojson")}>
              GeoJSON
            </button>
          </span>
        </div>
      </section>

      {places.length === 0 ? (
        <p className="empty">
          No similar places found{where ? ` in ${where}` : ""}. Try another state, or ask about a larger area.
        </p>
      ) : (
        <section className="group" aria-label="Places found">
          <div className="group-head">
            <h2>Most like {noun ? plural(noun) : "your question"} first</h2>
            <span className="count num">{count(places.length, "place")}</span>
          </div>
          <p className="hint">
            {places.some((p) => p.kind !== "found")
              ? "From the vector search. Names and labels from OpenStreetMap."
              : "From the vector search, best first."}
          </p>
          <ol className="items">
            {places.map((p) => {
              const mark = marks[placeKey(p)];
              return (
                <li
                  key={p.id}
                  ref={(el) => {
                    if (el) rows.current.set(p.id, el);
                    else rows.current.delete(p.id);
                  }}
                >
                  <button
                    type="button"
                    className={`item kind-${p.kind}${mark ? ` is-${mark}` : ""}${p.check.status === "rejected" ? " is-rejected" : ""}`}
                    aria-current={p.id === selectedId}
                    onClick={() => props.onSelect(p.id)}
                  >
                    <Thumb srcs={placeImages(p, 0.5, 160)} />
                    <span className="item-main">
                      <span className="item-title">{placeTitle(p, noun)}</span>
                      <span className="item-detail">{placeLine(p)}</span>
                    </span>
                    <span className="item-side">
                      <span className="num">{fmtHa(p.site.properties.area_m2)}</span>
                      {mark && <span className={`tag tag-${mark}`}>{mark === "right" ? "Yes" : "No"}</span>}
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
          {results.truncated && k < MORE_K && (
            <button
              type="button"
              className="ghost wide"
              disabled={props.busy}
              onClick={() => props.onSearch(turn.text, true)}
            >
              Show more places
            </button>
          )}
        </section>
      )}
    </>
  );
}

/** How the agent searched: its steps and the example places it learned from, with the pictures it looked at. */
function How({ view }: { view: JobView }) {
  const kept = view.seeds.filter((s) => s.kept);
  const aside = view.seeds.filter((s) => !s.kept);
  return (
    <details className="how">
      <summary>How it searched</summary>
      {view.tools.length > 0 && <Steps steps={view.tools} />}
      {view.seeds.length > 0 && (
        <ul className="examples">
          {[...kept, ...aside].map((s) => (
            <li key={s.id} className={s.kept ? "" : "set-aside"} title={s.reason ?? undefined}>
              <Thumb srcs={placeImages({ lat: s.lat, lon: s.lon, check: { chipId: s.chip_id ?? null } }, 0.5, 120)} />
              <span>
                {s.name ?? "Example place"}
                {!s.kept && s.reason ? `: set aside, ${s.reason.charAt(0).toLowerCase()}${s.reason.slice(1)}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
