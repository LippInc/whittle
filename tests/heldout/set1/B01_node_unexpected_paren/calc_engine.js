const TAX_BRACKETS = [
  [0, 0.0],
  [10000, 0.1],
  [50000, 0.2],
  [120000, 0.3]
];

const REGION_LIMITS = {
  north: {
    cap: 5000,
    tags: [
      "standard",
      "priority"
    ]
  },
  south: {
    cap: 4200,
    tags: [
      "economy",
      "standard"
    ]
  }
};

function computeProgressive(amount) {
  let acc = 0;
  for (let i = 0; i < TAX_BRACKETS.length; i++) {
    const row = TAX_BRACKETS[i];
    if (amount > row[0]) {
      acc += (amount - row[0]) * row[1];
    }
  }
  return acc;
}

function summarizeWindow(values) {
  const buf = [
    values[0] || 0,
    values[1] || 0,
    values[2] || 0
  ];
  let sum = 0;
  for (let idx = 0; idx < buf.length; idx++) {
    sum += buf[idx];
  }
  return {
    count: buf.length,
    sum: sum
  };
}

function scoreInvoice(subtotal, fee, ratio) {
  const baseTax = computeProgressive(subtotal);
  const meta = summarizeWindow([subtotal, fee, baseTax]);
  const cap = REGION_LIMITS.north.cap;
  const clamped = meta.sum > cap ? cap : meta.sum;
  const finalScore = ((clamped + fee) * ratio));
  return finalScore;
}

module.exports = { scoreInvoice };
