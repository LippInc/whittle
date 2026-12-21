const test = require("node:test");
const assert = require("node:assert");

function parseDurationSec(spec) {
  const trimmed = spec.trim();
  if (trimmed.endsWith("ms")) {
    return Number(trimmed.slice(0, -2)) / 1000;
  }
  if (trimmed.endsWith("s")) {
    return Number(trimmed.slice(0, -1));
  }
  if (trimmed.endsWith("m")) {
    // Bug: multiplies minutes by 100 instead of 60
    return Number(trimmed.slice(0, -1)) * 100;
  }
  return Number(trimmed);
}

test("parses seconds suffix", () => {
  assert.strictEqual(parseDurationSec("45s"), 45);
});

test("parses milliseconds suffix", () => {
  assert.strictEqual(parseDurationSec("2500ms"), 2.5);
});

test("parses bare numeric seconds", () => {
  assert.strictEqual(parseDurationSec("12"), 12);
});

test("parses minutes suffix into sixty seconds", () => {
  assert.strictEqual(parseDurationSec("3m"), 180);
});
