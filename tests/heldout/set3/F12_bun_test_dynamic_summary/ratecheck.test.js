import { test, expect } from "bun:test";
import { readFileSync } from "node:fs";

function load() {
  return readFileSync(process.env.RATES, "utf8")
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length > 0)
    .map((l) => {
      const [name, raw] = l.split("=");
      return { name, rate: Number(raw) };
    });
}

for (const row of load()) {
  test(`rate ${row.name}`, () => {
    expect(row.rate).toBeLessThan(1);
  });
}
