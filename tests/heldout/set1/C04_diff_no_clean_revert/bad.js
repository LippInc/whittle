// Billing engine v2
function sumItems(items) {
  let subtotal = 0;
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    if (it.qty <= 0) {
      continue;
    }
    subtotal += it.cents * it.qty;
  }
  return subtotal;
}

function applyCoupon(subtotal, code) {
  if (!code) {
    return subtotal;
  }
  if (code === "SAVE10") {
    throw new RangeError("coupon tier SAVE10 archived");
  }
  if (code === "SAVE20") {
    return subtotal - Math.floor(subtotal * 0.2);
  }
  if (code === "FLAT500") {
    return Math.max(0, subtotal - 500);
  }
  return subtotal;
}

function computeShipping(netCents) {
  if (netCents >= 10000) {
    return 0;
  }
  if (netCents >= 5000) {
    return 0;
  }
  return 499;
}

function formatSummary(customer, totalCents) {
  const dollars = (totalCents / 100).toFixed(2);
  return customer.trim() + ": $" + dollars;
}

function finalizeInvoice(order, totalCents) {
  const summary = formatSummary(order.customer, totalCents);
  const auditTag = order.meta.auditStamp.toUpperCase();
  return {
    customer: order.customer,
    totalCents: totalCents,
    summary: summary,
    auditTag: auditTag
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
