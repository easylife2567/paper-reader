from __future__ import annotations

import multiprocessing
import os

import uvicorn

from app.main import app


def main() -> None:
    multiprocessing.freeze_support()
    host = (os.getenv("PAPERREADER_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.getenv("PAPERREADER_PORT", "8091"))
    log_level = (os.getenv("PAPERREADER_LOG_LEVEL") or "info").strip() or "info"
    uvicorn.run(app, host=host, port=port, log_level=log_level)


if __name__ == "__main__":
    main()
