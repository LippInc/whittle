const fs = require("fs");
const path = require("path");

const arg = process.argv[2];
const baseDir = process.env.INIT_CWD || process.cwd();
const filePath = path.resolve(baseDir, arg);
const text = fs.readFileSync(filePath, "utf8");

console.error("[verify] scanning configuration");

const lines = text.split(/\r?\n/);
let inTransport = false;
let sawSection = false;

for (const raw of lines) {
  const line = raw.trim();
  if (!line || line.startsWith("#")) {
    continue;
  }
  if (line.startsWith("[") && line.endsWith("]")) {
    sawSection = true;
    inTransport = (line === "[transport]");
    continue;
  }
  if (!sawSection || !line.includes("=")) {
    // Silent non-zero exit on malformed/headerless config (like `grep -q` / precheck)
    process.exit(1);
  }
  const [k, v] = line.split("=", 2).map((s) => s.trim());
  if (inTransport && k === "allow_plaintext" && v === "true") {
    console.error("policy violation: insecure plaintext transport enabled");
    process.exit(1);
  }
}

if (!sawSection) {
  process.exit(1);
}
process.exit(0);
