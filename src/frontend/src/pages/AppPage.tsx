// "/app": the product, laid out as the prototype was: satellite imagery behind, one column on the left, the selected
// place's card on the right. The question is in the URL (?q=), so a search can be shared and reloaded; every search is
// a job in this browser's conversation (frontend-contract 3.3, 4.3), and nothing here is made up.
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { getSession, SessionExpired, signOut, type CheckData, type UserInfo } from "../api/client";
import MapView from "../components/MapView";
import PlaceCard from "../components/PlaceCard";
import SearchColumn from "../components/SearchColumn";
import { useConcepts, useHealth, useRegions } from "../lib/catalog";
import { download, toCSV, toGeoJSON } from "../lib/export";
import { nounOf } from "../lib/words";
import { currentId } from "../state/conversations";
import { viewOf } from "../state/events";
import { useMarks } from "../state/marks";
import { placeKey, placesOf, type Place } from "../state/places";
import { useConversation } from "../state/useConversation";
import "../app.css";

// Only with the mock backend (npm run dev:mock); otherwise this import is not in the bundle.
const DevPanel = import.meta.env.VITE_USE_MOCKS === "true" ? lazy(() => import("../mocks/DevPanel")) : null;
const NO_CHECKS: Record<string, CheckData> = {};
const NO_PLACES: Place[] = [];
const MORE_K = 200; // the most places a search may ask for (contract 4.3)

export default function AppPage() {
  const { conversationId } = useParams();
  const [id] = useState(() => conversationId ?? currentId());
  return <Workspace key={id} id={id} />;
}

function Workspace({ id }: { id: string }) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const q = params.get("q")?.trim() ?? "";
  const { conv, send, resume, stop, refetch, busy } = useConversation(id);
  const regions = useRegions();
  const concepts = useConcepts();
  const health = useHealth();
  const { marks, mark } = useMarks();
  const [user, setUser] = useState<UserInfo | null>(null);

  // The app needs a session: without one, sign in and come back to this page (the draft is kept).
  useEffect(() => {
    let live = true;
    const toTry = () =>
      live && navigate("/try", { replace: true, state: { next: location.pathname + location.search } });
    getSession()
      .then((s) => {
        if (!live) return;
        if (!s.authenticated || s.user?.email_verified === false)
          toTry(); // unverified: /try shows the inbox screen
        else if (s.features?.harness === "v2")
          navigate("/app2", { replace: true }); // v2 stacks land on the new app
        else setUser(s.user ?? null);
      })
      .catch((e: unknown) => e instanceof SessionExpired && toTry());
    return () => {
      live = false;
    };
  }, [navigate]);

  // The search shown is the URL's question, its latest run. A link with a question not asked here yet runs it.
  const shown = q ? conv.turns.findLastIndex((t) => t.text === q) : -1;
  const turn = shown >= 0 ? conv.turns[shown]! : null;
  const asked = useRef<string | null>(null);
  useEffect(() => {
    if (!q || shown >= 0 || asked.current === q) return;
    asked.current = q;
    queueMicrotask(() => send(q)); // after this render: the new run then shows as this question's latest
  }, [q, shown, send]);

  // An older search comes back from storage without its sites: fetch them again.
  const bare = !!turn && !!turn.job_id && turn.events.length === 0 && !turn.end;
  useEffect(() => {
    if (bare && turn) refetch(turn.client_msg_id);
  }, [bare, turn, refetch]);

  const view = turn ? viewOf(turn.events) : null;
  const results = view?.results ?? null;
  const checks = view?.checks ?? NO_CHECKS;
  const places = results ? placesOf(results.sites.features, checks) : NO_PLACES;
  const noun = nounOf(view);
  const searchedIds = results?.stats?.regions ?? view?.plan?.regions ?? [];
  const searched = regions.filter((r) => searchedIds.includes(r.id));
  const past = [...new Set(conv.turns.map((t) => t.text).reverse())].slice(0, 15);

  // The selected place belongs to the search it was picked in.
  const [sel, setSel] = useState<{ turn: string; id: string } | null>(null);
  const [focus, setFocus] = useState(0);
  const selectedId = sel && sel.turn === turn?.client_msg_id ? sel.id : null;
  const place = places.find((p) => p.id === selectedId) ?? null;
  const pick = (placeId: string | null, fromList = false) => {
    setSel(placeId && turn ? { turn: turn.client_msg_id, id: placeId } : null);
    if (fromList) setFocus((f) => f + 1);
  };
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setSel(null);
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);

  const search = (text: string, more = false) => {
    send(text, more ? { k: MORE_K } : undefined);
    setParams({ q: text });
  };
  const again = () => {
    if (!turn) return;
    // A finished job cannot be polled into another answer: a failed or expired one is asked again.
    if (turn.end === "expired" || view?.error) send(turn.text, turn.options);
    else resume(turn.client_msg_id);
  };
  const slug = (q || "search")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .slice(0, 60);

  return (
    <div className="eg">
      <MapView
        places={places}
        noun={noun}
        marks={marks}
        resultKey={turn && results ? `${turn.client_msg_id}/${results.result_id}` : null}
        bbox={results?.bbox ?? null}
        searched={searched}
        selectedId={selectedId}
        focus={focus}
        onSelect={(placeId) => pick(placeId)}
      />
      <SearchColumn
        turn={turn}
        view={view}
        places={places}
        regions={regions}
        concepts={concepts}
        health={health}
        busy={busy}
        marks={marks}
        selectedId={selectedId}
        past={past}
        badge={
          DevPanel && (
            <Suspense fallback={null}>
              <DevPanel onSend={(t) => search(t)} />
            </Suspense>
          )
        }
        onSearch={search}
        onShow={(text) => setParams({ q: text })}
        onSelect={(placeId) => pick(placeId, true)}
        onResume={again}
        onStop={() => turn && stop(turn.client_msg_id)}
        onStartOver={() => setParams({})}
        onDownload={(kind) =>
          kind === "csv"
            ? download(`earthgrep-${slug}.csv`, toCSV(places, noun, marks), "text/csv")
            : download(
                `earthgrep-${slug}.geojson`,
                JSON.stringify(toGeoJSON(places, noun, marks, q), null, 1),
                "application/geo+json",
              )
        }
        user={user}
        onUsers={() => navigate("/app/users")}
        onSignOut={() =>
          signOut()
            .catch(() => undefined)
            .finally(() => navigate("/try"))
        }
      />
      {place && (
        <PlaceCard
          place={place}
          noun={noun}
          regions={regions}
          mark={marks[placeKey(place)]}
          onMark={(value) => mark(placeKey(place), value)}
          onClose={() => setSel(null)}
        />
      )}
    </div>
  );
}
