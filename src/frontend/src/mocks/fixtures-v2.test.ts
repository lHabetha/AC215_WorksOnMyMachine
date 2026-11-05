// The v2 fixtures (contract P06, made by scripts/gen_v2_fixtures.py from earthgrep.agent_schemas) match
// docs/ms2/api/openapi.yaml 1.3.0: each job's envelope, and each event's data against the schema of its type.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import { describe, expect, it } from "vitest";
import { parse } from "yaml";
import cantAnswer from "./fixtures/v2/cant-answer.json";
import golf from "./fixtures/v2/golf-ma.json";
import places500 from "./fixtures/v2/places-500.json";
import question from "./fixtures/v2/question.json";
import refined from "./fixtures/v2/refined.json";
import report from "./fixtures/v2/report.json";
import waldo from "./fixtures/v2/waldo.json";

const spec = parse(
  readFileSync(fileURLToPath(new URL("../../../../docs/ms2/api/openapi.yaml", import.meta.url)), "utf8"),
);
const ajv = new Ajv2020({ strict: false, allErrors: true });
addFormats(ajv);
ajv.addSchema({ $id: "spec", components: spec.components });

const DATA: Record<string, string> = {
  status: "StatusData",
  error: "ErrorBody",
  thinking: "ThinkingDelta",
  tool_start: "ToolStart",
  tool_end: "ToolEnd",
  searches: "SearchesData",
  scope: "ScopeData",
  examples: "ExamplesData",
  check_result: "CheckResultData",
  round: "RoundData",
  show: "ShowData",
  cost: "CostData",
  file: "FileData",
  final: "FinalData",
};

function check(schema: string, value: unknown) {
  const validate = ajv.getSchema(`spec#/components/schemas/${schema}`);
  if (!validate) throw new Error(`no schema ${schema}`);
  expect(validate(value), `${schema}: ${ajv.errorsText(validate.errors)}`).toBe(true);
}

type Ev = { seq: number; type: string; data: Record<string, unknown> };
const FIXTURES: [string, { status: string; events: Ev[] }][] = [
  ["golf-ma", golf],
  ["cant-answer", cantAnswer],
  ["question", question],
  ["refined", refined],
  ["places-500", places500],
  ["report", report],
  ["waldo", waldo],
];
const final = (job: { events: Ev[] }) => job.events.find((e) => e.type === "final")!.data;

describe("v2 fixtures", () => {
  it.each(FIXTURES)("%s matches the spec", (_, job) => {
    check("Job", { ...job, events: job.events.map((e) => ({ ...e, data: {} })) });
    for (const e of job.events) check(DATA[e.type]!, e.data);
    expect(job.events.map((e) => e.seq)).toEqual(job.events.map((_, i) => i + 1));
    expect(job.events.filter((e) => e.type === "final")).toHaveLength(1);
  });

  it("covers every final kind the app must draw", () => {
    expect(final(golf).kind).toBe("results");
    expect(final(cantAnswer)).toMatchObject({ kind: "cant_answer", reason_code: "outside_coverage" });
    expect(final(question).kind).toBe("question");
    expect(final(refined).changed).toMatch(/^Changed since round 1/);
    expect(report.events.filter((e) => e.type === "file")).toHaveLength(2); // make_file: the download cards
  });

  it("caps: 500 potential results, at most 250 shown", () => {
    const rounds = places500.events.filter((e) => e.type === "round");
    expect((rounds.at(-1)!.data.results as unknown[]).length).toBe(500);
    const shown = places500.events.find((e) => e.type === "show")!.data;
    expect((shown.place_ids as unknown[]).length).toBe(250);
    expect(shown.note).toMatch(/250 of \d+ shown/);
  });
});
