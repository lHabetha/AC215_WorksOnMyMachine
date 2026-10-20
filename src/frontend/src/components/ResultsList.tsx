// The shown result set as a list, by rank, synced with the map both ways (frontend-contract 3.2).
import { useEffect, useRef } from "react";
import type { CheckData, Region, Site } from "../api/client";
import { regionName } from "../lib/catalog";
import { fmtHa, fmtSim } from "../lib/format";
import { verdict } from "../state/events";
import { Badge } from "./Bits";

interface Props {
  sites: Site[]; // by rank
  checks: Record<string, CheckData>;
  regions: Region[];
  selectedId: string | null;
  hoveredId: string | null;
  onSelect: (id: string) => void;
  onHover: (id: string | null) => void;
}

export default function ResultsList({ sites, checks, regions, selectedId, hoveredId, onSelect, onHover }: Props) {
  const rows = useRef(new Map<string, HTMLLIElement>());
  useEffect(() => {
    if (selectedId) rows.current.get(selectedId)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selectedId]);

  if (!sites.length) return <p className="p-4 text-sm text-muted">Results appear here once a search finds places.</p>;
  // A bar may show similarity only relative to this set: the best site gets the full bar (contract 4.6).
  const best = Math.max(...sites.map((s) => s.properties.similarity));
  return (
    <ol className="divide-y divide-line">
      {sites.map((s) => {
        const p = s.properties;
        const v = verdict(s, checks);
        const on = p.site_id === selectedId;
        return (
          <li
            key={p.site_id}
            ref={(el) => {
              if (el) rows.current.set(p.site_id, el);
              else rows.current.delete(p.site_id);
            }}
          >
            <button
              type="button"
              onClick={() => onSelect(p.site_id)}
              onMouseEnter={() => onHover(p.site_id)}
              onMouseLeave={() => onHover(null)}
              aria-pressed={on}
              className={`grid w-full grid-cols-[2.5rem_1fr_auto] items-center gap-x-2 gap-y-1 px-3 py-2 text-left text-xs ${
                on ? "bg-phosphor/10" : p.site_id === hoveredId ? "bg-raised" : "hover:bg-raised"
              }`}
            >
              <span className="row-span-2 font-mono text-ink-2">#{p.rank}</span>
              <span className="flex items-center gap-2">
                <span className="h-1 w-16 overflow-hidden rounded-full bg-line">
                  <span
                    className="block h-full bg-phosphor/70"
                    style={{ width: `${best > 0 ? Math.max(0, (p.similarity / best) * 100) : 0}%` }}
                  />
                </span>
                <span className="font-mono text-ink">{fmtSim(p.similarity)}</span>
              </span>
              <span className="row-span-2 justify-self-end">
                <Badge status={v.status} />
              </span>
              <span className="truncate text-muted">
                {regionName(regions, p.region)} · {fmtHa(p.area_m2)}
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}
