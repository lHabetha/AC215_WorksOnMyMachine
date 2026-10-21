// The selected place, as in the prototype: its picture, what the map and the agent say of it, where it is, the
// user's Yes or No, and links to look at it elsewhere. Every key in `details` is listed too, so whatever the agent
// adds shows up without a new release (frontend-contract 3.2).
import { useState } from "react";
import type { Region } from "../api/client";
import { regionName } from "../lib/catalog";
import { fmtCoord, fmtHa, fmtSim, isUrl } from "../lib/format";
import { gmapsUrl, placeImages } from "../lib/imagery";
import { placeAbout, placeTitle, question } from "../lib/words";
import type { Mark } from "../state/marks";
import { osmUrl, type Place } from "../state/places";
import { CopyButton } from "./Bits";

interface Props {
  place: Place;
  noun: string | null;
  regions: Region[];
  mark: Mark | undefined;
  onMark: (value: Mark) => void;
  onClose: () => void;
}

const LINKS: Record<string, string> = { google_maps: "Google Maps" };
const SHOWN = new Set(["osm", "name", "osm_ref", "chip_id"]); // already said elsewhere on the card
const words = (key: string) => key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export default function PlaceCard({ place, noun, regions, mark, onMark, onClose }: Props) {
  const p = place.site.properties;
  const title = placeTitle(place, noun);
  const osm = osmUrl(place.osmRef);
  const links = Object.entries(p.links ?? {}).filter(([k, url]) => k !== "google_maps" && isUrl(url));
  const details = Object.entries(p.details ?? {}).filter(([k]) => !SHOWN.has(k));
  return (
    <article className="card" aria-label={`Selected place: ${title}`}>
      <Picture key={place.id} place={place} title={title} />
      <button type="button" className="card-close" aria-label="Close" onClick={onClose}>
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M4 4l8 8M12 4l-8 8" />
        </svg>
      </button>
      <div className="card-body">
        <h2 className="card-name">{title}</h2>
        <p className="card-place">
          {placeAbout(place)} About {fmtHa(p.area_m2)}.
        </p>
        {place.check.status !== "unverified" && (
          <p className="card-place">
            The agent's check, {place.check.status}: {place.check.reason ?? "no reason given."}
            {place.check.confidence != null && ` Confidence ${place.check.confidence.toFixed(2)}.`}
          </p>
        )}
        <p className="card-coords">
          <span className="num">{fmtCoord(place.lat, place.lon)}</span>
          <CopyButton text={fmtCoord(place.lat, place.lon)} />
        </p>
        <div className="verdict">
          <span>{question(noun)}</span>
          <span className="verdict-buttons">
            <button type="button" className="pill yes" aria-pressed={mark === "right"} onClick={() => onMark("right")}>
              Yes
            </button>
            <button type="button" className="pill no" aria-pressed={mark === "wrong"} onClick={() => onMark("wrong")}>
              No
            </button>
          </span>
        </div>
        <p className="card-links">
          <a href={p.links?.google_maps ?? gmapsUrl(place.lat, place.lon)} target="_blank" rel="noopener noreferrer">
            Open in Google Maps
          </a>
          {osm && (
            <a href={osm} target="_blank" rel="noopener noreferrer">
              Open in OpenStreetMap
            </a>
          )}
          {links.map(([k, url]) => (
            <a key={k} href={url} target="_blank" rel="noopener noreferrer">
              {LINKS[k] ?? words(k)}
            </a>
          ))}
        </p>
        <details className="facts">
          <summary>More about this place</summary>
          <dl>
            <dt>Rank</dt>
            <dd className="num">{p.rank}</dd>
            <dt>Similarity</dt>
            <dd className="num">{fmtSim(p.similarity)}, to the examples, not a probability</dd>
            <dt>Size</dt>
            <dd className="num">
              {p.cell_count.toLocaleString("en-US")} cells, {fmtHa(p.area_m2)}
            </dd>
            <dt>State</dt>
            <dd>{regionName(regions, p.region)}</dd>
            {details.map(([k, v]) => (
              <Fact key={k} name={words(k)} value={v} />
            ))}
          </dl>
        </details>
      </div>
    </article>
  );
}

function Picture({ place, title }: { place: Place; title: string }) {
  const srcs = placeImages(place, 0.8, 600);
  const [i, setI] = useState(0); // which source; the satellite view stands in when the agent's chip fails
  const [state, setState] = useState<"loading" | "ok" | "failed">("loading");
  const chip = place.check.chipId !== null && i === 0;
  return (
    <div className="card-chip">
      {state !== "failed" && (
        <img
          src={srcs[i]}
          alt={`Aerial picture of ${title}`}
          onLoad={() => setState("ok")}
          onError={() => (i + 1 < srcs.length ? setI(i + 1) : setState("failed"))}
          style={{ opacity: state === "ok" ? 1 : 0 }}
        />
      )}
      {state === "failed" && <span className="chip-failed">No picture of this place</span>}
      {!chip && <span className="centre" aria-hidden="true" />}
      {chip && state === "ok" && <span className="card-source">The picture the agent checked</span>}
    </div>
  );
}

/** Any JSON value: plain values as text (URLs as links), lists of plain values joined, the rest as indented JSON. */
function Fact({ name, value }: { name: string; value: unknown }) {
  let shown;
  if (value === null || value === undefined) shown = <span className="text-muted">none</span>;
  else if (isUrl(value))
    shown = (
      <a href={value} target="_blank" rel="noopener noreferrer" className="underline">
        {value}
      </a>
    );
  else if (typeof value !== "object") shown = String(value);
  else if (Array.isArray(value) && value.every((x) => x === null || typeof x !== "object"))
    shown = value.map(String).join(", ");
  else shown = <pre>{JSON.stringify(value, null, 2)}</pre>;
  return (
    <>
      <dt>{name}</dt>
      <dd>{shown}</dd>
    </>
  );
}
