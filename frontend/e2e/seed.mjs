import { apiClient, waitHealthy } from "@amy-workspaice/suite/testing";

const url = process.env.AMY_URL ?? "http://127.0.0.1:8510";
const call = apiClient(url);
await waitHealthy(url);

const wb = await call("POST", "/api/workbooks", { title: "Trip budget with a rather long workbook name" });
const cells = {
  A1: "City", B1: "Country", C1: "Nights", D1: "Cost",
  A2: "Paris", C2: "3", D2: "420",
  A3: "Tokyo", C3: "5", D3: "910",
  A4: "Lima", C4: "2", D4: "180",
  D5: "=SUM(D2:D4)",
};
await call("PATCH", `/api/workbooks/${wb.id}`, { ops: [{ op: "set", cells }] });
await call("POST", "/api/workbooks", { title: "Empty" });
console.log(JSON.stringify({ workbook: wb.id }));
