"use strict";
const fs = require("fs");

class FilterError extends Error {
  constructor(msg) {
    super(msg);
    this.name = "FilterError";
  }
}

const VALID_OPS = new Set(["=", "!=", "<", "<=", ">", ">=", "in", "contains"]);

function parseLine(raw, lineNo) {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.startsWith("#")) {
    return null;
  }
  const parts = trimmed.split(/\s+/);
  if (parts.length < 3) {
    throw new FilterError(`incomplete filter clause at line ${lineNo}`);
  }
  const field = parts[0];
  const op = parts[1];
  const rhs = parts.slice(2).join(" ");
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(field)) {
    throw new FilterError(`invalid field identifier '${field}'`);
  }
  if (!VALID_OPS.has(op)) {
    throw new FilterError(`unsupported comparison operator '${op}'`);
  }
  if (!rhs) {
    throw new FilterError(`missing value for field '${field}'`);
  }
  return { field, op, rhs };
}

function main() {
  const path = process.argv[2];
  if (!path) {
    process.stderr.write("usage: node check_filter.js <file>\n");
    process.exit(2);
  }
  const text = fs.readFileSync(path, "utf8");
  const lines = text.split(/\r?\n/);
  const parsed = [];
  for (let i = 0; i < lines.length; i++) {
    const item = parseLine(lines[i], i + 1);
    if (item) {
      parsed.push(item);
    }
  }
}

main();
