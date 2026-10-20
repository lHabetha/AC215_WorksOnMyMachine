// Mocks only (npm run dev; not in a production build): the scenarios of frontend-contract 5 as one-click prompts,
// and a switch that ends the session the way a proxy login redirect would.
import { Menu } from "../components/Bits";
import { expiredSession } from "./handlers";

const SCENARIOS: [string, string][] = [
  ["Normal search", "golf courses in Massachusetts"],
  ["Whole US, slower", "solar plants in the whole US"],
  ["No results", "parking lots nowhere"],
  ["Unknown concept", "volcanoes in Oregon"],
  ["Unknown region", "golf courses in Hawaii"],
  ["Rate limited", "spam golf courses"],
  ["Search down", "is search down"],
];

export default function DevPanel({ onSend }: { onSend: (text: string) => void }) {
  return (
    <Menu
      title="Mock data: scenarios"
      align="left"
      label={
        <span className="rounded bg-amber/15 px-2 py-0.5 font-mono text-[11px] whitespace-nowrap text-amber ring-1 ring-amber/40">
          Mock data
        </span>
      }
    >
      {(close) => (
        <>
          <p className="px-3 pt-1.5 pb-1 text-[11px] text-muted">Everything here is made up by the mock backend.</p>
          {SCENARIOS.map(([name, text]) => (
            <button
              key={name}
              type="button"
              onClick={() => {
                close();
                onSend(text);
              }}
              className="flex w-full justify-between gap-3 px-3 py-1.5 text-left text-xs hover:bg-raised"
            >
              <span className="text-ink">{name}</span>
              <span className="truncate font-mono text-muted">{text}</span>
            </button>
          ))}
          <button
            type="button"
            onClick={() => {
              expiredSession.set(true);
              close();
            }}
            className="mt-1 w-full border-t border-line px-3 py-2 text-left text-xs text-amber hover:bg-raised"
          >
            End the session (the next request gets an HTML page)
          </button>
        </>
      )}
    </Menu>
  );
}
