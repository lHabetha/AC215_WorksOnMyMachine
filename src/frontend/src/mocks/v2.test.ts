// The v2 mock backend answers as openapi.yaml 1.3.0 says: jobs replayed from the fixtures, chats, Stop and steps.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import { describe, expect, it } from "vitest";
import { parse } from "yaml";
import {
  cancel,
  chatDetail,
  fileDownload,
  FIXTURES,
  jobView,
  listChats,
  pickFixture,
  seedState,
  startJob,
  stepDetail,
  timeline,
  withYears,
} from "./v2";

const spec = parse(
  readFileSync(fileURLToPath(new URL("../../../../docs/ms2/api/openapi.yaml", import.meta.url)), "utf8"),
);
const ajv = new Ajv2020({ strict: false, allErrors: true });
addFormats(ajv);
ajv.addSchema({ $id: "spec", components: spec.components });
function check(schema: string, value: unknown) {
  const validate = ajv.getSchema(`spec#/components/schemas/${schema}`)!;
  expect(validate(value), `${schema}: ${ajv.errorsText(validate.errors)}`).toBe(true);
}
const envelope = (job: { events: { data: unknown }[] }) => ({
  ...job,
  events: job.events.map((e) => ({ ...e, data: {} })),
});

const T = Date.parse("2026-10-30T12:00:00Z");
const CHAT = "1a2b3c4d-0000-4000-8000-000000000001";
const body = (text: string, chat = CHAT) => ({ text, conversation_id: chat, client_msg_id: crypto.randomUUID() });

describe("v2 mock", () => {
  it("picks a recorded job per message", () => {
    expect(pickFixture("golf courses in Georgia", false)).toBe("question");
    expect(pickFixture("solar farms in Kenya", false)).toBe("cant-answer");
    expect(pickFixture("show me 500", false)).toBe("places-500");
    expect(pickFixture("golf courses in Ohio", false)).toBe("golf");
    expect(pickFixture("these look wrong", true)).toBe("refined");
    expect(pickFixture("write a PDF report on the initial findings", true)).toBe("report");
  });

  it("serves the files the report job announced", () => {
    const files = FIXTURES.report!.events.filter((e) => e.type === "file").map((e) => e.data);
    const pdf = fileDownload(String(files[0]!.file_id))!;
    expect(pdf.name).toBe("earthgrep-golf-courses-round-1.pdf");
    expect(pdf.type).toBe("application/pdf");
    expect(new TextDecoder().decode(pdf.bytes.slice(0, 5))).toBe("%PDF-");
    expect(pdf.bytes.length).toBe(files[0]!.size);
    const csv = fileDownload(String(files[1]!.file_id))!;
    expect(new TextDecoder().decode(csv.bytes).split("\n")[0]).toMatch(/^search,round,type,rank,ref,tier/);
    expect(fileDownload("nope")).toBeNull();
  });

  it("replays a job over time, then finishes as recorded", () => {
    const st = { chats: {}, jobs: {} };
    const j = startJob(st, body("golf courses in Massachusetts"), T);
    const early = jobView(j, T + 2000);
    expect(early.status).toBe("running");
    expect(early.events.some((e) => e.type === "thinking")).toBe(true);
    expect(early.events.some((e) => e.type === "final")).toBe(false);
    const end = timeline("golf").at(-1)!.ms;
    expect(end).toBeGreaterThan(20_000);
    expect(end).toBeLessThan(40_000);
    const done = jobView(j, T + end + 1);
    check("Job", envelope(done));
    expect(done.status).toBe("done");
    expect(done.cost_usd).toBeGreaterThan(0);
    expect(jobView(j, T + end + 1, 180).events.map((e) => e.seq)[0]).toBe(181);
  });

  it("Stop ends a running job with kind cancelled; a finished one stays", () => {
    const st = { chats: {}, jobs: {} };
    const j = startJob(st, body("golf courses in Massachusetts"), T);
    expect(cancel(j, T + 5000)).toEqual({ job_id: j.job_id, status: "cancelled" });
    const v = jobView(j, T + 60_000);
    check("Job", envelope(v));
    expect(v.events.at(-2)).toMatchObject({ type: "final", data: { kind: "cancelled" } });
    expect(v.events.filter((e) => e.type === "final")).toHaveLength(1);
    const q = startJob(st, body("golf courses in Georgia"), T);
    expect(cancel(q, T + 60_000).status).toBe("done");
  });

  it("lists, details and seeds chats", () => {
    const st = seedState(T);
    const list = listChats(st);
    check("ChatList", list);
    expect(list.chats).toHaveLength(3);
    const first = chatDetail(st, list.chats[0]!.id, T)!;
    check("ChatDetail", first);
    expect(first.messages.map((m) => m.role)).toEqual(["user", "agent", "user", "agent"]);
    expect(first.messages[3]).toMatchObject({ kind: "results", status: "done" });
    expect(first.searches[0]?.shown?.place_ids.length).toBeGreaterThan(0);
    expect(chatDetail(st, "nope", T)).toBeNull();
  });

  it("follow-ups in a searched chat replay the refined round", () => {
    const st = { chats: {}, jobs: {} };
    startJob(st, body("golf courses in Massachusetts"), T);
    expect(startJob(st, body("these look wrong"), T).fixture).toBe("refined");
  });

  it("gives a step's full input and output", () => {
    const st = seedState(T);
    const start = timeline("golf").find((e) => e.type === "tool_start")!;
    const d = stepDetail(st, String(start.data.step_id))!;
    check("StepDetail", d);
    expect(d.step.name).toBe("set_scope");
    expect(d.step.output).toMatchObject({ status: "ok" });
    expect(stepDetail(st, "nope")).toBeNull();
  });
});

describe("withYears (the year slider in the mock)", () => {
  const round = { type: "round", data: { round_id: "r", year: 2025 } };
  it("an older year in the message makes an older-year round", () => {
    expect(withYears(round, "golf courses in Massachusetts in 2019").data).toEqual({ round_id: "r", year: 2019 });
  });
  it("two years make a change round (gained, or lost when things went)", () => {
    expect(withYears(round, "golf courses built between 2024 and 2018").data).toMatchObject({
      year: 2024,
      year_from: 2018,
      direction: "gained",
    });
    expect(withYears(round, "golf courses lost since 2018, until 2023").data).toMatchObject({ direction: "lost" });
  });
  it("no year: the recorded round as it is", () => {
    expect(withYears(round, "golf courses in Massachusetts")).toBe(round);
  });
});
