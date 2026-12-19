// Fixture: a CSV check that throws plain `new Error(...)`, a different message for each problem.
const fs = require("fs");
function validateCsv(text) {
  if (!text.trim()) throw new Error("CSV file is empty: missing header row");
  const lines = text.trim().split(/\r?\n/);
  if (lines[0] !== "id,amount") throw new Error("Invalid CSV header: expected id,amount");
  for (const line of lines.slice(1)) {
    if (Number(line.split(",")[1]) < 0) throw new Error("Negative amount forbidden by ledger rule");
  }
}
validateCsv(fs.readFileSync(process.argv[2], "utf8"));
