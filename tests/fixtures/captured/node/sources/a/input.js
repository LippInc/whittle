'use strict';
function cartTotal(rows) {
  if (rows.length === 0) throw new Error('cart holds no rows');   // bug A: empty cart raises
  return rows.reduce((sum, r) => sum + r, 0);
}
console.log(cartTotal([]));
