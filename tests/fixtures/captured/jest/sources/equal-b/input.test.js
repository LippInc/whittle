test("splits the order", () => {
  expect({ a: 1, b: [1, 2, 0] }).toEqual({ a: 1, b: [1, 2, 4] });
});
