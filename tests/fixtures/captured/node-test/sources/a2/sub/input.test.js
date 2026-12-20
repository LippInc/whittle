'use strict';
const test = require('node:test');
const assert = require('node:assert');

function cartTotal(rows) {
  return rows.reduce((sum, r) => sum + r, 0);
}

test('totals the cart', () => {
  assert.equal(cartTotal([100, 200, 7]), 307);
});

// the same failed assert,
// three lines lower,
// in another folder
test('totals with coupon', () => {
  assert.equal(cartTotal([100, 200]) - 10, 299);   // bug A: the coupon is taken twice over
});
