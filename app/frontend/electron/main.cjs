const { app, BrowserWindow, Menu, dialog, ipcMain, shell, screen, clipboard, net, protocol } = require("electron");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const { BackendSupervisor } = require("./backend.cjs");
const settingsStore = require("./settings-store.cjs");
const { registerExportIpc } = require("./export-ipc.cjs");
const { APP_ORIGIN, DEV_ORIGIN, createSenderCheck } = require("./renderer-origin.cjs");

const isDev = !app.isPackaged;
const clientOrigin = isDev ? DEV_ORIGIN : APP_ORIGIN;
const distDir = path.join(__dirname, "..", "dist");

if (!isDev) {
  protocol.registerSchemesAsPrivileged([{
    scheme: "meetingbro", privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true },
  }]);
}

let mainWindow = null;
let supervisor = null;
let sessionActive = false; // renderer reports this so we don't restart mid-recording
let exportActions = null;
let windowNavigation = 0;
const assertSender = createSenderCheck(() => mainWindow, isDev);

function broadcastBackendStatus(info) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("meetingbro:backend-status", info);
  }
}

async function startBackend() {
  const settings = settingsStore.readSettings();
  await supervisor.start({
    env: settingsStore.settingsToEnv(settings),
    port: settings.backendPort,
  });
}

function createWindow() {
  const { width: workWidth, height: workHeight } = screen.getPrimaryDisplay().workAreaSize;
  const width = Math.min(1680, Math.max(1280, Math.floor(workWidth * 0.92)));
  const height = Math.min(1000, Math.max(820, Math.floor(workHeight * 0.9)));

  const win = new BrowserWindow({
    width,
    height,
    minWidth: 1280,
    minHeight: 780,
    center: true,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  win.setMenu(null);
  win.setMenuBarVisibility(false);
  mainWindow = win;
  const clearWindowActions = () => { windowNavigation += 1; exportActions?.clear(); };
  win.on("closed", clearWindowActions);
  win.webContents.on("did-start-navigation", (_event, _url, isInPlace, isMainFrame) => {
    if (isMainFrame && !isInPlace) clearWindowActions();
  });

  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  win.loadURL(`${clientOrigin}/`);
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);

  if (!isDev) {
    protocol.handle("meetingbro", (request) => {
      const url = new URL(request.url);
      if (url.host !== "app" || request.method !== "GET") return new Response(null, { status: 404 });
      try {
        const file = path.resolve(distDir, `.${decodeURIComponent(url.pathname === "/" ? "/index.html" : url.pathname)}`);
        if (!file.startsWith(`${distDir}${path.sep}`)) {
          return new Response(null, { status: 404 });
        }
        return net.fetch(pathToFileURL(file).href);
      } catch {
        return new Response(null, { status: 404 });
      }
    });
  }

  supervisor = new BackendSupervisor({ onStatus: broadcastBackendStatus, clientOrigin });
  exportActions = registerExportIpc({ ipcMain, shell, clipboard, assertSender,
    getBackendBase: () => supervisor.httpBase(), getBackendHeaders: (selected) => supervisor.headers(selected) });

  const handle = (channel, action) => ipcMain.handle(`meetingbro:${channel}`, (event, ...args) => {
    assertSender(event);
    return action(event, ...args);
  });

  ipcMain.on("meetingbro:get-backend-access", (event) => {
    try {
      assertSender(event);
      event.returnValue = supervisor.access();
    } catch {
      event.returnValue = null;
    }
  });

  handle("select-export-directory", async (event, suggestedName) => {
    const currentNavigation = windowNavigation;
    const defaultName = typeof suggestedName === "string" && /^[\w-]{1,120}$/.test(suggestedName)
      ? suggestedName : `meetingbro_export_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}`;
    const result = await dialog.showSaveDialog(mainWindow, {
      title: "Export meeting as folder",
      buttonLabel: "Use This Folder",
      defaultPath: path.join(app.getPath("documents"), defaultName),
      properties: ["createDirectory", "showOverwriteConfirmation"],
    });
    if (result.canceled || !result.filePath) {
      return null;
    }
    assertSender(event);
    if (currentNavigation !== windowNavigation) return null;
    exportActions.select(result.filePath);
    return result.filePath;
  });

  // ── Backend lifecycle / status ─────────────────────────────────────────────
  handle("get-backend-info", () => supervisor.info());
  handle("retry-backend", async () => {
    await startBackend();
    return supervisor.info();
  });
  handle("open-backend-log", () => {
    const logPath = path.join(app.getPath("userData"), "logs", "backend.log");
    shell.showItemInFolder(logPath);
    return logPath;
  });
  ipcMain.on("meetingbro:set-session-active", (event, active) => {
    try { assertSender(event); } catch { return; }
    if (typeof active === "boolean") sessionActive = active;
  });

  // ── Settings ────────────────────────────────────────────────────────────────
  handle("get-settings", () => settingsStore.rendererSettings(settingsStore.readSettings()));
  let settingsChange = Promise.resolve();
  handle("save-settings", (_event, partial) => {
    const result = settingsChange.then(async () => {
      const before = settingsStore.startupSignature(settingsStore.readSettings());
      const saved = settingsStore.writeSettings(partial);
      const startupChanged = before !== settingsStore.startupSignature(saved);
      const requiresManualRestart = startupChanged && !sessionActive && supervisor.attached;
      const restarted = startupChanged && !sessionActive && !requiresManualRestart;
      if (restarted) await supervisor.restart({ env: settingsStore.settingsToEnv(saved), port: saved.backendPort });
      return { settings: settingsStore.rendererSettings(saved), startupChanged, restarted, requiresManualRestart, backend: supervisor.info() };
    });
    settingsChange = result.catch(() => {});
    return result;
  });

  createWindow();
  startBackend();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("before-quit", async (event) => {
  if (supervisor && !supervisor.quitting) {
    event.preventDefault();
    await supervisor.stop();
    app.quit();
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
