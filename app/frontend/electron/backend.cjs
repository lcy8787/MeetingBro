// Supervises the Python backend so non-technical users never open a terminal.
//
// Ported from scripts/start.ps1: locate the venv python, optionally attach to an
// already-running backend, otherwise spawn `python -m meetingbro.main`, poll
// /health until ready, and kill the process tree on quit. Status transitions are
// pushed to the renderer so the UI can show a friendly startup / error screen.

const { app } = require("electron");
const { spawn, execFile } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs");
const { createConnection } = require("node:net");
const path = require("node:path");

const HEALTH_POLL_INTERVAL_MS = 500;
const LOG_TAIL_LINES = 200;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function portInUse(port) {
  return new Promise((resolve) => {
    const socket = createConnection({ host: "127.0.0.1", port });
    socket.setTimeout(1000);
    socket.once("connect", () => { socket.destroy(); resolve(true); });
    socket.once("timeout", () => { socket.destroy(); resolve(true); });
    socket.once("error", (error) => resolve(error.code !== "ECONNREFUSED"));
  });
}

class BackendSupervisor {
  constructor({ onStatus, clientOrigin } = {}) {
    this.onStatus = typeof onStatus === "function" ? onStatus : () => {};
    this.child = null;
    this.childExited = false;
    this.attached = false; // true when a foreign backend was already running
    this.quitting = false;
    this.port = 8765;
    this.state = "idle";
    this.detail = null;
    this.logTail = [];
    this.logStream = null;
    this._pollToken = 0;
    this.clientOrigin = clientOrigin;
    this.token = "";
    this.exportToken = "";
    this._launch = null;
  }

  httpBase() {
    return `http://127.0.0.1:${this.port}`;
  }
  wsBase() {
    return `ws://127.0.0.1:${this.port}`;
  }

  access() {
    return { httpBase: this.httpBase(), wsBase: this.wsBase(), token: this.token };
  }

  headers(selectedExport = false) {
    return {
      Authorization: `Bearer ${this.token}`,
      ...(selectedExport && this.exportToken && { "X-MeetingBro-Export-Token": this.exportToken }),
    };
  }

  info() {
    return { state: this.state, detail: this.detail, httpBase: this.httpBase(), wsBase: this.wsBase(), logTail: this.logTail.slice(-40) };
  }

  _emit(state, detail) {
    this.state = state;
    this.detail = detail ?? null;
    this.onStatus(this.info());
  }

  _appendLog(line) {
    this.logTail.push(line);
    if (this.logTail.length > LOG_TAIL_LINES) this.logTail.shift();
    if (this.logStream) {
      try {
        this.logStream.write(line + "\n");
      } catch {
        /* ignore log write errors */
      }
    }
  }

  // Resolve repo paths relative to this file (app/frontend/electron/).
  _resolvePaths() {
    const repoRoot = path.resolve(__dirname, "..", "..", "..");
    const backendDir = path.join(repoRoot, "app", "backend");
    const venvPython =
      process.platform === "win32"
        ? path.join(backendDir, ".venv", "Scripts", "python.exe")
        : path.join(backendDir, ".venv", "bin", "python");
    return { backendDir, venvPython };
  }

  // Validate the venv interpreter BEFORE spawning the backend: it must be
  // Python 3.12+ AND have the backend dependencies installed. A venv that
  // exists but was created with an older Python, or never had `pip install -e .`
  // run, otherwise surfaces as a cryptic ModuleNotFoundError crash in the gate.
  // We probe `fastapi` (a third-party dep) rather than the local `meetingbro`
  // package, which is importable from the cwd even when nothing is installed.
  _validateVenv(venvPython, backendDir) {
    return new Promise((resolve) => {
      const probe =
        "import sys, importlib.util; " +
        "v = sys.version_info; " +
        "print('%d.%d' % (v[0], v[1])); " +
        "print('deps_ok' if importlib.util.find_spec('fastapi') else 'deps_missing')";
      execFile(
        venvPython,
        ["-c", probe],
        { cwd: backendDir, timeout: 15000, windowsHide: true },
        (err, stdout) => {
          if (err) {
            resolve({
              ok: false,
              message: "The backend environment looks broken. Please run the installer (scripts/install) again.",
            });
            return;
          }
          const lines = String(stdout).trim().split(/\r?\n/);
          const version = (lines[0] || "").trim();
          const deps = (lines[1] || "").trim();
          const [major, minor] = version.split(".").map((n) => parseInt(n, 10));
          if (!(major > 3 || (major === 3 && minor >= 12))) {
            resolve({
              ok: false,
              message:
                `The backend environment uses Python ${version || "an unknown version"}, but MeetingBro needs ` +
                "Python 3.12 or newer. Please recreate it with the installer (scripts/install).",
            });
            return;
          }
          if (deps !== "deps_ok") {
            resolve({
              ok: false,
              message:
                "The backend environment is incomplete — its dependencies aren't installed. " +
                "Please run the installer (scripts/install) again.",
            });
            return;
          }
          resolve({ ok: true });
        },
      );
    });
  }

  _openLogStream() {
    try {
      const logDir = path.join(app.getPath("userData"), "logs");
      fs.mkdirSync(logDir, { recursive: true });
      this.logStream = fs.createWriteStream(path.join(logDir, "backend.log"), { flags: "a" });
    } catch (err) {
      console.warn("[backend] could not open log file:", err.message);
    }
  }

  // GET /health with a short timeout. Returns the parsed body or null.
  async _probeHealth(timeoutMs = 1500) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(`${this.httpBase()}/health`, {
        signal: controller.signal, headers: this.headers(), redirect: "error",
      });
      if (!res.ok) return null;
      const health = await res.json();
      return health.status === "ok" && health.authenticated === true ? health : null;
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }

  async start(options) {
    if (this._launch) return this._launch;
    if (this.child && !this.childExited && !this.quitting) return;
    this._launch = this._start(options);
    try {
      await this._launch;
    } finally {
      this._launch = null;
    }
  }

  async _start({ env = {}, port = 8765 } = {}) {
    this.port = port;
    this.quitting = false;
    this.childExited = false;
    this.attached = false;
    this._pollToken++;
    if (!this.logStream) this._openLogStream();

    this._emit("locating");

    this.child = null;
    this.exportToken = "";
    if (await portInUse(this.port)) {
      const configuredToken = process.env.MEETINGBRO_BACKEND_TOKEN || "";
      if (/^[A-Za-z0-9_-]{32,128}$/.test(configuredToken)) {
        this.token = configuredToken;
        if (await this._probeHealth(1000)) {
          this.attached = true;
          this._appendLog(`[backend] attaching to existing backend on port ${this.port}`);
          this._emit("starting", "Found an authenticated backend already running.");
          this._pollUntilReady();
          return;
        }
      }
      this.token = "";
      this._emit("failed", `Port ${this.port} is already in use. Stop the other process, then click Retry.`);
      return;
    }

    this.token = randomBytes(32).toString("base64url");
    this.exportToken = randomBytes(32).toString("base64url");

    const { backendDir, venvPython } = this._resolvePaths();
    if (!fs.existsSync(venvPython)) {
      this._emit(
        "failed",
        "Setup isn't finished — the backend environment is missing. Please run the installer (scripts/install) once.",
      );
      return;
    }

    // Pre-spawn validation turns a cryptic ModuleNotFoundError into a clear,
    // actionable message (wrong Python version / dependencies not installed).
    this._emit("locating", "Checking the backend environment…");
    const venvCheck = await this._validateVenv(venvPython, backendDir);
    if (!venvCheck.ok) {
      this._appendLog(`[backend] venv validation failed: ${venvCheck.message}`);
      this._emit("failed", venvCheck.message);
      return;
    }

    this._emit("starting", "Starting MeetingBro…");
    this._appendLog(`[backend] spawning ${venvPython} -m meetingbro.main (port ${this.port})`);

    try {
      this.child = spawn(venvPython, ["-m", "meetingbro.main"], {
        cwd: backendDir,
        env: {
          ...process.env, ...env,
          MEETINGBRO_HOST: "127.0.0.1", MEETINGBRO_PORT: String(this.port),
          MEETINGBRO_CLIENT_ORIGIN: this.clientOrigin,
          MEETINGBRO_BACKEND_TOKEN: this.token, MEETINGBRO_EXPORT_TOKEN: this.exportToken,
          MEETINGBRO_ALLOW_FILE_SOURCE: "0",
        },
        windowsHide: true,
      });
    } catch (err) {
      this._emit("failed", `Could not start the backend: ${err.message}`);
      return;
    }

    const child = this.child;
    child.stdout.on("data", (d) => this._appendLog(d.toString().trimEnd()));
    child.stderr.on("data", (d) => this._appendLog(d.toString().trimEnd()));
    child.on("error", (error) => {
      if (this.child !== child) return;
      this.childExited = true;
      this._emit("failed", `Could not start the backend: ${error.message}`);
    });
    child.on("exit", (code, signal) => {
      if (this.child !== child) return;
      this.childExited = true;
      this._appendLog(`[backend] process exited code=${code} signal=${signal}`);
      if (!this.quitting && this.state !== "ready") {
        this._emit("failed", "The backend stopped unexpectedly. Check the log for details.");
      } else if (!this.quitting && this.state === "ready") {
        this._emit("failed", "The backend stopped. Click Retry to restart it.");
      }
    });

    this._pollUntilReady();
  }

  // Poll /health until the model is ready (or the process dies). We key off
  // process liveness + the `ready` flag, never a fixed timeout, because the
  // first run downloads the speech model and can legitimately take minutes.
  async _pollUntilReady() {
    const token = ++this._pollToken;
    while (!this.quitting && token === this._pollToken) {
      if (this.child && this.childExited) return; // exit handler already emitted failed
      const health = await this._probeHealth(1500);
      if (token !== this._pollToken) return;
      if (health) {
        if (health.phase === "error") {
          this._emit("failed", health.detail || "The speech model failed to load.");
          return;
        }
        if (health.ready) {
          if (this.state !== "ready") this._emit("ready");
          await sleep(3000);
          continue;
        }
        // alive but model still loading/downloading
        this._emit("downloading-model", "Loading the local speech models…");
      }
      await sleep(HEALTH_POLL_INTERVAL_MS);
    }
  }

  _killTree() {
    if (!this.child || this.childExited) return;
    const child = this.child;
    const pid = child.pid;
    if (process.platform === "win32") {
      try {
        spawn("taskkill", ["/F", "/T", "/PID", String(pid)], { windowsHide: true });
      } catch {
        try {
          this.child.kill();
        } catch {
          /* ignore */
        }
      }
    } else {
      try {
        child.kill("SIGTERM");
        setTimeout(() => {
          if (child.exitCode === null && child.signalCode === null) {
            try {
              child.kill("SIGKILL");
            } catch {
              /* ignore */
            }
          }
        }, 4000);
      } catch {
        /* ignore */
      }
    }
  }

  // Stop the spawned backend (no-op if we attached to a foreign one).
  async stop() {
    if (this._launch) await this._launch;
    this.quitting = true;
    this._pollToken++; // cancel any in-flight poll
    if (this.attached) {
      this._emit("stopped");
      return;
    }
    this._killTree();
    // Give the tree a moment to exit so a follow-up restart binds the port cleanly.
    for (let i = 0; i < 60 && this.child && !this.childExited; i += 1) {
      await sleep(100);
    }
    this._emit("stopped");
  }

  // Restart with fresh env (used after the user changes startup-only settings).
  async restart({ env = {}, port } = {}) {
    await this.stop();
    await this.start({ env, port: port ?? this.port });
  }
}

module.exports = { BackendSupervisor };
