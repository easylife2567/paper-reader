# PaperReader

以阅读状态与下一步推荐为核心、以安静克制的论文阅读体验为主体的本地科研阅读器。

- 产品需求文档：[docs/PRD.md](docs/PRD.md)
- 技术栈：React (Vite + TypeScript + Tailwind CSS + PDF.js) + Python (FastAPI + SQLite)
- 当前进度：M1（基础骨架、SQLite 6 表、种子论文导入、OpenAlex/arXiv 双向引用拉取与缓存）

## 目录结构

```text
backend/                 FastAPI + SQLite 后端与离线测试
  app/                   数据层、标识解析、Venue 分级、OpenAlex/arXiv 客户端、REST API
  config/venue_tiers.json 轻量顶会/顶刊分级配置
  tests/                 pytest 测试集
frontend/                React + Vite + TypeScript + Tailwind 前端
scripts/dev.sh           本地一键启动前后端开发服务
docs/PRD.md              产品需求文档（v1.0）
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

### 可选环境变量

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `PAPERREADER_DB_PATH` | `data/paperreader.db` | SQLite 数据库路径 |
| `PAPERREADER_PDF_DIR` | `<db所在目录>/pdfs` | 上传 PDF 的本地存储目录 |
| `PAPERREADER_VENUE_CONFIG` | `backend/config/venue_tiers.json` | Venue 分级配置文件路径 |
| `PAPERREADER_MAX_CITATIONS` | `25` | 单侧（往回/往后）最多拉取的引用条数 |
| `PAPERREADER_OPENALEX_MAILTO` | 无 | OpenAlex polite pool 联系邮箱（可选） |

## 测试与构建

```bash
# 后端离线测试
cd backend && .venv/bin/pytest -v

# 前端类型检查与构建
cd frontend && npm run build
```
