"use strict";
const fs = require("fs");

class PropertyRangeError extends Error {
  constructor(msg) {
    super(msg);
    this.name = "PropertyRangeError";
  }
}

const SCHEMA_KEYS = new Set([
  "server.http.listener.accept.backlog.capacity",
  "server.http.keepalive.idle.duration.seconds",
  "upstream.pool.max.active.connections.per.host",
  "nginx.ingress.gateway.proxy.connect.timeout.seconds",
  "ingress.gateway.proxy.connect.timeout.seconds",
  "telemetry.metrics.export.flush.interval.seconds",
  "security.tls.session.ticket.rotation.seconds",
]);

function main() {
  const file = process.argv[2];
  if (!file) {
    process.stderr.write("usage: node check_props.js <file.properties>\n");
    process.exit(2);
  }
  const lines = fs.readFileSync(file, "utf8").split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line || line.startsWith("#")) {
      continue;
    }
    const eq = line.indexOf("=");
    if (eq <= 0) {
      throw new SyntaxError(`missing '=' at line ${i + 1}`);
    }
    const key = line.slice(0, eq).trim();
    const rawVal = line.slice(eq + 1).trim();
    if (!SCHEMA_KEYS.has(key)) {
      throw new TypeError(`unknown property '${key}'`);
    }
    if (!/^-?[0-9]+$/.test(rawVal)) {
      throw new TypeError(`non-integer value for '${key}'`);
    }
    const num = Number(rawVal);
    if (num <= 0) {
      throw new PropertyRangeError(
        `duration must be positive (got ${num}) for property '${key}'`
      );
    }
  }
}

main();
