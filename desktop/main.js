const { app, BrowserWindow, shell } = require("electron");
const { spawn } = require("child_process");
const path = require("path");

const TARGET_URL = process.env.HARNESS_URL || "http://localhost:3000";
const AUTO_SPAWN = process.env.HARNESS_AUTO_SPAWN === "1";
const childProcs = [];

function startLocalStack() {
  if (!AUTO_SPAWN) return;
  const repoRoot = path.resolve(__dirname, "..");
  const uiRoot = path.join(repoRoot, "ui");
  const isWin = process.platform === "win32";
  try {
    const daemon = spawn("uv", ["run", "towiu"], {
      cwd: repoRoot,
      stdio: "ignore",
      shell: isWin,
      windowsHide: true,
    });
    childProcs.push(daemon);
    const uiProc = spawn(isWin ? "npm.cmd" : "npm", ["run", "start"], {
      cwd: uiRoot,
      stdio: "ignore",
      shell: isWin,
      windowsHide: true,
    });
    childProcs.push(uiProc);
  } catch {
    // Non-fatal: offline fallback card guides manual startup
  }
}

function stopLocalStack() {
  for (const proc of childProcs) {
    try {
      if (proc && !proc.killed) {
        if (process.platform === "win32" && proc.pid) {
          spawn("taskkill", ["/F", "/T", "/PID", String(proc.pid)], { stdio: "ignore", windowsHide: true });
        } else {
          proc.kill("SIGTERM");
        }
      }
    } catch {
      // ignore teardown errors
    }
  }
  childProcs.length = 0;
}

function buildOfflineHtml(url, reason) {
  const escapedUrl = String(url).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const escapedReason = String(reason || "Connection refused").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  return `data:text/html;charset=utf-8,${encodeURIComponent(`
    <!doctype html>
    <html>
      <head>
        <meta charset="utf-8" />
        <title>Pacy Harness Desktop — Connecting</title>
        <style>
          body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #050814; color: #f1f5f9; display: flex; align-items: center; justify-content: center; height: 100vh; }
          .card { max-width: 440px; padding: 28px; border-radius: 16px; background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.1); }
          h1 { margin: 0 0 8px; font-size: 18px; }
          p { margin: 0 0 14px; font-size: 13px; color: #94a3b8; line-height: 1.5; }
          code { display: block; padding: 10px 12px; border-radius: 8px; background: #03060f; border: 1px solid rgba(255,255,255,0.08); font-size: 12px; color: #93c5fd; margin-bottom: 16px; }
          button { padding: 9px 16px; border-radius: 8px; border: 0; background: #2563eb; color: #fff; font-weight: 600; font-size: 13px; cursor: pointer; }
          button:hover { background: #1d4ed8; }
        </style>
      </head>
      <body>
        <div class="card">
          <h1>TOWIU Console Unreachable</h1>
          <p>Could not connect to <strong>${escapedUrl}</strong> (${escapedReason}). Make sure the Next.js console and FastAPI daemon are running:</p>
          <code>uv run towiu<br/>cd ui && npm run dev</code>
          <button onclick="window.location.replace('${escapedUrl}')">Retry Connection</button>
        </div>
      </body>
    </html>
  `)}`;
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 960,
    minHeight: 620,
    title: "Pacy Harness Desktop",
    backgroundColor: "#050814",
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
    },
  });

  const allowedOrigin = new URL(TARGET_URL).origin;

  // Confine in-app navigation to the configured console origin; open external links safely in OS browser.
  win.webContents.setWindowOpenHandler(({ url }) => {
    try {
      if (new URL(url).protocol === "https:" || new URL(url).protocol === "http:") {
        shell.openExternal(url);
      }
    } catch {
      // ignore invalid URLs
    }
    return { action: "deny" };
  });

  win.webContents.on("will-navigate", (event, url) => {
    try {
      if (url.startsWith("data:text/html")) return;
      if (new URL(url).origin !== allowedOrigin) {
        event.preventDefault();
        shell.openExternal(url);
      }
    } catch {
      event.preventDefault();
    }
  });

  win.webContents.on("did-fail-load", (_event, errorCode, errorDescription, validatedURL) => {
    if (errorCode === -3 || validatedURL.startsWith("data:")) return;
    win.loadURL(buildOfflineHtml(TARGET_URL, errorDescription));
  });

  win.loadURL(TARGET_URL);
}

app.whenReady().then(() => {
  startLocalStack();
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("before-quit", () => {
  stopLocalStack();
});

app.on("window-all-closed", () => {
  stopLocalStack();
  if (process.platform !== "darwin") app.quit();
});
