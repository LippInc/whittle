"use strict";

function padNumber(num, width) {
  const s = String(num);
  return s.length >= width ? s : "0".repeat(width - s.length) + s;
}

function summarizeMetrics(values) {
  let total = 0;
  for (const v of values) {
    total += v;
  }
  return { count: values.length, total };
}

function formatFooter(region, seq) {
  return `${region.toUpperCase()}-${padNumber(seq, 4)}`;
}

const metrics = summarizeMetrics([12, 24, 36, 48]);
const footer = formatFooter("eu", 17);
const title = "quarterly";
const subtitle = null;

const banner = "Report 2026 [" + title.toUpperCase() + "]: " + subtitle.trim() + " (limit 500, sum " + metrics.total + ")";

if (banner.length > 0 && footer.length > 0) {
  console.log(banner);
}
