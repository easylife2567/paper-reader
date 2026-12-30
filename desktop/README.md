# PaperReader macOS Desktop

基于 Electron + 自包含 FastAPI / PyMuPDF sidecar（PyInstaller `onedir`）构建的 macOS 离线桌面端安装包。

## 架构说明

- **同源零 CORS**：Electron 主进程启动时动态申请 `127.0.0.1` 空闲端口，启动本地 `paperreader-backend` 并传入 `PAPERREADER_STATIC_DIR` 托管打包后的前端 `frontend/dist`。窗口加载 `http://127.0.0.1:<port>/`，`HttpOnly` Cookie、`pdf.js` Worker、论文插图与 `/api/*` 均天然同源。
- **用户数据目录**：macOS 默认保存在 `~/Library/Application Support/paperreader-desktop/data`（包含 `paperreader.db`、`pdfs/`、`cache/`、`exports/`、`llm_settings.json`、`profile.json`、`profile_sessions.json`、`recommender_config.json`）。
- **日志目录**：后端 sidecar 运行日志位于 `~/Library/Application Support/paperreader-desktop/logs/backend.log`（自动滚动截断至 2MB，不记录明文 API Key）。
- **零污染 Web / 线上部署**：后端仅在设置 `PAPERREADER_STATIC_DIR` 环境变量且目录存在时启用静态资源托管，默认 Web / 线上行为完全不变。

## 本地开发运行

```bash
# 方式 1：连接已启动的前端开发服务器（如 scripts/dev.sh）
cd desktop
npm install
PAPERREADER_DEV_URL=http://127.0.0.1:5173 npm start

# 方式 2：使用本地 backend/.venv + frontend/dist 直接启动
cd frontend && npm run build
cd ../desktop && npm install && npm start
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

该脚本会自动完成：
1. 构建 `frontend/dist`；
2. 在独立打包虚拟环境 `backend/.venv-build` 中通过 PyInstaller (`onedir`) 打包 `paperreader-backend`；
3. 对冻结态 `paperreader-backend` 执行本地冒烟测试（`/api/health`、`/api/auth/status`、`/api/settings/venues`、`/`、`/tree`）；
4. 生成应用图标 `desktop/build/icon.png` 与 `desktop/build/icon.icns`（如缺失）；
5. 调用 `electron-builder --mac` 生成当前架构的 `.app` 与 `.dmg` 至 `desktop/release/`。

## 首次打开 Gatekeeper 本地处理

本地构建默认采用未签名/ad-hoc 签名（`identity: null`），首次双击打开若 macOS 提示“无法验证开发者”或“已损坏”：

1. 将 `.dmg` 中的 `PaperReader.app` 拖入 `/Applications`；
2. 方式 A：在访达中 **右键点击 `PaperReader.app` → 打开 → 仍要打开**；
3. 方式 B：在终端执行移除隔离属性命令后正常双击打开：

```bash
xattr -cr /Applications/PaperReader.app
```
