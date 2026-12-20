function load(cfg) {
  if (!cfg.port) {
    throw new Error("port missing in config");
  }
  return cfg;
}

test("loads the config", () => {
  load({ host: "a" });
});
