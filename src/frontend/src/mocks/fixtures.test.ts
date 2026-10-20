// The mocks must answer exactly as docs/ms2/api/openapi.yaml says (frontend-contract 5): every fixture, and every job
// and refusal the scenarios produce, validates against the spec's schemas. Event data is checked against the schema
// of its type, since Event.data also admits any object (for types added later); the agent's tool, seeds and check
// events against docs/ms2/agent-contracts.md, which the spec does not name yet.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import { describe, expect, it } from "vitest";
import { parse } from "yaml";
import concepts from "./fixtures/concepts.json";
import health from "./fixtures/health.json";
import regions from "./fixtures/regions.json";
import { finishedJob } from "./handlers";

const spec = parse(
  readFileSync(fileURLToPath(new URL("../../../../docs/ms2/api/openapi.yaml", import.meta.url)), "utf8"),
);
const ajv = new Ajv2020({ strict: false, allErrors: true });
addFormats(ajv);
ajv.addSchema({ $id: "spec", components: spec.components });
const NULLABLE_STRING = { type: ["string", "null"] };
ajv.addSchema({
  $id: "agent",
  $defs: {
    ToolData: {
      type: "object",
      required: ["name", "summary"],
      properties: { name: { type: "string" }, summary: { type: "string" }, ms: { type: ["integer", "null"] } },
    },
    SeedsData: {
      type: "object",
      required: ["seeds"],
      properties: {
        seeds: {
          type: "array",
          items: {
            type: "object",
            required: ["id", "lon", "lat", "source", "kept"],
            properties: {
              id: { type: "string" },
              name: NULLABLE_STRING,
              lon: { type: "number" },
              lat: { type: "number" },
              source: { type: "string" },
              kept: { type: "boolean" },
              reason: NULLABLE_STRING,
              chip_id: NULLABLE_STRING,
            },
          },
        },
      },
    },
    CheckData: {
      type: "object",
      required: ["site_id", "status"],
      properties: {
        site_id: { type: "string" },
        status: { type: "string" },
        confidence: { type: ["number", "null"], minimum: 0, maximum: 1 },
        reason: NULLABLE_STRING,
        chip_id: NULLABLE_STRING,
      },
    },
  },
});

function check(schema: string, value: unknown) {
  const ref = AGENT.has(schema) ? `agent#/$defs/${schema}` : `spec#/components/schemas/${schema}`;
  const validate = ajv.getSchema(ref);
  if (!validate) throw new Error(`no schema ${schema}`);
  const ok = validate(value);
  expect(ok, `${schema}: ${ajv.errorsText(validate.errors)}`).toBe(true);
}

const DATA: Record<string, string> = {
  status: "StatusData",
  plan: "PlanData",
  message: "MessageData",
  results: "ResultsData",
  error: "ErrorBody",
  tool: "ToolData",
  seeds: "SeedsData",
  check: "CheckData",
};
const AGENT = new Set(["ToolData", "SeedsData", "CheckData"]);

/** The job without its events' data, which each event's own type checks. In openapi.yaml 1.0.0 Event.data is a oneOf
 * whose last branch is any object, so a real event matches two branches and fails it; empty data matches only that
 * branch (the 1.1.0 proposal makes it anyOf). */
const envelope = (job: object & { events: { data: unknown }[] }) => ({
  ...job,
  events: job.events.map((e) => ({ ...e, data: {} })),
});

describe("fixtures", () => {
  it("the validator rejects what the spec forbids", () => {
    const job = ajv.getSchema("spec#/components/schemas/Job")!;
    expect(job({ ...finishedJob("golf courses in Massachusetts").job, status: "paused" })).toBe(false);
    expect(ajv.getSchema("spec#/components/schemas/StatusData")!({ detail: "no phase" })).toBe(false);
  });

  it("health, concepts and regions match the spec", () => {
    check("Health", health);
    check("ConceptList", concepts);
    check("RegionList", regions);
  });

  it("covers the contiguous US: 48 states and DC", () => {
    expect(regions.regions).toHaveLength(49);
    expect(regions.regions.every((r) => r.id.startsWith("US-") && r.bbox.length === 4)).toBe(true);
  });
});

describe("scenario jobs", () => {
  const jobs = [
    ["normal", "golf courses in Massachusetts"],
    ["whole US", "solar plants in the whole US"],
    ["zero results", "parking lots nowhere"],
    ["unknown concept", "volcanoes in Oregon"],
    ["unknown region", "golf courses in Hawaii"],
  ];

  it.each(jobs)("%s: the finished job and each event's data match the spec", (_, text) => {
    const { job } = finishedJob(text);
    expect(job).toBeDefined();
    check("Job", envelope(job!));
    for (const e of job!.events) if (DATA[e.type]) check(DATA[e.type]!, e.data);
    expect(job!.events.map((e) => e.seq)).toEqual(job!.events.map((_, i) => i + 1));
  });

  it("a finished job ends as the contract says", () => {
    const done = finishedJob("golf courses in Massachusetts").job!;
    expect(done.status).toBe("done");
    expect(done.events.some((e) => e.type === "results" || e.type === "message")).toBe(true);
    const failed = finishedJob("volcanoes in Oregon").job!;
    expect(failed.status).toBe("failed");
    expect(failed.events.filter((e) => e.type === "error")).toHaveLength(1);
  });

  it("the normal job refines its first result set and adds a type the app must ignore", () => {
    const { events } = finishedJob("golf courses in Massachusetts").job!;
    const sets = events
      .filter((e) => e.type === "results")
      .map((e) => e.data as { result_id: string; replaces: string });
    expect(sets).toHaveLength(2);
    expect(sets[1]!.replaces).toBe(sets[0]!.result_id);
    expect(events.some((e) => !DATA[e.type])).toBe(true);
  });

  it.each([
    ["rate limited", "spam golf courses", 429, "rate_limited"],
    ["search down", "is search down", 503, "search_unavailable"],
  ])("%s: the refusal matches the spec", (_, text, status, code) => {
    const { refused } = finishedJob(text);
    expect(refused?.status).toBe(status);
    check("ErrorResponse", { error: refused!.error });
    expect(refused!.error.code).toBe(code);
  });
});
