// One message and what the agent did with it, in event order (frontend-contract 3.2, 4.4, 11): its steps, how it
// read the question, the example places it learned from, its answer, the result set, its checks, or what went wrong.
import { useMemo } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ErrorBody, MessageData, Region, Seed, Site } from "../api/client";
import { regionWords } from "../lib/catalog";
import { fmtMs, fmtSim, useCountdown } from "../lib/format";
import type { Turn } from "../state/conversations";
import { phaseText, timeline, type Item, type JobView } from "../state/events";
import { Badge, Chip, Spinner, TextButton } from "./Bits";

export interface TurnActions {
  onShow: () => void; // put this turn's results on the map
  onSelect: (siteId: string) => void;
  onResume: () => void; // the same job again (keep waiting, retry), or the same message if it was refused
  onResend: () => void; // the same text as a new message
  onFill: (text: string) => void; // into the composer
}

interface Props extends TurnActions {
  turn: Turn;
  view: JobView;
  regions: Region[];
  shown: boolean;
}

export default function TurnView(props: Props) {
  const { turn, view } = props;
  const items = useMemo(() => timeline(turn.events), [turn.events]);
  const running = turn.status === "sending" || ((turn.status === "queued" || turn.status === "running") && !turn.end);
  return (
    <article className="space-y-3">
      <p className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-sm bg-raised px-3.5 py-2 text-sm whitespace-pre-wrap text-ink">
        {turn.text}
      </p>
      <div className="space-y-3 border-l-2 border-line pl-3">
        {items.map((item, i) => (
          <ItemView key={i} item={item} {...props} />
        ))}
        {running && (
          <p className="flex items-center gap-2 text-xs text-ink-2" role="status">
            <Spinner />
            {turn.status === "sending" ? "Sending…" : phaseText(view.phase, view.detail)}
          </p>
        )}
        {turn.send_error && <Refused error={turn.send_error} at={turn.refused_at} onResume={props.onResume} />}
        {turn.end && <Stopped end={turn.end} onResume={props.onResume} onResend={props.onResend} />}
      </div>
    </article>
  );
}

function ItemView({ item, view, regions, shown, onShow, onSelect, onResend, onFill }: Props & { item: Item }) {
  switch (item.kind) {
    case "steps":
      return (
        <ul className="space-y-0.5 font-mono text-[11px] text-ink-2">
          {item.tools.map((t, i) => (
            <li key={i} className="flex gap-2" title={t.name}>
              <span className="text-phosphor">✓</span>
              <span className="min-w-0 flex-1">{t.summary}</span>
              <span className="text-muted">{fmtMs(t.ms)}</span>
            </li>
          ))}
        </ul>
      );
    case "plan":
      return (
        view.plan && (
          <p className="w-fit rounded-full bg-phosphor/10 px-3 py-1 text-xs text-ink-2 ring-1 ring-phosphor/30">
            Understood as <b className="font-medium text-phosphor">{view.plan.concept_label ?? view.plan.concept}</b>
            {view.plan.regions.length > 0 && <> in {regionWords(regions, view.plan.regions)}</>}
          </p>
        )
      );
    case "seeds":
      return <Seeds seeds={view.seeds} />;
    case "message":
      return <Message m={item.message} />;
    case "results":
      return view.results && <ResultsCard view={view} regions={regions} shown={shown} onShow={onShow} />;
    case "checks":
      return <Checks view={view} onSelect={onSelect} />;
    case "error":
      return view.error && <JobError error={view.error} onResend={onResend} onFill={onFill} />;
  }
}

function Message({ m }: { m: MessageData }) {
  if (m.role === "system") return <p className="text-xs text-muted italic">{m.text}</p>;
  if (m.format !== "markdown") return <p className="text-sm whitespace-pre-wrap text-ink">{m.text}</p>;
  return (
    <div className="prose-chat text-sm text-ink">
      {/* No raw HTML (no rehype-raw): agent text is never trusted markup (contract 4.4). */}
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer" className="text-phosphor">
              {children}
            </a>
          ),
        }}
      >
        {m.text}
      </Markdown>
    </div>
  );
}

function Seeds({ seeds }: { seeds: Seed[] }) {
  if (!seeds.length) return null;
  const kept = seeds.filter((s) => s.kept).length;
  return (
    <div className="space-y-1.5">
      <p className="text-xs text-ink-2">
        Example places it learned from: {kept} kept
        {seeds.length > kept && `, ${seeds.length - kept} set aside`}
      </p>
      <ul className="flex gap-2 overflow-x-auto pb-1">
        {seeds.map((s) => (
          <li key={s.id} className={`w-20 shrink-0 ${s.kept ? "" : "opacity-60"}`} title={s.reason ?? undefined}>
            <Chip id={s.chip_id} alt={s.name ?? "Example place"} className="h-20 w-20" />
            <p className="mt-1 truncate text-[11px] text-ink">{s.name ?? `${s.lat.toFixed(3)}, ${s.lon.toFixed(3)}`}</p>
            <p className="font-mono text-[10px] text-muted">{s.kept ? s.source : "set aside"}</p>
            {!s.kept && s.reason && <p className="line-clamp-3 text-[10px] text-ink-2">{s.reason}</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}

const MODE: Record<string, string> = { exact: " exactly", clusters: " with the cluster index" };

function ResultsCard({
  view,
  regions,
  shown,
  onShow,
}: {
  view: JobView;
  regions: Region[];
  shown: boolean;
  onShow: () => void;
}) {
  const r = view.results!;
  const sites = r.sites.features;
  const st = r.stats ?? {};
  const where = regionWords(regions, st.regions ?? view.plan?.regions ?? []);
  if (!sites.length)
    return (
      <div className="rounded-lg bg-panel p-3 text-sm ring-1 ring-line">
        <p className="text-ink">No similar places found{where && ` in ${where}`}.</p>
        <p className="mt-1 text-xs text-ink-2">Try another state, or ask about a larger area.</p>
      </div>
    );
  const best = Math.max(...sites.map((s) => s.properties.similarity));
  return (
    <div className="rounded-lg bg-panel p-3 text-sm ring-1 ring-line">
      <div className="flex items-start gap-3">
        <p className="flex-1 text-ink">
          <b className="font-medium">{sites.length.toLocaleString("en-US")}</b> {sites.length === 1 ? "site" : "sites"}{" "}
          found, best similarity <span className="font-mono">{fmtSim(best)}</span>
          {r.truncated && <span className="text-ink-2"> (the first {sites.length} shown)</span>}
        </p>
        {!shown && <TextButton onClick={onShow}>Show on map</TextButton>}
      </div>
      <p className="mt-1 text-xs text-ink-2">
        Searched {where || "the requested area"}
        {MODE[st.mode ?? ""] ?? ""}
        {st.ms_total != null && ` in ${fmtMs(st.ms_total)}`}. Similarity is not a probability.
      </p>
      <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-muted select-none">Details</summary>
        <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 font-mono text-[11px] text-ink-2">
          {Object.entries({ result_id: r.result_id, replaces: r.replaces, truncated: r.truncated, ...st }).map(
            ([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-muted">{k}</dt>
                <dd className="break-all">
                  {v == null ? "none" : typeof v === "number" ? v.toLocaleString("en-US") : String(v)}
                </dd>
              </div>
            ),
          )}
        </dl>
      </details>
    </div>
  );
}

function Checks({ view, onSelect }: { view: JobView; onSelect: (siteId: string) => void }) {
  const checks = Object.values(view.checks);
  if (!checks.length) return null;
  const sites = new Map<string, Site>((view.results?.sites.features ?? []).map((s) => [s.properties.site_id, s]));
  const count = (status: string) => checks.filter((c) => c.status === status).length;
  const parts = ["confirmed", "uncertain", "rejected"].map((s) => [s, count(s)] as const).filter(([, n]) => n);
  return (
    <div className="space-y-1.5">
      <p className="text-xs text-ink-2">
        Checked {checks.length} {checks.length === 1 ? "result" : "results"} on aerial images:{" "}
        {parts.map(([s, n]) => `${n} ${s}`).join(", ")}
      </p>
      <ul className="flex gap-2 overflow-x-auto pb-1">
        {checks.map((c) => {
          const site = sites.get(c.site_id);
          return (
            <li key={c.site_id} className="w-20 shrink-0">
              <button
                type="button"
                onClick={() => onSelect(c.site_id)}
                disabled={!site}
                title={c.reason ?? undefined}
                className="block w-full text-left disabled:cursor-default"
              >
                <span className="relative block">
                  <Chip id={c.chip_id ?? site?.properties.details?.chip_id} alt="Checked site" className="h-20 w-20" />
                  {site && (
                    <span className="absolute top-1 left-1 rounded bg-ground/80 px-1 font-mono text-[10px] text-ink">
                      #{site.properties.rank}
                    </span>
                  )}
                </span>
                <span className="mt-1 block">
                  <Badge status={c.status} />
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function JobError({
  error,
  onResend,
  onFill,
}: {
  error: ErrorBody;
  onResend: () => void;
  onFill: (text: string) => void;
}) {
  const available = (error.details?.available ?? []) as { id: string; label: string }[];
  return (
    <div className="rounded-lg bg-pin/10 p-3 text-sm ring-1 ring-pin/30">
      <p className="text-ink">{error.message}</p>
      {error.code === "concept_unknown" && available.length > 0 && (
        <div className="mt-2">
          <p className="text-xs text-ink-2">It can search for these so far:</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {available.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => onFill(`${c.label} in `)}
                className="rounded-full bg-raised px-2.5 py-1 text-xs text-ink ring-1 ring-line hover:ring-phosphor/50"
              >
                {c.label}
              </button>
            ))}
          </div>
        </div>
      )}
      {error.code === "region_unknown" && (
        <p className="mt-1 text-xs text-ink-2">Earthgrep searches the contiguous US states only.</p>
      )}
      {!["concept_unknown", "region_unknown"].includes(error.code) && (
        <div className="mt-2">
          <TextButton onClick={onResend}>Send again</TextButton>
        </div>
      )}
    </div>
  );
}

/** POST /jobs said no (429, 503, 422, …): the message was not taken. */
function Refused({ error, at, onResume }: { error: ErrorBody; at: number | null; onResume: () => void }) {
  const wait = useCountdown(error.retry_after_s && at ? at + error.retry_after_s * 1000 : null);
  return (
    <div className="rounded-lg bg-amber/10 p-3 text-sm ring-1 ring-amber/30">
      <p className="text-ink">{error.message}</p>
      {error.code !== "validation_error" && (
        <div className="mt-2">
          {wait > 0 ? (
            <p className="font-mono text-xs text-ink-2">You can send it again in {wait} s.</p>
          ) : (
            <TextButton onClick={onResume}>Send again</TextButton>
          )}
        </div>
      )}
    </div>
  );
}

/** Polling stopped before the job ended: the user decides how to go on. */
function Stopped({ end, onResume, onResend }: { end: string; onResume: () => void; onResend: () => void }) {
  const [text, action, run] =
    end === "timeout"
      ? (["Still working… this is taking longer than usual.", "Keep waiting", onResume] as const)
      : end === "expired"
        ? (["This search has expired: results are kept for 24 hours.", "Send again", onResend] as const)
        : (["Connection problem: Earthgrep could not be reached.", "Retry", onResume] as const);
  return (
    <div className="flex items-center gap-3 rounded-lg bg-panel p-3 text-sm ring-1 ring-line">
      <p className="flex-1 text-ink-2">{text}</p>
      <TextButton onClick={run}>{action}</TextButton>
    </div>
  );
}
