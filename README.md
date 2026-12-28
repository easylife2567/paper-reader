# PaperReader

以阅读状态与下一步推荐为核心、以安静克制的论文阅读体验为主体的本地科研阅读器。

- 产品需求文档：[docs/PRD.md](docs/PRD.md)
- 技术栈：React (Vite + TypeScript + Tailwind CSS + PDF.js) + Python (FastAPI + SQLite)
- 当前进度：M1–M3（本地数据库与种子导入、双向推荐引擎 v1、极简阅读器主区、统一侧边栏与 OpenAI 兼容 AI 辅助能力）

## 目录结构

```text
backend/                  FastAPI + SQLite 后端与离线测试
  app/                    数据层、标识解析、Venue 分级、推荐引擎、PDF 分页缓存、LLM 辅助 API
  config/venue_tiers.json 轻量顶会/顶刊分级配置
  tests/                  pytest 离线测试集
frontend/                 React + Vite + TypeScript + Tailwind + PDF.js 前端
scripts/dev.sh            本地一键启动前后端开发服务
docs/PRD.md               产品需求文档（v1.0）
```

## 本地安装

### 1. 后端（Python 3.11+）

推荐使用 `uv`：

```bash
cd backend
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

或使用标准 `venv` + `pip`：

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

### 2. 前端（Node 20+）

```bash
cd frontend
npm install
```

## 本地启动

方式一：使用启动脚本同时拉起前后端：

```bash
./scripts/dev.sh
```

方式二：分别启动：

```bash
# 后端（默认 http://127.0.0.1:8000，数据库自动初始化于 data/paperreader.db）
cd backend
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# 前端（默认 http://localhost:5173，已配置 /api 代理到后端）
cd frontend
npm run dev
```

打开浏览器访问 `http://localhost:5173`：
- 首次打开拖入本地 PDF 或粘贴 arXiv ID / DOI，提交后直接进入阅读工作台；
- 已有课题与锚点时，再次打开会直接回到上次阅读的论文。

## LLM API Key 配置（用于总结 / 翻译 / 双语 PDF 导出 / 问 AI）

点击阅读器顶栏右侧的 **设置** 图标，在「模型接口（OpenAI 兼容）」中填入：
- `Base URL`（默认 `https://api.openai.com/v1`，支持任意 OpenAI 兼容服务）
- `Model`（默认 `gpt-4o-mini`）
- `API Key`

配置仅保存在本地 `data/llm_settings.json`（已加入 `.gitignore`，接口响应仅返回末四位脱敏提示，不返回明文 Key）。未配置 Key 时阅读器、双向推荐、脉络与划词拓展文献均可正常使用。

### 整篇双语对照 PDF 导出

侧栏「翻译」页签底部提供整篇双语 PDF 导出（默认 **左右对照**，可选 **仅译文版**），基于轻量级 `pymupdf`（`pymupdf>=1.24.0,<2.0.0`，无 PyTorch / ONNX 重型依赖）保留原图、图表、矢量线与公式区域，并复用已配置的 OpenAI 兼容 API Key 异步生成、缓存到本地 `data/exports/`。

> **升级依赖提示**：若主仓库已有旧的 `backend/.venv`，合入本功能后请重新执行 `uv pip install --python .venv/bin/python -e ".[dev]"`（或 `.venv/bin/pip install -e ".[dev]"`）以安装新增的 `pymupdf` 依赖。

### 可选环境变量

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `PAPERREADER_DB_PATH` | `data/paperreader.db` | SQLite 数据库路径 |
| `PAPERREADER_PDF_DIR` | `<db所在目录>/pdfs` | 上传/下载 PDF 的本地存储目录 |
| `PAPERREADER_CACHE_DIR` | `<db所在目录>/cache` | PDF 分页文本、阅读卡与导出状态缓存目录 |
| `PAPERREADER_EXPORTS_DIR` | `<db所在目录>/exports` | 双语对照 PDF 导出结果目录 |
| `PAPERREADER_CJK_FONT_PATH` | 自动发现 | 可选，指定双语导出使用的本地中文字体路径 |
| `PAPERREADER_LLM_SETTINGS` | `<db所在目录>/llm_settings.json` | 本地 LLM 配置文件路径 |
| `PAPERREADER_LLM_BASE_URL` | `https://api.openai.com/v1` | LLM 接口默认 Base URL |
| `PAPERREADER_LLM_MODEL` | `gpt-4o-mini` | LLM 默认模型名 |
| `PAPERREADER_LLM_API_KEY` | 无 | LLM 默认 API Key（本地 JSON 配置优先） |
| `PAPERREADER_VENUE_CONFIG` | `backend/config/venue_tiers.json` | Venue 分级配置文件路径 |
| `PAPERREADER_MAX_CITATIONS` | `25` | 单侧（往回/往后）最多拉取的引用条数 |
| `PAPERREADER_OPENALEX_MAILTO` | 无 | OpenAlex polite pool 联系邮箱（可选） |

## 测试与构建

```bash
# 后端全量离线测试（M1 + M2 + M3）
cd backend && .venv/bin/pytest -v

# 前端类型检查与生产构建
cd frontend && npx tsc --noEmit && npm run build
```
