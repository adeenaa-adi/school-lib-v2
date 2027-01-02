# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for School Library Management System (one-file build).

This produces a standalone .exe that extracts to a temporary folder at
runtime.  All writable data (database, backups, exports, logs, settings)
lives in %%LOCALAPPDATA%%\\School Library Management System so that user
data survives executable replacement.
"""

import os

from PyInstaller.utils.hooks import collect_submodules

# ---------------------------------------------------------------------------
# Data files bundled inside the one-file archive
# ---------------------------------------------------------------------------
datas = [
    ("assets/icons/app_icon.ico", "assets/icons"),
    ("assets/images/logo.png", "assets/images"),
    ("assets/assistant_model.json.gz", "assets"),
    ("database/schema.sql", "database"),
]

# ---------------------------------------------------------------------------
# Hidden imports
# ---------------------------------------------------------------------------
hiddenimports = []
hiddenimports += collect_submodules("openpyxl")
hiddenimports += [
    "et_xmlfile",
    "et_xmlfile.xmlfile",
]

# ---------------------------------------------------------------------------
# Excludes – reduce package size by skipping unused bindings
# ---------------------------------------------------------------------------
excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "PIL",
    "cv2",
    "pandas",
    "numpy",
    "lxml",
    "PySide6.QtNetwork",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtPdf",
    "PySide6.QtOpenGL",
    "PySide6.QtVirtualKeyboard",
]

# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

# Drop clearly unused Qt DLLs, duplicate OpenSSL DLLs, and non-English translations.
_DROP_BINARIES = (
    "opengl32sw.dll",
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt6opengl",
    "qt6virtualkeyboard",
    "qt6network",
    "qtnetwork.pyd",
    "libcrypto-3-x64.dll",
    "libssl-3-x64.dll",
)
a.binaries = [
    entry for entry in a.binaries
    if not any(tok in entry[0].replace("\\", "/").lower() for tok in _DROP_BINARIES)
]
a.datas = [
    entry for entry in a.datas
    if "pyside6/translations/" not in entry[0].replace("\\", "/").lower()
]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="School Library Management System",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    console=False,
    icon=os.path.join("assets", "icons", "app_icon.ico"),
)
