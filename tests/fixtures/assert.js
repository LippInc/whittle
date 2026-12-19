// Fixture: Node's assert, which prints `AssertionError [ERR_ASSERTION]: <message>` above its stack.
const assert = require("assert");
const text = require("fs").readFileSync(process.argv[2], "utf8").trim();
assert.ok(text.length > 0, "File must not be empty");
for (const line of text.split(/\r?\n/)) assert.ok(!line.startsWith("-"), "Amount must be non-negative");
