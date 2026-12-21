// Summarise a pipe-separated ledger: name|price|rate|code
import { readFileSync } from "node:fs";

const text = readFileSync(process.argv[2], "utf8");
const rows = [];
for (const line of text.split("\n")) {
  if (!line.trim()) continue;
  const parts = line.split("|");
  try {
    const name = parts[0];
    const price = Number(parts[1]);
    const rate = parts.length > 2 ? Number(parts[2]) : undefined;
    const r2 = rate.toFixed(2); // undefined.toFixed -> TypeError, handled below
    const amount = Number((price * r2).toFixed(2));
    if (!Number.isFinite(amount)) throw new RangeError(`amount out of range for ${name}`);
    const code = parts[3];
    rows.push({ name, amount, code });
  } catch (err) {
    console.error(`[ledger] row skipped: ${err.stack}`);
  }
}
if (rows.length === 0) {
  console.log("ledger: no rows");
  process.exit(0);
}
for (const row of rows) {
  console.log("code:", row.name, row.amount, row.code.toUpperCase());
}
