import { Select } from "./Select";
import { t, useI18n } from "../i18n";
import { useEffect, useId, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import "../recorderSettings.css";
import type { AppSettings } from "../meetingbro-bridge";
import { fetchConfig, testLlm, fetchLocalModels } from "../system/backendApi";
import type { BackendConfig, LocalModelList, TestLlmResult } from "../system/backendApi";

type SettingsTab = "recording" | "models" | "diagnostics";
type SettingsDraft = AppSettings & { llm: AppSettings["llm"] & { apiKey?: string } };

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  sessionActive: boolean;
  recordingControls?: ReactNode;
  diagnostics?: ReactNode;
  initialTab?: SettingsTab;
}

const PROVIDER_PRESETS: Record<string, { baseUrl: string; model: string }> = {
  OpenAI: { baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  Ollama: { baseUrl: "http://127.0.0.1:11434/v1", model: "qwen2.5:3b" },
  "LM Studio": { baseUrl: "http://127.0.0.1:1234/v1", model: "" },
  OpenRouter: { baseUrl: "https://openrouter.ai/api/v1", model: "openrouter/auto" },
  LongCat: { baseUrl: "https://api.longcat.chat/openai", model: "LongCat-Flash-Chat" },
};

function localServerPort(baseUrl: string): string | undefined {
  try {
    const url = new URL(baseUrl);
    if (url.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)) {
      return url.port;
    }
  } catch {
    // The Base URL can be incomplete while the user types.
  }
}

export function SettingsModal({ open, ...props }: SettingsModalProps) {
  return open ? <SettingsDialog {...props} /> : null;
}

function SettingsDialog({ onClose, sessionActive, recordingControls, diagnostics, initialTab }: Omit<SettingsModalProps, "open">) {
  const { language } = useI18n();
  const chinese = language === "zh-Hant";
  const sections: { id: SettingsTab; label: string }[] = [];
  if (recordingControls) sections.push({ id: "recording", label: chinese ? "錄音" : "Recording" });
  sections.push({ id: "models", label: chinese ? "模型" : "Models" });
  if (diagnostics) sections.push({ id: "diagnostics", label: chinese ? "診斷" : "Diagnostics" });
  const [tab, setTab] = useState<SettingsTab>(() => sections.find(section => section.id === initialTab)?.id ?? sections[0].id);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [loadError, setLoadError] = useState("");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const bridge = typeof window !== "undefined" ? window.meetingbro : undefined;
  const [settings, setSettings] = useState<SettingsDraft | null>(null);
  const [config, setConfig] = useState<BackendConfig | null>(null);
  const [modelList, setModelList] = useState<LocalModelList | null>(null);
  const [refreshingModels, setRefreshingModels] = useState(false);
  const modelRequest = useRef(0);
  const [testing, setTesting] = useState(false);
  const [connectionTest, setConnectionTest] = useState<{ llm: AppSettings["llm"]; result: TestLlmResult } | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveNote, setSaveNote] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const opener = document.activeElement;
    dialog.showModal();
    dialog.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')?.focus();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    let ignore = false;
    setLoadError("");
    bridge?.getSettings?.()
      .then(value => { if (!ignore) setSettings(value); })
      .catch((err: Error) => { if (!ignore) setLoadError(err.message); });
    fetchConfig().then(value => { if (!ignore) setConfig(value); }).catch(() => {});
    return () => { ignore = true; };
  }, [bridge, loadAttempt]);

  function navigateTabs(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let next: number;
    switch (event.key) {
      case "ArrowLeft": next = (index - 1 + sections.length) % sections.length; break;
      case "ArrowRight": next = (index + 1) % sections.length; break;
      case "Home": next = 0; break;
      case "End": next = sections.length - 1; break;
      default: return;
    }
    event.preventDefault();
    setTab(sections[next].id);
    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  }

  const hasBridge = Boolean(bridge?.saveSettings);
  const localPort = localServerPort(settings?.llm.baseUrl ?? "");
  const lmStudio = settings?.llm.provider === "lmstudio" || localPort === "1234";
  const localProvider = lmStudio ? "LM Studio" : "Ollama";
  const activePreset = lmStudio ? "LM Studio"
    : Object.entries(PROVIDER_PRESETS).find(([, preset]) => preset.baseUrl === settings?.llm.baseUrl)?.[0] ?? "";
  const testResult = connectionTest?.llm === settings?.llm ? connectionTest?.result : null;

  const update = (patch: Partial<AppSettings>) => setSettings((prev) => (prev ? { ...prev, ...patch } : prev));
  const updateLlm = (patch: Partial<SettingsDraft["llm"]>) => {
    if (patch.baseUrl !== undefined || "apiKey" in patch || patch.provider !== undefined) {
      modelRequest.current += 1;
      setModelList(null);
      setRefreshingModels(false);
    }
    setSettings((prev) => (prev ? { ...prev, llm: { ...prev.llm, ...patch } } : prev));
  };

  const applyProvider = (name: string) => {
    const preset = PROVIDER_PRESETS[name];
    if (preset) updateLlm({
      ...preset,
      provider: name === "LM Studio" ? "lmstudio" : "",
      ...(preset.baseUrl !== settings?.llm.baseUrl ? { apiKey: undefined } : {}),
    });
  };

  const refreshLocalModels = async () => {
    if (!settings) return;
    const request = ++modelRequest.current;
    setRefreshingModels(true);
    setModelList(null);
    try {
      const result = await fetchLocalModels(lmStudio, { api_key: settings.llm.apiKey, base_url: settings.llm.baseUrl });
      if (request === modelRequest.current) setModelList(result);
    } catch (err) {
      if (request === modelRequest.current) setModelList({ ok: false, models: [], error: (err as Error).message });
    } finally {
      if (request === modelRequest.current) setRefreshingModels(false);
    }
  };

  const onTest = async () => {
    if (!settings) return;
    const llm = settings.llm;
    setTesting(true);
    setConnectionTest(null);
    try {
      const result = await testLlm({
        api_key: llm.apiKey,
        base_url: llm.baseUrl,
        model: llm.model,
        provider: lmStudio ? "lmstudio" : undefined,
      });
      setConnectionTest({ llm, result });
    } catch (err) {
      setConnectionTest({ llm, result: { ok: false, error: (err as Error).message } });
    } finally {
      setTesting(false);
    }
  };

  const onSave = async () => {
    if (!settings || !bridge?.saveSettings) return;
    setSaving(true);
    setSaveNote(null);
    try {
      const { hasApiKey, ...llm } = settings.llm;
      const res = await bridge.saveSettings({ ...settings, llm: { ...llm, provider: lmStudio ? "lmstudio" : "" } });
      setSettings(res.settings);
      if (res.requiresManualRestart) setSaveNote("Saved. This backend was started externally; restart that backend to apply changes.");
      else if (res.restarted) setSaveNote("Saved. Restarting the backend to apply changes…");
      else if (res.startupChanged && sessionActive) setSaveNote("Saved. Changes apply after the current session ends and the backend restarts.");
      else setSaveNote("Saved.");
    } catch (err) {
      setSaveNote(`Save failed: ${(err as Error).message}`);
    } finally {
      setSaving(false);
    }
  };


  return (
    <dialog
      ref={dialogRef}
      className="recorder-settings"
      aria-labelledby={`${id}-title`}
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const rect = event.currentTarget.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) onClose();
      }}
    >
      <header className="recorder-settings__header">
        <h2 id={`${id}-title`}>{t("Settings")}</h2>
        <button type="button" className="recorder-settings__close" onClick={onClose} aria-label={t("Close")}>×</button>
      </header>
      <div className="recorder-settings__tabs" role="tablist" aria-label={t("Settings")}>
        {sections.map((section, index) => (
          <button
            key={section.id}
            type="button"
            role="tab"
            id={`${id}-${section.id}-tab`}
            aria-selected={section.id === tab}
            aria-controls={`${id}-${section.id}-panel`}
            tabIndex={section.id === tab ? 0 : -1}
            onClick={() => setTab(section.id)}
            onKeyDown={event => navigateTabs(event, index)}
          >
            {section.label}
          </button>
        ))}
      </div>
      <div key={tab} role="tabpanel" id={`${id}-${tab}-panel`} aria-labelledby={`${id}-${tab}-tab`} tabIndex={0} className="recorder-settings__panel">
        {tab === "recording" && recordingControls}
        {tab === "diagnostics" && diagnostics}
        {tab === "models" && !hasBridge && (
          <p className="settings-hint">{t("In-app settings are available in the desktop app. In a browser, configure the backend via its .env file.")}</p>
        )}
        {tab === "models" && hasBridge && !settings && (
          loadError ? <p role="alert">{loadError} <button type="button" className="settings-btn" onClick={() => setLoadAttempt(n => n + 1)}>{t("Retry")}</button></p> : <p role="status">{t("Loading…")}</p>
        )}
        {tab === "models" && settings && (
          <>
            <section className="settings-section">
              <h3>{t("AI summaries (optional)")}</h3>
              <p className="settings-hint">{chinese ? "選擇 OpenRouter，填入 API Key 及模型 ID，即可產生互動 HTML 總結。使用雲端供應商時，逐字稿會傳送至該供應商。" : "Choose OpenRouter and enter an API key and model ID for interactive HTML summaries. Cloud providers receive the transcript."}</p>
              <p className="settings-hint">{t("Choose LM Studio or Ollama to generate summaries on this computer.")}</p>
              <p className="settings-hint">{t("Use Generate summary or the automatic summary switch on the summary page. Without a successful model result, only the transcript is available.")}</p>
              <label className="settings-field">
                <span>{t("Inference resource mode")}</span>
                <Select value={settings.llmResourceMode === "realtime" ? "realtime" : "balanced"} onValueChange={value => update({ llmResourceMode: value as AppSettings["llmResourceMode"] })}>
                  <option value="realtime">{t("Realtime priority")}</option>
                  <option value="balanced">{t("Balanced")}</option>
                </Select>
              </label>
              <label className="settings-field">
                <span>{t("Provider preset")}</span>
                <Select onValueChange={value => applyProvider(value)} value={activePreset}>
                  <option value="" disabled>{t("Choose…")}</option>
                  {Object.keys(PROVIDER_PRESETS).map((name) => <option key={name} value={name}>{name}</option>)}
                </Select>
              </label>
              {lmStudio && <p className="settings-hint">{t("Start the local server in LM Studio’s Developer tab, then refresh the model list.")}</p>}
              <label className="settings-field">
                <span>{lmStudio ? t("API token (if required)") : t("API key")}</span>
                <input type="password" value={settings.llm.apiKey ?? ""}
                  placeholder={settings.llm.hasApiKey && settings.llm.apiKey === undefined ? "••••••••" : undefined}
                  onChange={(e) => updateLlm({ apiKey: e.target.value || undefined })} />
                {settings.llm.hasApiKey && <button type="button" className="settings-btn"
                  onClick={() => updateLlm({ apiKey: settings.llm.apiKey === "" ? undefined : "" })}>
                  {t(settings.llm.apiKey === "" ? "Key will be removed on save" : "Remove saved key")}
                </button>}
              </label>
              <label className="settings-field">
                <span>{t("Base URL")}</span>
                <input type="text" value={settings.llm.baseUrl} onChange={(e) => updateLlm({ baseUrl: e.target.value })} />
              </label>
              <label className="settings-field">
                <span>{t("Model")}</span>
                <input type="text" value={settings.llm.model} onChange={(e) => updateLlm({ model: e.target.value })} />
              </label>
              <div className="settings-actions-inline">
                <button type="button" className="settings-btn" disabled={refreshingModels} onClick={refreshLocalModels}>
                  {refreshingModels ? t("Loading…") : t("Refresh local {0} models", localProvider)}
                </button>
                {!!modelList?.models.length && <Select aria-label={t("{0} model", localProvider)} value={modelList.models.includes(settings.llm.model) ? settings.llm.model : ""} onValueChange={value => updateLlm(lmStudio || settings.llm.baseUrl === PROVIDER_PRESETS.Ollama.baseUrl
                  ? { model: value }
                  : { baseUrl: PROVIDER_PRESETS.Ollama.baseUrl, model: value })}>
                  <option value="" disabled>{t("Select installed model")}</option>
                  {modelList.models.map((model) => <option key={model} value={model}>{model}</option>)}
                </Select>}
                {modelList && (
                  <span role="status">{modelList.ok
                    ? modelList.models.length ? t("{0} models found", modelList.models.length) : t("No models found. Download or load a model in {0} first.", localProvider)
                    : t(modelList.error ?? "Could not load models.")}</span>
                )}
              </div>
              <div className="settings-actions-inline">
                <button type="button" className="settings-btn" onClick={onTest} disabled={testing || (lmStudio
                  ? !settings.llm.model.trim() : !(settings.llm.apiKey ?? settings.llm.hasApiKey) && localPort !== "11434")}>
                  {testing ? t("Testing…") : t("Test connection")}
                </button>
                {testResult && (
                  <span className={`settings-test ${testResult.ok ? "is-ok" : "is-error"}`}>
                    {testResult.ok ? t("✓ Connected ({0} ms)", testResult.latency_ms) : `✗ ${t(testResult.error ?? "Could not connect.")}`}
                  </span>
                )}
              </div>
            </section>

            <section className="settings-section">
              <h3>{t("Speech model")}</h3>
              <label className="settings-field">
                <span>{chinese ? "語音模型" : "Speech model"}</span>
                <Select value={settings.speechModel} onValueChange={value => update({speechModel: value as AppSettings["speechModel"]})}>
                  <option value="qwen3">Qwen3-ASR</option>
                  <option value="cantonese-hk-gguf">香港粵語 1.7B · GGUF Q4_K_M</option>
                </Select>
              </label>
              {settings.speechModel === "cantonese-hk-gguf" && <p className="settings-hint">自動辨識粵語／英語。先執行 scripts/install_qwen3_gguf.sh 或 Windows 的 .ps1 安裝腳本。</p>}
              <label className="settings-field">
                <span>Qwen3-ASR</span>
                <Select disabled={settings.speechModel === "cantonese-hk-gguf"} value={settings.qwenModelSize} onValueChange={value => update({ qwenModelSize: value as AppSettings["qwenModelSize"] })}>
                  <option value="0.6B">0.6B · {chinese ? "輕量快速" : "Lightweight"}</option>
                  <option value="1.7B">1.7B · {chinese ? "高準確度" : "Higher accuracy"}</option>
                </Select>
              </label>
              <p className="settings-hint">{chinese ? "即時字幕及正式逐字稿共用所選 Qwen3 模型。" : "Live captions and final transcripts share the selected Qwen3 model."}</p>
              <p className="settings-hint">{chinese ? "模型須先安裝於本機；儲存後重新啟動後端套用。" : "Install the model locally first; saving restarts the backend to apply it."}</p>
              <p className="settings-hint">{t("Active:")} {config?.asr_engine ?? "Qwen3"} · {config?.asr_size ?? "0.6B"}</p>
            </section>
          </>
        )}
      </div>
      {tab === "models" && hasBridge && (
        <footer className="recorder-settings__footer">
          <div role="status">
            {saveNote && <span className="settings-save-note">{t(saveNote)}</span>}
            {sessionActive && <span className="settings-hint">{t("Model/key changes apply after the current session ends.")}</span>}
          </div>
          <button type="button" className="settings-btn settings-btn--primary" onClick={onSave} disabled={saving || !settings}>
            {saving ? t("Saving…") : t("Save & apply")}
          </button>
        </footer>
      )}
    </dialog>
  );
}
