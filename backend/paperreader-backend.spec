# -*- mode: python ; coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

BACKEND_ROOT = Path(SPECPATH).resolve()

datas = [
    (str(BACKEND_ROOT / "config" / "venue_tiers.json"), "config"),
]
binaries = []
hiddenimports = []

for pkg in (
    "certifi",
    "pymupdf",
    "uvicorn",
    "fastapi",
    "starlette",
    "pydantic",
    "httpx",
    "httpcore",
    "anyio",
    "pypdf",
):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

for mod in (
    "app",
    "multipart",
    "python_multipart",
    "h11",
    "httptools",
    "websockets",
    "uvloop",
    "fitz",
):
    try:
        hiddenimports += collect_submodules(mod)
    except Exception:
        hiddenimports.append(mod)

hiddenimports = sorted(set(hiddenimports))

a = Analysis(
    [str(BACKEND_ROOT / "sidecar_entry.py")],
    pathex=[str(BACKEND_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "_pytest", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="paperreader-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="paperreader-backend",
)
