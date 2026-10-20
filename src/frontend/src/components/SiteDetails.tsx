// Everything about one site (frontend-contract 3.2, 4.6, 11): the aerial image the agent checked, its verdict,
// coordinates, size, links, and every key in `details` as a generic table, so new agent fields show up on their own.
import type { CheckData, Region, Site } from "../api/client";
import { regionName } from "../lib/catalog";
import { fmtCoord, fmtHa, fmtSim, isUrl } from "../lib/format";
import { verdict } from "../state/events";
import { Badge, Chip, CopyButton } from "./Bits";

interface Props {
  site: Site;
  checks: Record<string, CheckData>;
  regions: Region[];
  onClose: () => void;
}

const LINK_NAMES: Record<string, string> = { google_maps: "Google Maps" };
const words = (key: string) => key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export default function SiteDetails({ site, checks, regions, onClose }: Props) {
  const p = site.properties;
  const v = verdict(site, checks);
  const [lon = 0, lat = 0] = site.geometry.coordinates;
  const links = Object.entries(p.links ?? {}).filter(([, url]) => isUrl(url));
  const details = Object.entries(p.details ?? {});
  return (
    <section
      aria-label={`Site ${p.rank}`}
      className="flex flex-col overflow-hidden rounded-t-xl bg-panel shadow-2xl ring-1 ring-line md:rounded-xl"
    >
      <header className="flex items-center gap-3 border-b border-line px-4 py-2.5">
        <h2 className="font-mono text-sm text-ink">Site #{p.rank}</h2>
        <Badge status={v.status} />
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="ml-auto rounded px-2 text-lg leading-none text-ink-2 hover:text-ink"
        >
          ×
        </button>
      </header>
      <div className="space-y-4 overflow-y-auto p-4 text-sm">
        <Chip id={v.chipId} alt={`Aerial image of site ${p.rank}`} className="aspect-[4/3] w-full" />
        {v.status === "unverified" ? (
          <p className="text-ink-2">Not checked on aerial images: a similar place, not a verified fact.</p>
        ) : (
          <p className="text-ink-2">
            {v.reason ?? "No reason given."}
            {v.confidence != null && (
              <span className="ml-1 font-mono text-[11px] text-muted">(confidence {v.confidence.toFixed(2)})</span>
            )}
          </p>
        )}
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
          <dt className="text-muted">Similarity</dt>
          <dd className="font-mono">
            {fmtSim(p.similarity)} <span className="text-muted">(to the concept, not a probability)</span>
          </dd>
          <dt className="text-muted">Coordinates</dt>
          <dd className="flex items-center gap-2 font-mono">
            {fmtCoord(lat, lon)} <CopyButton text={fmtCoord(lat, lon)} />
          </dd>
          <dt className="text-muted">Area</dt>
          <dd className="font-mono">
            {fmtHa(p.area_m2)}{" "}
            <span className="text-muted">({p.cell_count.toLocaleString("en-US")} cells of 40 m)</span>
          </dd>
          <dt className="text-muted">Region</dt>
          <dd>{regionName(regions, p.region)}</dd>
        </dl>
        {links.length > 0 && (
          <p className="flex flex-wrap gap-3 text-xs">
            {links.map(([key, url]) => (
              <a key={key} href={url} target="_blank" rel="noopener noreferrer" className="text-phosphor underline">
                {LINK_NAMES[key] ?? words(key)} ↗
              </a>
            ))}
          </p>
        )}
        {details.length > 0 && (
          <div>
            <h3 className="mb-1.5 font-mono text-[11px] tracking-wide text-muted uppercase">Details</h3>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
              {details.map(([key, value]) => (
                <div key={key} className="contents">
                  <dt className="text-muted">{words(key)}</dt>
                  <dd className="min-w-0 break-words">
                    <Value value={value} />
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </div>
    </section>
  );
}

/** Any JSON value: plain values as text (URLs as links), lists of plain values joined, the rest as indented JSON. */
function Value({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="text-muted">none</span>;
  if (isUrl(value))
    return (
      <a href={value} target="_blank" rel="noopener noreferrer" className="text-phosphor underline">
        {value}
      </a>
    );
  if (typeof value !== "object") return <span className="font-mono">{String(value)}</span>;
  if (Array.isArray(value) && value.every((x) => x === null || typeof x !== "object"))
    return <span className="font-mono">{value.map(String).join(", ")}</span>;
  return (
    <pre className="overflow-x-auto rounded bg-ground p-2 font-mono text-[11px] text-ink-2">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
