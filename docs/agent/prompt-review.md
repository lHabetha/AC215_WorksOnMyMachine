# Prompt review checklist (P39)

Every prompt of the v2 agent is a file and carries a DRAFT banner (an HTML comment or a quoted first line) until
Linus has read and approved it. They are used as they are in the meantime. `earthgrep_agents.v2.prompting
.prompt_version()` hashes all of them; the version is in every orchestrator step (agent_steps input) and in the
`v2 message started` log line, and the checker stores its own version (`check-…`) with every label. A test fails if
a prompt file loses its banner before review.

To approve a file: read it against the questions below, then delete its DRAFT banner in a PR (one PR may approve
several files). Changing an approved file puts the banner back.

## Files

| File | Sent to | What it does |
|---|---|---|
| `src/agents/earthgrep_agents/v2/prompts/system.md` | Sonnet, every orchestrator call | The loop, the freedoms, routing rules, follow-ups, can't-answer cases, the final message |
| `v2/docs/set_scope.md` | Sonnet, tool description | Regions, resolution, concept card, expected results, when a search is not possible |
| `v2/docs/set_polygon.md` | Sonnet, tool description | Building county / city / theme / buffer areas |
| `v2/docs/find_examples.md` | Sonnet, tool description | Sources (OSM, Wikidata, web places) and which is best for what |
| `v2/docs/search.md` | Sonnet, tool description | initial vs refine |
| `v2/docs/check.md` | Sonnet, tool description | The label rubric, diagnosis, re-check with a bias |
| `v2/docs/look.md` | Sonnet, tool description | Seeing a place's image itself, relabelling over Haiku |
| `v2/docs/show.md` | Sonnet, tool description | Filters and caps |
| `v2/docs/find_feedback.md` | Sonnet, tool description | The record and the diagnosis form |
| `v2/prompts/check_system.md` | Haiku, every check | How to judge one outlined place against the concept card |
| `v2/prompts/check_bias_strict.md`, `_lenient.md`, `_exclude.md` | Haiku, a re-check | The bias presets for "try again" |

The chat state (earlier turns, one line per search, the active and clicked search) is built in code
(`prompting.chat_state`), not a file; its wording is in the review too.

## Questions for every file

1. Does it say what the user would expect, in plain words, without internal jargon the model must guess?
2. Does it avoid "use as few tools as possible" or similar wording the model takes literally?
3. Are the hard rules (G1–G7) described as they are enforced in code, so the model is not surprised by a refusal?
4. Is every number in it (100 / 500 / 250 results, 2025, 18 / 20 min, $2, 3 examples, 8 from 3 areas) the one in
   `earthgrep.agent_schemas`?
5. Haiku prompts: no place name, coordinates, OSM tags or expected count reach Haiku.
6. Can-not-answer wording: does the user get a reason and the nearest question we can answer?

## Questions for system.md

- The five routing rules match 01-final-proposal ("Which search a message belongs to").
- Follow-ups go through find_feedback twice (record, then diagnosis) before anything changes.
- The final message names the scope line, says when a new search was opened, and for a refined round what changed.
- The other-year sentence is exactly "I can only search the newest year (2025) for now, not 2019."
- The list of things yearly 10 m embeddings cannot see is right and complete enough.
