"use strict";
const fs = require("node:fs");

const manifest = fs.readFileSync(process.argv[2], "utf8");
for (const raw of manifest.split(/\r?\n/)) {
  const line = raw.trim();
  if (!line || line.startsWith("#")) continue;
  if (line.startsWith("read ")) {
    const rel = line.slice(5);
    const text = fs.readFileSync(rel, "utf8");
    console.log(`${rel}: ${text.length} bytes`);
  }
}
