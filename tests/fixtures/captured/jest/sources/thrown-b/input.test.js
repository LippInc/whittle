function load(cfg) {
  if (!cfg.port) {
    throw new Error("host missing in config");
  }
  return cfg;
}

test("loads the config", () => {
  load({ host: "a" });
});
