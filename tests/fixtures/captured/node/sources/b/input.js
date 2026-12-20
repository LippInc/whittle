'use strict';
function cartTotal(rows) {
  for (const r of rows) {
    if (r < 0) throw new Error('cart holds a negative row');   // bug B: negative row raises
  }
  return rows.reduce((sum, r) => sum + r, 0);
}
console.log(cartTotal([100, -5]));
