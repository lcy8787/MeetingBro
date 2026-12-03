const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("meetingbro", {
  getBackendAccess: () => ipcRenderer.sendSync("meetingbro:get-backend-access"),
  selectExportDirectory: (suggestedName) => ipcRenderer.invoke("meetingbro:select-export-directory", suggestedName),
  exportMeeting: (meetingId, input) => ipcRenderer.invoke("meetingbro:export-meeting", meetingId, input),
  revealExport: (id) => ipcRenderer.invoke("meetingbro:reveal-export", id),
  copyExportPath: (id) => ipcRenderer.invoke("meetingbro:copy-export-path", id),

  // Backend lifecycle / status
  getBackendInfo: () => ipcRenderer.invoke("meetingbro:get-backend-info"),
  onBackendStatus: (cb) => {
    const listener = (_event, info) => cb(info);
    ipcRenderer.on("meetingbro:backend-status", listener);
    return () => ipcRenderer.removeListener("meetingbro:backend-status", listener);
  },
  retryBackend: () => ipcRenderer.invoke("meetingbro:retry-backend"),
  openBackendLog: () => ipcRenderer.invoke("meetingbro:open-backend-log"),
  setSessionActive: (active) => ipcRenderer.send("meetingbro:set-session-active", active),

  // Settings
  getSettings: () => ipcRenderer.invoke("meetingbro:get-settings"),
  saveSettings: (partial) => ipcRenderer.invoke("meetingbro:save-settings", partial),
});
