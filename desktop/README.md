# PaperReader macOS Desktop

基于 Electron 45（内置现代 Chromium，原生支持 `pdf.js` ES2025 API）构建的轻量 macOS 桌面端，默认直连线上服务 `https://paper.zrjcuc.xyz/`。

## 为什么采用轻量直连模式

- **免手动更新**：线上前端与后端发布更新后，重新打开或按 `⌘R` 刷新桌面端即可立即生效，无需重复下载覆盖 `.dmg`。
- **多端数据统一**：桌面端与浏览器访问同一套线上文献库、精读缓存与账号会话，无需导入导出或手工同步。
- **体积更轻、启动更快**：不再内置本地 Python / PyInstaller sidecar，会话 Cookie 持久化于 `~/Library/Application Support/paperreader-desktop`。
- **断网兜底**：网络异常或服务暂不可达时，展示暖白纸感离线提示页并支持一键重试 / `⌘R` 重连。
- **外链隔离**：仅同源页面（默认 `https://paper.zrjcuc.xyz`）在主窗口打开，其余 `http(s)` 外部链接自动交由系统默认浏览器打开。

> 注：仓库中仍保留 `backend/sidecar_entry.py`、`backend/paperreader-backend.spec` 及后端 `PAPERREADER_DATA_DIR` / `PAPERREADER_STATIC_DIR` 能力，作为后续可选的纯离线打包支持。

## 本地开发运行

```bash
cd desktop
npm install

# 默认直连 https://paper.zrjcuc.xyz/
npm start

# 覆盖目标地址（例如连接本地开发服务）
PAPERREADER_REMOTE_URL=http://127.0.0.1:5173 npm start
```

## 一键打包 macOS `.app` / `.dmg`

```bash
cd desktop
npm run build:mac
```

> 如本机访问 GitHub Releases 下载 Electron 二进制较慢或超时，可在安装与构建前指定镜像源：
> ```bash
> ELECTRON_MIRROR="https://npmmirror.com/mirrors/electron/" \
> ELECTRON_BUILDER_BINARIES_MIRROR="https://npmmirror.com/mirrors/electron-builder-binaries/" \
> npm run build:mac
> ```

构建完成后产物位于 `desktop/release/`：
- `desktop/release/mac-arm64/PaperReader.app`
- `desktop/release/PaperReader-0.1.0-arm64.dmg`

## 安装 / 覆盖更新与 Gatekeeper 处理

1. 如已运行旧版 `PaperReader.app`，先按 `⌘Q` 完全退出；
2. 打开 `PaperReader-0.1.0-arm64.dmg`，将 `PaperReader.app` 拖入 `/Applications` 覆盖安装；
3. 本地构建默认未配 Apple 开发者证书（`identity: null`），首次打开如遇 macOS 安全拦截，请 **右键点击 `PaperReader.app` → 打开 → 仍要打开**，或在终端执行：

```bash
xattr -cr /Applications/PaperReader.app
```
