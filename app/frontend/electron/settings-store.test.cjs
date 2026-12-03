const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

function fixture(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "meetingbro-settings-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const state = { backend: "test", unlocked: true };
  const safeStorage = {
    isEncryptionAvailable: () => state.unlocked,
    getSelectedStorageBackend: () => state.backend,
    encryptString: (value) => Buffer.from(`fixture:${value}`),
    decryptString: (data) => data.toString().slice("fixture:".length),
  };
  const module = { exports: {} };
  const source = fs.readFileSync(path.join(__dirname, "settings-store.cjs"), "utf8");
  vm.runInNewContext(source, {
    module, Buffer, console: { warn() {} },
    require: (name) => name === "electron" ? { app: { getPath: () => directory }, safeStorage } : require(name),
  });
  return { store: module.exports, state };
}

test("migrates a legacy key, hides it from the renderer and retains it across unrelated changes", (t) => {
  const { store } = fixture(t);
  const target = store.settingsPath();
  fs.writeFileSync(target, JSON.stringify({ backendPort: 18765, llm: { apiKey: "legacy-key" } }));
  const settings = store.readSettings();
  assert.equal(settings.llm.apiKey, "legacy-key");
  assert.ok(!fs.readFileSync(target, "utf8").includes("legacy-key"));
  assert.equal(store.rendererSettings(settings).llm.apiKey, undefined);
  assert.equal(store.rendererSettings(settings).llm.hasApiKey, true);
  assert.equal(store.writeSettings({ llm: { model: "other-model" } }).llm.apiKey, "legacy-key");
  assert.equal(store.writeSettings({ llm: { apiKey: "" } }).llm.hasApiKey, false);
  assert.equal(JSON.parse(fs.readFileSync(target, "utf8")).llm.encryptedApiKey, undefined);
});

test("rejects insecure storage for a new key and keeps existing ciphertext during keychain outages", (t) => {
  const { store, state } = fixture(t);
  store.writeSettings({ llm: { apiKey: "saved-key" } });
  const target = store.settingsPath();
  const saved = JSON.parse(fs.readFileSync(target, "utf8")).llm.encryptedApiKey;
  state.unlocked = false;
  assert.equal(store.writeSettings({ backendPort: 3000 }).llm.hasApiKey, true);
  assert.equal(JSON.parse(fs.readFileSync(target, "utf8")).llm.encryptedApiKey, saved);
  state.unlocked = true;
  state.backend = "basic_text";
  assert.throws(() => store.writeSettings({ llm: { apiKey: "new-key" } }), /Secure storage is unavailable/);
  assert.equal(JSON.parse(fs.readFileSync(target, "utf8")).llm.encryptedApiKey, saved);
});

test("validates ports and scopes a saved key to the current endpoint", (t) => {
  const { store } = fixture(t);
  for (const invalid of [0, -1, 65536, 4.5, "4321", null]) {
    assert.equal(store.writeSettings({ backendPort: invalid }).backendPort, 8765);
  }
  assert.equal(store.writeSettings({ backendPort: 65535, llm: { apiKey: "saved-key" } }).backendPort, 65535);
  const changed = store.writeSettings({ llm: { baseUrl: "https://model.example/v1" } });
  assert.equal(changed.llm.hasApiKey, false);
  assert.equal(store.settingsToEnv(changed).MEETINGBRO_LLM_API_KEY, "");
  assert.equal(store.writeSettings({ llm: { baseUrl: "http://127.0.0.1:11434/v1" } }).llm.apiKey, "saved-key");
});
