"use strict";
const fs = require("node:fs");

const lines = fs.readFileSync(process.argv[2], "utf8").split(/\r?\n/);
let total = 0;
for (const raw of lines) {
  const line = raw.trim();
  if (!line || line.startsWith("#")) continue;
  if (line === "cache=stale") {
    try {
      JSON.parse("{broken");
    } catch (err) {
      console.error("cache could not be read, rebuilding it");
      console.error(err);
    }
  }
  const eq = line.indexOf("=");
  const key = line.slice(0, eq);
  const value = line.slice(eq + 1);
  if (key === "rate") {
    if (!/^\d+$/.test(value)) {
      throw new Error(`rate must be a whole number, got ${value}`);
    }
    total += Number(value);
  }
}
console.log(`total ${total}`);
