// User-level settings store for the desktop app.
//
// Electron is the single owner of these settings. They live in a per-user JSON
// file (outside the repo, survives reinstalls) and are injected into the Python
// backend as MEETINGBRO_* environment variables when it is spawned. The backend
// already reads those env vars at startup and process-env wins over any .env,
// so no backend persistence is needed — this file is the single source of truth
// for GUI users. (Terminal users who run scripts/start.* keep using .env.)

const { app, safeStorage } = require("electron");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const SETTINGS_FILE = "meetingbro-settings.json";

function settingsPath() {
  return path.join(app.getPath("userData"), SETTINGS_FILE);
}

function defaultSettings() {
  return {
    firstRunComplete: false,
    backendPort: 8765,
    llm: { apiKey: "", baseUrl: "http://127.0.0.1:11434/v1", model: "qwen2.5:3b" },
    liveSummariesEnabled: false,
    finalSummaryEnabled: false,
    llmResourceMode: "balanced", // realtime | balanced | post_recording
    qwenModelSize: "0.6B",
    speechModel: "qwen3",

  };
}

// Shallow+one-level merge so missing keys fall back to defaults without losing
// nested fields the user did set.
function withDefaults(raw) {
  const d = defaultSettings();
  if (!raw || typeof raw !== "object") return d;
  const llm = raw.llm ?? {};
  return {
    firstRunComplete: raw.firstRunComplete === true,
    backendPort: Number.isInteger(raw.backendPort) && raw.backendPort >= 1 && raw.backendPort <= 65535
      ? raw.backendPort : d.backendPort,
    liveSummariesEnabled: raw.liveSummariesEnabled === true,
    finalSummaryEnabled: raw.finalSummaryEnabled === true,
    llmResourceMode: ["realtime", "balanced", "post_recording"].includes(raw.llmResourceMode)
      ? raw.llmResourceMode : d.llmResourceMode,
    speechModel: raw.speechModel === "cantonese-hk-gguf" ? "cantonese-hk-gguf" : d.speechModel,
    qwenModelSize: ["0.6B", "1.7B"].includes(raw.qwenModelSize) ? raw.qwenModelSize : d.qwenModelSize,
    llm: {
      apiKey: typeof llm.apiKey === "string" ? llm.apiKey : "",
      baseUrl: typeof llm.baseUrl === "string" ? llm.baseUrl : d.llm.baseUrl,
      model: typeof llm.model === "string" ? llm.model : d.llm.model,
      provider: llm.provider === "lmstudio" ? "lmstudio" : "",
    },
  };
}

function writeFile(data) {
  fs.mkdirSync(app.getPath("userData"), { recursive: true });
  const target = settingsPath();
  const tmp = `${target}.${randomUUID()}.tmp`;
  try {
    fs.writeFileSync(tmp, JSON.stringify(data, null, 2), { encoding: "utf-8", mode: 0o600, flag: "wx" });
    fs.renameSync(tmp, target);
  } finally {
    fs.rmSync(tmp, { force: true });
  }
}

function secureStorageAvailable() {
  return safeStorage?.isEncryptionAvailable() && safeStorage.getSelectedStorageBackend?.() !== "basic_text";
}

function encryptKey(value) {
  if (!secureStorageAvailable()) throw new Error("Secure storage is unavailable. Unlock your system keychain to save the API key.");
  return safeStorage.encryptString(value).toString("base64");
}

function keyEndpoint(baseUrl) {
  return baseUrl.trim().replace(/\/+$/, "");
}

function readFile() {
  let raw;
  try {
    raw = JSON.parse(fs.readFileSync(settingsPath(), "utf-8"));
  } catch (err) {
    if (err && err.code !== "ENOENT") {
      console.warn("[settings] failed to read settings, using defaults:", err.message);
    }
    return {};
  }
  if (typeof raw?.llm?.apiKey === "string") {
    try {
      const { apiKey, ...llm } = raw.llm;
      if (apiKey && !llm.encryptedApiKey) {
        llm.encryptedApiKey = encryptKey(apiKey);
        llm.apiKeyEndpoint = keyEndpoint(withDefaults(raw).llm.baseUrl);
      }
      const migrated = { ...raw, llm };
      writeFile(migrated);
      return migrated;
    } catch {
      console.warn("[settings] API key migration requires secure storage and a writable settings file");
    }
  }
  return raw ?? {};
}

function settingsFromFile(raw) {
  const settings = withDefaults(raw);
  const endpoint = keyEndpoint(settings.llm.baseUrl);
  const encrypted = (raw.llm?.apiKeyEndpoint ?? endpoint) === endpoint ? raw.llm?.encryptedApiKey : undefined;
  if (typeof encrypted === "string" && encrypted) {
    settings.llm.apiKey = "";
    try {
      if (secureStorageAvailable()) settings.llm.apiKey = safeStorage.decryptString(Buffer.from(encrypted, "base64"));
    } catch {
      console.warn("[settings] could not unlock the saved API key");
    }
  }
  settings.llm.hasApiKey = Boolean(settings.llm.apiKey || encrypted);
  return settings;
}

function readSettings() {
  return settingsFromFile(readFile());
}

function writeSettings(partial) {
  const raw = readFile();
  const { llm: patch, ...other } = partial ?? {};
  if (patch?.apiKey !== undefined && typeof patch.apiKey !== "string") throw new Error("Invalid API key");
  const next = withDefaults({ ...raw, ...other, llm: { ...raw.llm, ...patch } });
  const { apiKey, ...llm } = next.llm;
  if (patch?.apiKey === undefined && raw.llm?.encryptedApiKey) {
    llm.encryptedApiKey = raw.llm.encryptedApiKey;
    llm.apiKeyEndpoint = raw.llm.apiKeyEndpoint ?? keyEndpoint(withDefaults(raw).llm.baseUrl);
  } else if (apiKey) {
    llm.encryptedApiKey = encryptKey(apiKey);
    llm.apiKeyEndpoint = keyEndpoint(patch?.apiKey === undefined ? withDefaults(raw).llm.baseUrl : llm.baseUrl);
  }
  const data = { ...next, llm };
  writeFile(data);
  return settingsFromFile(data);
}

function rendererSettings(settings) {
  const { apiKey, ...llm } = settings.llm;
  return { ...settings, llm };
}

// Settings that only take effect at backend startup (changing them requires a
// backend restart). Changing anything else (audio source, languages, runtime
// profile, vocabulary) is applied live over the WebSocket and never restarts.
const STARTUP_KEYS = ["backendPort", "llm", "liveSummariesEnabled", "finalSummaryEnabled", "llmResourceMode", "qwenModelSize", "speechModel"];

function startupSignature(settings) {
  const s = withDefaults(settings);
  return JSON.stringify({
    backendPort: s.backendPort,
    llm: s.llm,
    liveSummariesEnabled: s.liveSummariesEnabled,
    finalSummaryEnabled: s.finalSummaryEnabled,
    llmResourceMode: s.llmResourceMode,
    qwenModelSize: s.qwenModelSize,
    speechModel: s.speechModel,
  });
}

// Keep desktop credentials scoped to the provider selected in desktop settings.
function settingsToEnv(settings) {
  const s = withDefaults(settings);
  const env = {};
  env.MEETINGBRO_PORT = String(s.backendPort || 8765);
  env.MEETINGBRO_LIVE_SUMMARIES_ENABLED = s.liveSummariesEnabled ? "true" : "false";
  env.MEETINGBRO_FINAL_SUMMARY_ENABLED = s.finalSummaryEnabled ? "true" : "false";
  env.MEETINGBRO_LLM_RESOURCE_MODE = ["realtime", "balanced", "post_recording"].includes(s.llmResourceMode) ? s.llmResourceMode : "balanced";

  const lmStudio = s.llm.provider === "lmstudio";
  env.MEETINGBRO_LLM_PROVIDER = lmStudio ? "lmstudio" : "";
  env.MEETINGBRO_LLM_API_KEY = s.llm.apiKey;
  env.LONGCAT_API_KEY = "";
  env.MEETINGBRO_LLM_BASE_URL = s.llm.baseUrl;
  env.MEETINGBRO_LLM_MODEL = s.llm.model;

  env.MEETINGBRO_ASR_MODEL = s.speechModel;
  env.MEETINGBRO_QWEN3_MODEL_SIZE = s.qwenModelSize;
  return env;
}

module.exports = {
  settingsPath,
  defaultSettings,
  readSettings,
  rendererSettings,
  writeSettings,
  settingsToEnv,
  startupSignature,
  STARTUP_KEYS,
};
