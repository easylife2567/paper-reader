from __future__ import annotations

import multiprocessing
import os


def _configure_tls_ca_bundle() -> None:
    """Ensure frozen PyInstaller runtime always resolves certifi CA bundle for HTTPS."""
    try:
        import certifi

        ca_path = certifi.where()
        if ca_path and os.path.isfile(ca_path):
            os.environ.setdefault("SSL_CERT_FILE", ca_path)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_path)
    except Exception:
        pass


_configure_tls_ca_bundle()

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
