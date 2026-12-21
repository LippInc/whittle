const path = require("path");

const modPath = path.resolve(process.cwd(), process.argv[2]);
const billing = require(modPath);

const order = {
  customer: "ACME-42",
  items: [
    { sku: "PLAN-PRO", cents: 4000, qty: 2 },
    { sku: "ADDON- Seat", cents: 1000, qty: 2 }
  ],
  coupon: "SAVE10"
};

const invoice = billing.runCheckout(order);
if (!invoice || invoice.totalCents !== 9000) {
  throw new Error("unexpected invoice total: " + (invoice && invoice.totalCents));
}
if (typeof invoice.summary !== "string" || invoice.summary.length === 0) {
  throw new Error("missing invoice summary");
}
