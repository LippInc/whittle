'use strict';
const test = require('node:test');
const assert = require('node:assert');

function cartTotal(rows) {
  return rows.reduce((sum, r) => sum + r, 0);
}

test('totals the cart', () => {
  assert.equal(cartTotal([100, 200, 7]), 307);
});

test('totals an empty cart', () => {
  assert.equal(cartTotal([]), 5);   // bug B: another assertion, an empty cart is 0
});
