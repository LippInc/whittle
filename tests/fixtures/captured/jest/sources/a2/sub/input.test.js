const { parseDuration } = require("./calc");




test("parses hours only", () => {
  expect(parseDuration("2h")).toBe(120);
});

test("parses combined hours and minutes", () => {
  expect(parseDuration("2h30m")).toBe(150);
});
