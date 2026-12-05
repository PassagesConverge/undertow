# -*- mode: python ; coding: utf-8 -*-
#
# Mirrors the Windows build's inline PyInstaller flags (see .github/workflows/build.yml),
# but as a spec file so it can express things CLI flags can't: bundling both native
# binaries (ffmpeg-mac and the ScreenCaptureKit helper) plus a stable CFBundleIdentifier
# (TCC -- e.g. Screen Recording permission for the helper -- is granted per bundle ID +
# signature). Ad-hoc signatures change across builds, so a stable bundle identifier
# alone does not preserve permission grants when installing another development build.

import sys

from PyInstaller.utils.hooks import collect_all

# The spec file is exec'd directly by PyInstaller (not run as `python
# Undertow.spec`), so the repo root isn't on sys.path by default -- add it
# via SPECPATH (injected by PyInstaller into this namespace) so version.py
# is importable.
sys.path.insert(0, SPECPATH)

from version import __version__ as APP_VERSION

nacl_datas, nacl_binaries, nacl_hiddenimports = collect_all("nacl")
ttkbootstrap_datas, ttkbootstrap_binaries, ttkbootstrap_hiddenimports = collect_all("ttkbootstrap")
certifi_datas, certifi_binaries, certifi_hiddenimports = collect_all("certifi")

a = Analysis(
    ["gui_app.py"],
    pathex=[],
    binaries=[
        ("resources/ffmpeg-mac", "resources"),
        ("resources/undertow-audio-helper", "resources"),
        *nacl_binaries,
        *ttkbootstrap_binaries,
        *certifi_binaries,
    ],
    datas=[
        ("resources/icon.png", "resources"),
        ("resources/ffmpeg-licenses", "resources/ffmpeg-licenses"),
        *nacl_datas,
        *ttkbootstrap_datas,
        *certifi_datas,
    ],
    hiddenimports=[
        "_cffi_backend",
        *nacl_hiddenimports,
        *ttkbootstrap_hiddenimports,
        *certifi_hiddenimports,
    ],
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
    exclude_binaries=True,
    name="Undertow",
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
    icon="resources/icon.icns",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Undertow",
)

app = BUNDLE(
    coll,
    name="Undertow.app",
    icon="resources/icon.icns",
    bundle_identifier="com.passagesconverge.undertow",
    info_plist={
        "CFBundleShortVersionString": APP_VERSION,
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "13.0.0",
    },
)
