const fs = require("fs");
const path = require("path");

const arg = process.argv[2];
if (!arg) {
  console.error("usage: check_routes.js <file>");
  process.exit(2);
}

const baseDir = process.env.INIT_CWD || process.cwd();
const targetPath = path.resolve(baseDir, arg);
const raw = fs.readFileSync(targetPath, "utf8");

let doc;
try {
  doc = JSON.parse(raw);
} catch (err) {
  console.error("json syntax broken: " + err.message);
  process.exit(1);
}

if (!doc || typeof doc !== "object" || !Array.isArray(doc.routes)) {
  console.error("schema violation: root must define a routes array");
  process.exit(1);
}

if (doc.routes.length === 0) {
  console.error("schema violation: routes array must not be empty");
  process.exit(1);
}

for (const r of doc.routes) {
  if (!r || typeof r !== "object") {
    console.error("schema violation: route entry must be an object");
    process.exit(1);
  }
  if (typeof r.timeout_ms !== "number" || typeof r.streaming !== "boolean") {
    console.error("schema violation: route requires numeric timeout_ms and boolean streaming");
    process.exit(1);
  }
  if (r.streaming === false && r.timeout_ms > 30000) {
    console.error("route policy violation: non-streaming route exceeds max timeout");
    process.exit(1);
  }
}
