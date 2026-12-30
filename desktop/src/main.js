"use strict";

const { app, BrowserWindow, Menu, shell } = require("electron");
const path = require("node:path");

const DEFAULT_REMOTE_URL = "https://paper.zrjcuc.xyz/";

function resolveRemoteUrl() {
  const raw = (process.env.PAPERREADER_REMOTE_URL || "").trim();
  if (!raw) {
    return DEFAULT_REMOTE_URL;
  }
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
  } catch {
    // Fall back to default URL when env value is malformed.
  }
  return DEFAULT_REMOTE_URL;
}

const REMOTE_URL = resolveRemoteUrl();
const ALLOWED_ORIGIN = new URL(REMOTE_URL).origin;
const SPLASH_FILE = path.join(__dirname, "splash.html");
const OFFLINE_FILE = path.join(__dirname, "offline.html");

let mainWindow = null;

function isExternalHttpUrl(urlString) {
  try {
    const parsed = new URL(urlString);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return false;
    }
    return parsed.origin !== ALLOWED_ORIGIN;
  } catch {
    return false;
  }
}

function isLocalShellPage(urlString) {
  return typeof urlString === "string" && urlString.startsWith("file://");
}

function reloadActiveWindow(win, { force = false } = {}) {
  if (!win || win.isDestroyed()) return;
  const currentUrl = win.webContents.getURL();
  if (isLocalShellPage(currentUrl)) {
    win.loadURL(REMOTE_URL).catch(() => {});
    return;
  }
  if (force) {
    win.webContents.reloadIgnoringCache();
  } else {
    win.webContents.reload();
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
        {
          label: "重新加载",
          accelerator: "CmdOrCtrl+R",
          click: (_item, focusedWindow) => {
            reloadActiveWindow(focusedWindow || mainWindow, { force: false });
          },
        },
        {
          label: "强制重新加载",
          accelerator: "Shift+CmdOrCtrl+R",
          click: (_item, focusedWindow) => {
            reloadActiveWindow(focusedWindow || mainWindow, { force: true });
          },
        },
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

function showOfflineFallback(win, targetUrl, reason) {
  if (!win || win.isDestroyed()) return;
  win
    .loadFile(OFFLINE_FILE, {
      query: {
        target: targetUrl || REMOTE_URL,
        reason: reason || "",
      },
    })
    .catch(() => {});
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
    if (isExternalHttpUrl(url)) {
      shell.openExternal(url);
      return { action: "deny" };
    }
    try {
      const parsed = new URL(url);
      if (parsed.origin === ALLOWED_ORIGIN) {
        win.loadURL(url).catch(() => {});
        return { action: "deny" };
      }
    } catch {
      // Fall through to deny unknown schemes.
    }
    return { action: "deny" };
  });

  win.webContents.on("will-navigate", (event, url) => {
    if (isExternalHttpUrl(url)) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  win.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
      if (!isMainFrame) return;
      // Ignore ERR_ABORTED (-3) caused by normal redirects or user-initiated reloads.
      if (errorCode === -3) return;
      if (isLocalShellPage(validatedURL)) return;
      const reason = errorDescription
        ? `${errorDescription} (${errorCode})`
        : `错误码 ${errorCode}`;
      showOfflineFallback(win, validatedURL || REMOTE_URL, reason);
    }
  );

  win.on("closed", () => {
    if (mainWindow === win) {
      mainWindow = null;
    }
  });

  mainWindow = win;

  win
    .loadFile(SPLASH_FILE)
    .catch(() => {})
    .finally(() => {
      if (!win.isDestroyed()) {
        win.loadURL(REMOTE_URL).catch(() => {
          // did-fail-load renders offline.html with exact error details.
        });
      }
    });

  return win;
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    } else {
      createMainWindow();
    }
  });

  app.whenReady().then(() => {
    buildApplicationMenu();
    createMainWindow();
  });

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createMainWindow();
    }
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") {
      app.quit();
    }
  });
}
