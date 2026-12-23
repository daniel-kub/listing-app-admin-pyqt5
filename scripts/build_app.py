"""Builds the app for the current system: `python scripts/build_app.py`.

BACKEND_URL        address built into the app (default http://localhost:8000)
CODESIGN_IDENTITY  macOS: signing identity (default "-", ad hoc)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "src"
sys.path.insert(0, str(SOURCES))

from listing_admin.core.config import APP_ID, BUNDLED_FILE, AddressProblem, resolve_server  # noqa: E402

NAME = "Listing Admin"
VERSION = "1.0.0"
# Chosen by keyring at run time, so PyInstaller cannot find them on its own.
KEYRING_BACKENDS = {
    "darwin": ["keyring.backends.macOS"],
    "win32": ["keyring.backends.Windows", "win32ctypes.core"],
}.get(sys.platform, ["keyring.backends.SecretService", "keyring.backends.kwallet"])
ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
</dict></plist>
"""
SPEC = """
import sys
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

a = Analysis(
    [{main!r}], pathex=[{sources!r}],
    datas=[({config!r}, "listing_admin"), *collect_data_files("qtawesome"), *copy_metadata("keyring")],
    hiddenimports={hidden!r},
    excludes=["tkinter", "PyQt5.QtQml", "PyQt5.QtQuick", "PyQt5.QtWebEngineWidgets", "keyrings.alt"],
)
exe = EXE(
    PYZ(a.pure), a.scripts, exclude_binaries=True, name={name!r}, console=False, upx=False,
    codesign_identity={identity!r}, entitlements_file={entitlements!r},
)
files = COLLECT(exe, a.binaries, a.datas, name={name!r}, upx=False)
if sys.platform == "darwin":
    BUNDLE(
        files, name={name!r} + ".app", bundle_identifier={app_id!r}, version={version!r},
        info_plist={{
            "CFBundleDisplayName": {name!r},
            "CFBundleDevelopmentRegion": "pl",
            "CFBundleLocalizations": ["pl"],
            "LSApplicationCategoryType": "public.app-category.business",
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,
        }},
    )
"""


def main() -> None:
    server = resolve_server(os.environ.get("BACKEND_URL"), None)
    if isinstance(server, AddressProblem):
        sys.exit(server.value)
    identity = os.environ.get("CODESIGN_IDENTITY") or None
    if identity == "-":
        identity = None  # PyInstaller signs ad hoc by default

    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        config = work / BUNDLED_FILE.name
        config.write_text(json.dumps({"backend_url": server}), encoding="utf-8")
        entitlements = work / "entitlements.plist"
        entitlements.write_text(ENTITLEMENTS, encoding="utf-8")
        spec = work / "listing_admin.spec"
        spec.write_text(SPEC.format(
            main=str(SOURCES / "listing_admin" / "__main__.py"), sources=str(SOURCES), config=str(config),
            hidden=KEYRING_BACKENDS, name=NAME, app_id=APP_ID, version=VERSION, identity=identity,
            entitlements=str(entitlements) if identity else None,
        ), encoding="utf-8")
        PyInstaller.__main__.run([
            str(spec), "--noconfirm", "--log-level", "WARN",
            "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
        ])
    result = ROOT / "dist" / (f"{NAME}.app" if sys.platform == "darwin" else NAME)
    print(f"{result}\nBACKEND_URL: {server}")


if __name__ == "__main__":
    main()
