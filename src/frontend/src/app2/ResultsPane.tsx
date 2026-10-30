// The results sidebar (right): the shown round's places grouped by Haiku's tier, most to least sure. P41 placeholder;
// P47 fills it (scores, Default / All / Sure filter, at most 250 rows).
import { TIER_ORDER, TIER_WORDS } from "../lib/words";

export default function ResultsPane() {
  return (
    <div className="results-body">
      {TIER_ORDER.map((t) => (
        <section key={t} className="tier">
          <h3>
            {TIER_WORDS[t]} <span className="num">0</span>
          </h3>
        </section>
      ))}
    </div>
  );
}
