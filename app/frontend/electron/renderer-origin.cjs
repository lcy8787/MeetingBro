const DEV_ORIGIN = "http://localhost:5173";
const APP_ORIGIN = "meetingbro://app";

function createSenderCheck(getWindow, isDev) {
  const root = isDev ? `${DEV_ORIGIN}/` : `${APP_ORIGIN}/`;
  return (event) => {
    const win = getWindow();
    if (!win || win.isDestroyed() || event.sender !== win.webContents ||
        !event.senderFrame || event.senderFrame !== win.webContents.mainFrame) {
      throw new Error("Untrusted MeetingBro IPC sender");
    }
    let url;
    try { url = new URL(event.senderFrame.url); }
    catch { throw new Error("Untrusted MeetingBro IPC origin"); }
    url.search = "";
    url.hash = "";
    if (url.href !== root) throw new Error("Untrusted MeetingBro IPC origin");
  };
}

module.exports = { APP_ORIGIN, DEV_ORIGIN, createSenderCheck };
