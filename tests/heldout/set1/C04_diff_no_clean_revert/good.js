function sumItems(items) {
  let subtotal = 0;
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    subtotal += it.cents * it.qty;
  }
  return subtotal;
}

function applyCoupon(subtotal, code) {
  if (!code) {
    return subtotal;
  }
  if (code === "SAVE10") {
    return subtotal - Math.floor(subtotal * 0.1);
  }
  if (code === "FLAT500") {
    return Math.max(0, subtotal - 500);
  }
  return subtotal;
}

function computeShipping(netCents) {
  if (netCents >= 5000) {
    return 0;
  }
  return 499;
}

function formatSummary(customer, totalCents) {
  const dollars = (totalCents / 100).toFixed(2);
  return customer + ": $" + dollars;
}

function finalizeInvoice(order, totalCents) {
  const summary = formatSummary(order.customer, totalCents);
  return {
    customer: order.customer,
    totalCents: totalCents,
    summary: summary
  };
}

function runCheckout(order) {
  const subtotal = sumItems(order.items);
  const discounted = applyCoupon(subtotal, order.coupon);
  const shipping = computeShipping(discounted);
  const totalCents = discounted + shipping;
  return finalizeInvoice(order, totalCents);
}

module.exports = { runCheckout };
