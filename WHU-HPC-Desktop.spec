# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules


python_root = Path(sys.base_prefix)
stdlib = python_root / "Lib"
dlls = python_root / "DLLs"
tcl_root = python_root / "tcl"

datas = [
    (str(stdlib / "tkinter"), "tkinter"),
    (str(tcl_root / "tcl8.6"), "tcl/tcl8.6"),
    (str(tcl_root / "tk8.6"), "tcl/tk8.6"),
    ("job_scripts", "job_scripts"),
]
datas += collect_data_files("tkinterdnd2")

binaries = [
    (str(dlls / "_tkinter.pyd"), "."),
    (str(dlls / "tcl86t.dll"), "."),
    (str(dlls / "tk86t.dll"), "."),
]

hiddenimports = [
    "tkinter",
    "tkinter.ttk",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "tkinter.simpledialog",
    "keyring.backends.Windows",
]
hiddenimports += collect_submodules("tkinterdnd2")

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WHU-HPC-Desktop",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="WHU-HPC-Desktop",
)
