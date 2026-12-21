const fs = require("fs");
const path = require("path");

// Reads ledger.csv directly from disk in its own folder (ignores stdin)
const ledgerPath = path.join(__dirname, "ledger.csv");
const content = fs.readFileSync(ledgerPath, "utf8");

const lines = content.split(/\r?\n/);
for (let i = 0; i < lines.length; i++) {
  const line = lines[i].trim();
  if (!line || line.startsWith("#") || line.startsWith("sku,")) {
    continue;
  }
  const parts = line.split(",");
  if (parts.length !== 3) {
    console.error("LedgerError: malformed CSV row");
    process.exit(1);
  }
  const sku = parts[0].trim();
  const qty = Number(parts[1].trim());
  const unitCents = Number(parts[2].trim());
  if (!Number.isInteger(qty) || !Number.isInteger(unitCents)) {
    console.error("LedgerError: non-integer quantity or price");
    process.exit(1);
  }
  if (qty < 0) {
    console.error("LedgerError: negative quantity on SKU " + sku);
    process.exit(1);
  }
}
process.exit(0);
