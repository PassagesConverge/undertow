"""Stage the portable Windows build and package it with the Windows SDK."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from version import __version__


def package_version(version: str) -> str:
    if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", version):
        raise ValueError("Store versions must use major.minor.patch without suffixes")
    parts = [int(part) for part in version.split(".")]
    if not 1 <= parts[0] <= 65535 or any(part > 65535 for part in parts[1:]):
        raise ValueError("Store version components must fit in 16 bits; major must be positive")
    return f"{version}.0"  # The fourth component is reserved for the Store.


def stage_package(exe: Path, destination: Path, version: str) -> None:
    manifest = (ROOT / "native/windows/AppxManifest.xml").read_text(encoding="utf-8")
    manifest = manifest.replace('Version="0.0.0.0"', f'Version="{package_version(version)}"')
    ET.fromstring(manifest)
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe, destination / "Undertow.exe")
    (destination / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
    assets = destination / "Assets"
    assets.mkdir()
    with Image.open(ROOT / "resources/icon.png") as source:
        for name, size in [("StoreLogo", 50), ("Square44x44Logo", 44), ("Square150x150Logo", 150)]:
            icon = ImageOps.contain(source.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (size, size))
            canvas.alpha_composite(icon, ((size - icon.width) // 2, (size - icon.height) // 2))
            canvas.save(assets / f"{name}.png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--makeappx", required=True, help="Path to Windows SDK MakeAppx.exe")
    parser.add_argument("--exe", type=Path, default=ROOT / "dist/Undertow.exe")
    args = parser.parse_args()
    version = package_version(__version__)
    output = ROOT / "dist" / f"UndertowSoundStream_{version}_x64.msix"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="undertow-msix-") as directory:
        stage_package(args.exe, Path(directory), __version__)
        subprocess.run([args.makeappx, "pack", "/d", directory, "/p", str(output), "/o"], check=True)
        kit = ROOT / "dist/store-submission"
        kit.mkdir(exist_ok=True)
        shutil.copy2(Path(directory) / "AppxManifest.xml", kit / "AppxManifest.xml")
        shutil.copytree(Path(directory) / "Assets", kit / "Assets", dirs_exist_ok=True)
    shutil.copy2(output, kit / output.name)
    source = ROOT / "dist/Undertow-ffmpeg-sources-windows.tar.gz"
    shutil.copy2(source, kit / source.name)
    shutil.copytree(ROOT / "resources/ffmpeg-licenses", kit / "ThirdPartyNotices", dirs_exist_ok=True)
    for document in (ROOT / "docs/store").glob("*.md"):
        shutil.copy2(document, kit / document.name)
    record = {
        "version": version,
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (output, source)},
        "source_url": json.loads((kit / "ThirdPartyNotices/build.json").read_text())["source_url"],
        "windows_app_certification_kit": "Not run; clean Windows test required before submission",
    }
    (kit / "BUILD.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"Created unsigned Store package: {output}")
    print(f"Store submission materials: {kit}")


if __name__ == "__main__":
    main()
