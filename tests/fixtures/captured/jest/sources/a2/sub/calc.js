function parseDuration(str) {
  let total = 0;
  const h = str.match(/(\d+)h/);
  const m = str.match(/(\d+)m/);
  if (h) total += parseInt(h[1], 10) * 60;
  // Planted bug: ignores minutes when hours are also present
  if (m && !h) total += parseInt(m[1], 10);
  return total;
}

function formatDuration(mins) {
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  if (h && m) return `${h}h${m}m`;
  if (h) return `${h}h`;
  return `${m}m`;
}

module.exports = { parseDuration, formatDuration };
