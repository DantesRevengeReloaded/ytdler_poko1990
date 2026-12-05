# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone PokoDler 1990 (Ubuntu + Windows).

Build with:
    pyinstaller packaging/pokodler.spec --clean --noconfirm
"""
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
IS_WIN = sys.platform == "win32"

datas = [
    (str(ROOT / "app" / "web" / "static"), "app/web/static"),
    (str(ROOT / "images"), "images"),
]

# Bundle imageio-ffmpeg binary so FFmpeg works without being on system PATH
datas += collect_data_files("imageio_ffmpeg")
datas += collect_data_files("ytmusicapi")

hiddenimports = (
    [
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "sqlite3",
        "webview",
        "platformdirs",
        "imageio_ffmpeg",
        "mutagen.id3",
        "mutagen.mp3",
    ]
    + collect_submodules("app")
)

icon_path = str(ROOT / "images" / "pokoapp.ico") if IS_WIN else None

a = Analysis(
    [str(ROOT / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["psycopg2", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PokoDler",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="PokoDler",
)
