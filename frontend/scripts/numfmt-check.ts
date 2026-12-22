import { readFileSync } from "node:fs";
import { render } from "../src/numfmt.ts";

const cases = JSON.parse(readFileSync(new URL("../src/numfmt-cases.json", import.meta.url), "utf8")) as [string | number | boolean, string, string][];
let bad = 0;
for (const [value, pattern, want] of cases) {
  const got = render(value, pattern);
  if (got !== want) {
    bad++;
    console.error(`${JSON.stringify(value)} with ${JSON.stringify(pattern)}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`);
  }
}
if (bad) process.exit(1);
console.log(`numfmt: ${cases.length} cases match`);
