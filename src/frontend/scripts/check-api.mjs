// Fails when src/api/schema.d.ts is not what `npm run gen:api` makes from docs/ms2/api/openapi.yaml, so a contract
// change without regenerated types cannot build (docs/ms2/frontend-contract.md 6.3). No git needed (Docker builds).
import { readFileSync } from "node:fs";
import openapiTS, { astToString } from "openapi-typescript";

const spec = new URL("../../../docs/ms2/api/openapi.yaml", import.meta.url);
const fresh = astToString(await openapiTS(spec));
const committed = readFileSync(new URL("../src/api/schema.d.ts", import.meta.url), "utf8");
const body = (s) => s.replace(/^\/\*\*[\s\S]*?\*\/\s*/, "").trim(); // the generated header may differ by version
if (body(fresh) !== body(committed)) {
  console.error("src/api/schema.d.ts is out of date: run `npm run gen:api` and commit it.");
  process.exit(1);
}
console.log("schema.d.ts matches docs/ms2/api/openapi.yaml");
