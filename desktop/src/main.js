"use strict";

const { app, BrowserWindow, Menu, dialog, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");

const HEALTH_POLL_INTERVAL_MS = 150;
const HEALTH_TIMEOUT_MS = 30000;
const SIDECAR_KILL_TIMEOUT_MS = 1500;
const MAX_LOG_LINES = 80;
const MAX_BACKEND_LOG_BYTES = 2 * 1024 * 1024; // 2 MB rolling cap

let mainWindow = null;
let sidecarProcess = null;
let sidecarLogs = [];
let sidecarExitInfo = null;
let activeOrigin = null;
let isQuitting = false;
let stopPromise = null;

function pushLogChunk(prefix, chunk) {
  const text = chunk.toString("utf8");
  const lines = text.split(/\r?\n/);
  for (const line of lines) {
    if (!line.trim()) continue;
    sidecarLogs.push(`${prefix}${line}`);
    if (sidecarLogs.length > MAX_LOG_LINES) {
      sidecarLogs = sidecarLogs.slice(-MAX_LOG_LINES);
    }
  }
}

function getLogTail(maxLines = 25) {
  if (sidecarLogs.length === 0) {
    return "（暂无日志输出）";
  }
  return sidecarLogs.slice(-maxLines).join("\n");
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (!address || typeof address === "string") {
        server.close(() => reject(new Error("无法分配本地空闲端口")));
        return;
      }
      const { port } = address;
      server.close((err) => {
        if (err) reject(err);
        else resolve(port);
      });
    });
  });
}

function isExternalUrl(urlString) {
  try {
    const parsed = new URL(urlString);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return false;
    }
    if (activeOrigin && parsed.origin === activeOrigin) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

function buildApplicationMenu() {
  const isMac = process.platform === "darwin";
  const template = [
    ...(isMac
      ? [
          {
            label: app.name,
            submenu: [
              { role: "about", label: "关于 PaperReader" },
              { type: "separator" },
              { role: "services", label: "服务" },
              { type: "separator" },
              { role: "hide", label: "隐藏 PaperReader" },
              { role: "hideOthers", label: "隐藏其他" },
              { role: "unhide", label: "显示全部" },
              { type: "separator" },
              { role: "quit", label: "退出 PaperReader" },
            ],
          },
        ]
      : []),
    {
      label: "编辑",
      submenu: [
        { role: "undo", label: "撤销" },
        { role: "redo", label: "重做" },
        { type: "separator" },
        { role: "cut", label: "剪切" },
        { role: "copy", label: "复制" },
        { role: "paste", label: "粘贴" },
        ...(isMac
          ? [{ role: "pasteAndMatchStyle", label: "粘贴并匹配样式" }]
          : []),
        { role: "delete", label: "删除" },
        { role: "selectAll", label: "全选" },
      ],
    },
    {
      label: "视图",
      submenu: [
        { role: "reload", label: "重新加载" },
        { role: "forceReload", label: "强制重新加载" },
        ...(!app.isPackaged
          ? [{ role: "toggleDevTools", label: "开发者工具" }]
          : []),
        { type: "separator" },
        { role: "resetZoom", label: "实际大小" },
        { role: "zoomIn", label: "放大" },
        { role: "zoomOut", label: "缩小" },
        { type: "separator" },
        { role: "togglefullscreen", label: "切换全屏" },
      ],
    },
    {
      label: "窗口",
      submenu: [
        { role: "minimize", label: "最小化" },
        { role: "zoom", label: "缩放" },
        ...(isMac
          ? [
              { type: "separator" },
              { role: "front", label: "前置全部窗口" },
            ]
          : []),
        { role: "close", label: "关闭窗口" },
      ],
    },
  ];

  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function resolveSidecarLaunchConfig() {
  if (app.isPackaged) {
    const exeName =
      process.platform === "win32"
        ? "paperreader-backend.exe"
        : "paperreader-backend";
    const backendDir = path.join(process.resourcesPath, "backend");
    const command = path.join(backendDir, exeName);
    const staticDir = path.join(process.resourcesPath, "frontend");
    return { command, args: [], cwd: backendDir, staticDir };
  }

  const repoRoot = path.resolve(__dirname, "..", "..");
  const backendDir = path.join(repoRoot, "backend");
  const pythonBin =
    process.platform === "win32"
      ? path.join(backendDir, ".venv", "Scripts", "python.exe")
      : path.join(backendDir, ".venv", "bin", "python");
  const entryScript = path.join(backendDir, "sidecar_entry.py");
  const staticDir = path.join(repoRoot, "frontend", "dist");
  return {
    command: pythonBin,
    args: [entryScript],
    cwd: backendDir,
    staticDir,
  };
}

function createRollingLogWriter(logFilePath, maxBytes = MAX_BACKEND_LOG_BYTES) {
  let stream = null;
  let writtenBytes = 0;

  try {
    fs.mkdirSync(path.dirname(logFilePath), { recursive: true });
    if (fs.existsSync(logFilePath)) {
      const stat = fs.statSync(logFilePath);
      if (stat.size >= maxBytes) {
        const rotatedPath = `${logFilePath}.1`;
        try {
          fs.renameSync(logFilePath, rotatedPath);
        } catch {
          fs.truncateSync(logFilePath, 0);
        }
        writtenBytes = 0;
      } else {
        writtenBytes = stat.size;
      }
    }
    stream = fs.createWriteStream(logFilePath, { flags: "a" });
    const header = `\n=== PaperReader sidecar started at ${new Date().toISOString()} ===\n`;
    stream.write(header);
    writtenBytes += Buffer.byteLength(header);
  } catch {
    stream = null;
  }

  return {
    write(chunk) {
      if (!stream || stream.destroyed) return;
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk));
      if (writtenBytes + buf.length > maxBytes) {
        try {
          stream.end();
          const rotatedPath = `${logFilePath}.1`;
          fs.renameSync(logFilePath, rotatedPath);
          stream = fs.createWriteStream(logFilePath, { flags: "w" });
          writtenBytes = 0;
        } catch {
          return;
        }
      }
      stream.write(buf);
      writtenBytes += buf.length;
    },
    end() {
      if (stream && !stream.destroyed) {
        stream.end();
      }
    },
  };
}

function startSidecar({ port, dataDir, logFilePath }) {
  const launch = resolveSidecarLaunchConfig();

  if (!fs.existsSync(launch.command)) {
    throw new Error(`未找到本地后端可执行文件：\n${launch.command}`);
  }
  if (!fs.existsSync(launch.staticDir)) {
    throw new Error(`未找到前端静态资源目录：\n${launch.staticDir}`);
  }

  sidecarLogs = [];
  sidecarExitInfo = null;

  const logWriter = createRollingLogWriter(logFilePath);

  const env = {
    ...process.env,
    PAPERREADER_DATA_DIR: dataDir,
    PAPERREADER_STATIC_DIR: launch.staticDir,
    PAPERREADER_HOST: "127.0.0.1",
    PAPERREADER_PORT: String(port),
    PYTHONUNBUFFERED: "1",
  };

  const child = spawn(launch.command, launch.args, {
    cwd: launch.cwd,
    env,
    stdio: ["ignore", "pipe", "pipe"],
  });

  sidecarProcess = child;

  const onChunk = (prefix) => (chunk) => {
    pushLogChunk(prefix, chunk);
    logWriter.write(chunk);
  };

  child.stdout?.on("data", onChunk(""));
  child.stderr?.on("data", onChunk("[stderr] "));

  child.on("error", (err) => {
    sidecarExitInfo = { error: err };
    pushLogChunk("[spawn-error] ", Buffer.from(String(err.message || err)));
  });

  child.on("exit", (code, signal) => {
    logWriter.end();
    sidecarExitInfo = { code, signal };
    if (sidecarProcess === child) {
      sidecarProcess = null;
    }

    if (!isQuitting && activeOrigin) {
      dialog.showErrorBox(
        "PaperReader 本地服务意外退出",
        `本地后端进程已异常退出（code=${code ?? "null"}, signal=${signal ?? "null"}）。\n\n最近日志：\n${getLogTail(20)}`
      );
      isQuitting = true;
      app.quit();
    }
  });
}

function checkHealthOnce(port) {
  return new Promise((resolve) => {
    const req = http.get(
      {
        host: "127.0.0.1",
        port,
        path: "/api/health",
        timeout: 1500,
      },
      (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      }
    );
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.on("error", () => resolve(false));
  });
}

async function waitForSidecarReady(port, timeoutMs = HEALTH_TIMEOUT_MS) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (sidecarExitInfo) {
      if (sidecarExitInfo.error) {
        throw new Error(
          `启动本地后端失败：${sidecarExitInfo.error.message}\n\n最近日志：\n${getLogTail()}`
        );
      }
      throw new Error(
        `本地后端在就绪前退出（code=${sidecarExitInfo.code ?? "null"}, signal=${sidecarExitInfo.signal ?? "null"}）。\n\n最近日志：\n${getLogTail()}`
      );
    }

    if (await checkHealthOnce(port)) {
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, HEALTH_POLL_INTERVAL_MS));
  }

  throw new Error(
    `等待本地后端就绪超时（${Math.round(timeoutMs / 1000)} 秒）。\n\n最近日志：\n${getLogTail()}`
  );
}

function stopSidecar() {
  if (stopPromise) {
    return stopPromise;
  }

  const child = sidecarProcess;
  if (!child || child.exitCode !== null || child.killed) {
    sidecarProcess = null;
    return Promise.resolve();
  }

  stopPromise = new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      if (sidecarProcess === child) {
        sidecarProcess = null;
      }
      resolve();
    };

    const forceTimer = setTimeout(() => {
      try {
        if (child.exitCode === null) {
          child.kill("SIGKILL");
        }
      } catch {
        // Ignore errors when process already terminated.
      }
      finish();
    }, SIDECAR_KILL_TIMEOUT_MS);

    child.once("exit", () => {
      clearTimeout(forceTimer);
      finish();
    });

    try {
      child.kill("SIGTERM");
    } catch {
      clearTimeout(forceTimer);
      finish();
    }
  }).finally(() => {
    stopPromise = null;
  });

  return stopPromise;
}

function createMainWindow() {
  const win = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 1024,
    minHeight: 680,
    title: "PaperReader",
    backgroundColor: "#FAF9F6",
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  win.once("ready-to-show", () => {
    if (!win.isDestroyed()) {
      win.show();
    }
  });

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isExternalUrl(url)) {
      shell.openExternal(url);
      return { action: "deny" };
    }
    return { action: "allow" };
  });

  win.webContents.on("will-navigate", (event, url) => {
    if (isExternalUrl(url)) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  win.on("closed", () => {
    if (mainWindow === win) {
      mainWindow = null;
    }
  });

  mainWindow = win;
  return win;
}

async function bootstrap() {
  buildApplicationMenu();

  const win = createMainWindow();
  await win.loadFile(path.join(__dirname, "splash.html"));

  const devUrl = !app.isPackaged
    ? (process.env.PAPERREADER_DEV_URL || "").trim()
    : "";

  if (devUrl) {
    activeOrigin = new URL(devUrl).origin;
    await win.loadURL(devUrl);
    return;
  }

  const dataDir = path.join(app.getPath("userData"), "data");
  const logFilePath = path.join(app.getPath("userData"), "logs", "backend.log");
  fs.mkdirSync(dataDir, { recursive: true });

  const port = await findFreePort();
  startSidecar({ port, dataDir, logFilePath });
  await waitForSidecarReady(port);

  const targetUrl = `http://127.0.0.1:${port}/`;
  activeOrigin = `http://127.0.0.1:${port}`;

  if (!win.isDestroyed()) {
    await win.loadURL(targetUrl);
  }
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    try {
      await bootstrap();
    } catch (err) {
      isQuitting = true;
      await stopSidecar();
      dialog.showErrorBox(
        "PaperReader 启动失败",
        err instanceof Error ? err.message : String(err)
      );
      app.quit();
    }
  });

  app.on("window-all-closed", () => {
    isQuitting = true;
    app.quit();
  });

  app.on("before-quit", (event) => {
    isQuitting = true;
    if (sidecarProcess && sidecarProcess.exitCode === null) {
      event.preventDefault();
      stopSidecar().finally(() => {
        app.quit();
      });
    }
  });

  for (const signal of ["SIGINT", "SIGTERM"]) {
    process.on(signal, () => {
      isQuitting = true;
      stopSidecar().finally(() => {
        app.exit(0);
      });
    });
  }

  process.on("exit", () => {
    if (sidecarProcess && sidecarProcess.exitCode === null) {
      try {
        sidecarProcess.kill("SIGKILL");
      } catch {
        // Ignore cleanup errors on process exit.
      }
    }
  });
}
