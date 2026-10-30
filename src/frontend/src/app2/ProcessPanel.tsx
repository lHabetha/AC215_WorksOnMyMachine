// The live process panel of an agent turn (03-long-version "The app"): the model's thinking as it streams, every tool
// call as one line with its full input and output one click away, the examples and checked chips with their scores,
// each search round, the cost, and a status word every ~3 s. When the turn ends it folds into one line ("Worked
// 1 min 12 s · 18 steps · 100 checked · $0.21") that opens again on a click.
import { useEffect, useState } from "react";
import { getStep, type Step } from "../api/client";
import { phaseOfTool, STATUS_EVERY_MS, statusWords } from "../lib/statusWords";
import {
  imageLine,
  isCoarse,
  PROCESS_WORDS,
  processLine,
  TIER_WORDS,
  TOOL_WORDS,
  usd,
  VIEWER_WORDS,
} from "../lib/words";
import ChipViewer from "./ChipViewer";
import { imageOf } from "./imageOf";
import { signed } from "./results";
import { useCostShown, useFeatures } from "./features";
import { elapsedS, type ProcessItem, type ToolItem, type TurnView } from "./turn";

const CHIPS_SHOWN = 28; // checked chips drawn per tool call; the rest are counted

export default function ProcessPanel({ view }: { view: TurnView }) {
  const features = useFeatures();
  const showCost = useCostShown();
  const [open, setOpen] = useState<boolean | null>(null); // null: follow the turn (open while it runs)
  const shown = open ?? view.running;
  const cost = showCost && view.cost ? view.cost.message_usd : null;
  const line = processLine({
    seconds: elapsedS(view),
    steps: view.steps,
    checked: view.checked,
    usd: cost,
    ended: view.phase,
  });
  if (!view.items.length && !view.running) return null;
  return (
    <section className={`process ${shown ? "open" : "folded"}`} aria-label="Process">
      {!view.running && (
        <button type="button" className="process-line" aria-expanded={shown} onClick={() => setOpen(!shown)}>
          <span>{line}</span>
          <span className="chev" aria-hidden="true" />
        </button>
      )}
      {shown && (
        <div className="process-body">
          {view.items.map((it) => (
            <Item key={it.key} item={it} detail={features.process_detail === "full"} />
          ))}
          {view.running && <Status tool={view.runningTool} />}
          {view.running && cost !== null && (
            <p className="process-cost num">{PROCESS_WORDS.cost(usd(cost), usd(view.cost!.budget_usd))}</p>
          )}
        </div>
      )}
    </section>
  );
}

function Item({ item, detail }: { item: ProcessItem; detail: boolean }) {
  if (item.kind === "thinking") return <p className="think">{item.text.trim()}</p>;
  return <Tool item={item} detail={detail} />;
}

function Tool({ item, detail }: { item: ToolItem; detail: boolean }) {
  const [open, setOpen] = useState(false);
  const running = !item.end;
  const bad = item.end && ["error", "refused", "not_possible", "cannot"].includes(item.end.status);
  const name = TOOL_WORDS[item.tool] ?? item.tool;
  const summary = item.end?.summary ?? PROCESS_WORDS.running;
  return (
    <div className={`tool ${running ? "running" : ""} ${bad ? "bad" : ""}`}>
      <button type="button" className="tool-line" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="dot" aria-hidden="true" />
        <span className="tool-name">{name}</span>
        <span className="tool-sum">{summary}</span>
        {item.end?.ms != null && <span className="tool-ms num">{(item.end.ms / 1000).toFixed(1)} s</span>}
      </button>
      {item.examples && (
        <p className="tool-note">{PROCESS_WORDS.examples(item.examples.accepted, item.examples.areas)}</p>
      )}
      {item.rounds.map((r) => (
        <p key={r.round_id} className="tool-note">
          {PROCESS_WORDS.round(r.n, r.type, r.results.length)}
        </p>
      ))}
      {item.checks.length > 0 && <Chips checks={item.checks} />}
      {open && <Detail item={item} full={detail} />}
    </div>
  );
}

/** The grid of checked chips, each with its label as a coloured edge and its score. */
function Chips({ checks }: { checks: ToolItem["checks"] }) {
  const [open, setOpen] = useState<number | null>(null); // the chip shown large
  const shown = checks.slice(0, CHIPS_SHOWN);
  return (
    <div className="chips">
      {shown.map((c, i) => {
        const img = imageOf(c);
        const line = imageLine(img.source, img.gsd);
        return (
          <button
            key={c.place_id}
            type="button"
            className={`chip t-${c.label}${isCoarse(img.gsd) ? " coarse" : ""}`}
            title={[`${TIER_WORDS[c.label]}: ${c.reason ?? ""}`, line].filter(Boolean).join("\n")}
            aria-label={VIEWER_WORDS.open(TIER_WORDS[c.label], signed(c.score), line)}
            onClick={() => setOpen(i)}
          >
            {/* The same URL as the large view: the bytes Haiku was sent. */}
            {c.chip_url ? <img src={c.chip_url} alt="" loading="lazy" decoding="async" /> : <span className="no-img" />}
            <span className="chip-score num">{signed(c.score)}</span>
            {isCoarse(img.gsd) && <span className="chip-gsd num">{imageLine(null, img.gsd)}</span>}
          </button>
        );
      })}
      {checks.length > shown.length && (
        <button type="button" className="chips-more" onClick={() => setOpen(shown.length)}>
          {PROCESS_WORDS.more(checks.length - shown.length)}
        </button>
      )}
      {open !== null && <ChipViewer checks={checks} start={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

/** One click away: the call's input, its next hint, and (process_detail=full) the tool's full output. */
function Detail({ item, full }: { item: ToolItem; full: boolean }) {
  const [step, setStep] = useState<Step | null | "loading">(full && item.end ? "loading" : null);
  useEffect(() => {
    if (!full || !item.end) return;
    let live = true;
    getStep(item.stepId).then(
      (d) => live && setStep(d.step),
      () => live && setStep(null),
    );
    return () => {
      live = false;
    };
  }, [full, item.stepId, item.end]);
  return (
    <div className="tool-detail">
      <p className="label">{PROCESS_WORDS.input}</p>
      <pre>{JSON.stringify(item.input, null, 2)}</pre>
      {item.end?.next && (
        <p className="tool-next">
          <span className="label">{PROCESS_WORDS.next}</span> {item.end.next}
        </p>
      )}
      {full && item.end && (
        <>
          <p className="label">{PROCESS_WORDS.output}</p>
          {step === "loading" ? (
            <p className="muted">{PROCESS_WORDS.loadingOutput}</p>
          ) : step ? (
            <pre>{JSON.stringify(step.output, null, 2)}</pre>
          ) : (
            <p className="muted">{PROCESS_WORDS.noOutput}</p>
          )}
        </>
      )}
    </div>
  );
}

/** A status word every ~3 s while the turn runs; about half from the running tool's phase. */
function Status({ tool }: { tool: string | null }) {
  const [next] = useState(() => statusWords());
  const phase = phaseOfTool(tool);
  const [word, setWord] = useState(() => next(phase));
  useEffect(() => {
    const t = setInterval(() => setWord(next(phase)), STATUS_EVERY_MS);
    return () => clearInterval(t);
  }, [next, phase]);
  return (
    <p className="status-word" aria-live="off">
      {word}
    </p>
  );
}
