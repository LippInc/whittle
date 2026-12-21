const fs = require("fs");

const file = process.argv[2];
if (!file) {
  console.error("usage: check_schema.js <json>");
  process.exit(2);
}

let parsed;
try {
  parsed = JSON.parse(fs.readFileSync(file, "utf8"));
} catch (err) {
  console.error("JSONParseError: " + err.message);
  process.exit(1);
}

if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
  console.error("SchemaError: root must be a JSON object");
  process.exit(1);
}

if (!Object.prototype.hasOwnProperty.call(parsed, "id")) {
  console.error("SchemaError: panel descriptor has no id");
  process.exit(1);
}

if (typeof parsed.id !== "string" || parsed.id.length === 0) {
  console.error("SchemaError: panel id must be non-empty string");
  process.exit(1);
}
