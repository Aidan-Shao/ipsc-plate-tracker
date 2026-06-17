# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

from release_config import (
    APP_NAME,
    APP_VERSION,
    BUNDLE_ID,
    CALENDAR_USAGE_DESCRIPTION,
    MACOS_MIN_VERSION,
)


project_root = Path(SPECPATH)

local_resource_files = [
    "app.py",
    "apple_calendar_sync.py",
    "db.py",
    "protocol_store.py",
    "recipe.py",
    "schedule_engine.py",
    "protocols.json",
    "release_config.py",
]

datas = [(str(project_root / filename), ".") for filename in local_resource_files]
datas += collect_data_files("streamlit")
datas += copy_metadata("streamlit")

for package_name in ["pandas", "numpy", "pyarrow", "altair", "pydeck", "tornado"]:
    try:
        datas += copy_metadata(package_name)
    except Exception:
        pass

hiddenimports = [
    "Foundation",
    "EventKit",
    "streamlit.web.bootstrap",
    "streamlit.runtime.scriptrunner.magic_funcs",
]


a = Analysis(
    ["desktop_launcher.py"],
    pathex=[str(project_root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "IPython",
        "cv2",
        "jupyter",
        "matplotlib",
        "notebook",
        "onnxruntime",
        "pytest",
        "sklearn",
        "tensorflow",
        "torch",
        "torchvision",
        "transformers",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    a.zipfiles,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)

app = BUNDLE(
    coll,
    name=f"{APP_NAME}.app",
    icon=str(project_root / "assets" / "app_icon.icns"),
    bundle_identifier=BUNDLE_ID,
    version=APP_VERSION,
    info_plist={
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": APP_VERSION,
        "LSMinimumSystemVersion": MACOS_MIN_VERSION,
        "NSCalendarsUsageDescription": CALENDAR_USAGE_DESCRIPTION,
    },
)
