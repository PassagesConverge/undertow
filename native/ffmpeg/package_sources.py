"""Bundle exact source archives, notices, build scripts and records alongside binaries."""
import hashlib
import json
import os
import platform as host_platform
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def package(work, platform, ffmpeg_version, opus_version):
    ffmpeg = work / f"ffmpeg-{ffmpeg_version}"
    opus = work / f"opus-{opus_version}"
    binary = ffmpeg / ("ffmpeg.exe" if platform == "windows" else "ffmpeg")
    bundle = work / "source-bundle"
    bundle.mkdir()
    for filename in (f"ffmpeg-{ffmpeg_version}.tar.xz", f"opus-{opus_version}.tar.gz"):
        shutil.copy2(ROOT / "build/ffmpeg-downloads" / filename, bundle / filename)
    shutil.copytree(ROOT / "native/ffmpeg", bundle / "native/ffmpeg", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(work / "BUILD.txt", bundle / "BUILD.txt")
    shutil.copy2(ffmpeg / "ffbuild/config.log", bundle / "ffmpeg-config.log")
    shutil.copy2(opus / "config.log", bundle / "opus-config.log")
    (bundle / "changes.diff").write_text("")
    notices = bundle / "licenses"
    notices.mkdir()
    shutil.copy2(ffmpeg / "COPYING.LGPLv2.1", notices / "FFmpeg-LGPL-2.1.txt")
    shutil.copy2(ffmpeg / "LICENSE.md", notices / "FFmpeg-LICENSE.md")
    shutil.copy2(opus / "COPYING", notices / "Opus-COPYING.txt")
    for patent_file in opus.glob("PATENTS*"):
        shutil.copy2(patent_file, notices / patent_file.name)
    if platform == "windows":
        # GCC's runtime exception permits this use; keep its terms and MinGW's notices.
        runtime_licenses = Path(os.environ["MINGW_PREFIX"]) / "share/licenses"
        gcc_licenses = runtime_licenses / "libgcc"
        if not gcc_licenses.is_dir():
            gcc_licenses = runtime_licenses / "gcc-libs"
        for directory in (gcc_licenses, runtime_licenses / "crt", runtime_licenses / "winpthreads"):
            if not directory.is_dir():
                raise FileNotFoundError(f"Missing compiler runtime notices: {directory}")
            for path in directory.rglob("*"):
                if path.is_file():
                    name = "-".join(path.relative_to(directory).parts)
                    shutil.copy2(path, notices / f"Windows-{directory.name}-{name}")
    archive_name = f"Undertow-ffmpeg-sources-{platform}.tar.gz"
    repository = "https://github.com/PassagesConverge/undertow"
    release_version = os.environ.get("UNDERTOW_RELEASE_VERSION")
    run_id = os.environ.get("GITHUB_RUN_ID")
    source_url = (
        f"{repository}/releases/download/v{release_version}/{archive_name}" if release_version
        else f"{repository}/actions/runs/{run_id}" if run_id
        else f"{repository}/releases"
    )
    manifest = {
        "ffmpeg": ffmpeg_version, "opus": opus_version,
        "platform": platform, "architecture": host_platform.machine(),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "source_archive": archive_name, "source_url": source_url,
        "sources": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in bundle.glob("*.tar.*")},
    }
    (notices / "build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    notice = (
        f"Undertow uses FFmpeg {ffmpeg_version} under LGPL-2.1-or-later and Opus {opus_version} under its BSD license.\n"
        "FFmpeg runs as a separate executable; Undertow does not link against its libraries.\n"
        "Copyright remains with the FFmpeg and Opus contributors; Undertow claims no ownership of their code.\n"
        "No restrictions on modification or reverse engineering of these components are imposed by Undertow.\n"
        "Windows builds also include MinGW/GCC runtime notices, including the GCC Runtime Library Exception.\n"
        "FFmpeg: https://ffmpeg.org/  Opus: https://opus-codec.org/\n"
        "Exact source archives, build instructions and patches accompany each release as Undertow-ffmpeg-sources-*.tar.gz:\n"
        f"{source_url}\n"
        "For development builds, download the matching Undertow-ffmpeg-sources artifact from the same Actions run.\n"
    )
    (notices / "NOTICE.txt").write_text(notice)
    (bundle / "README.txt").write_text(
        notice + "\nRebuild: install the tools listed in native/ffmpeg/build.sh. Place the two source archives in\n"
        "build/ffmpeg-downloads/ under this directory, then run bash native/ffmpeg/build.sh.\n"
        "BUILD.txt records the original configure commands/toolchain; changes.diff is empty because sources are unmodified.\n"
        "The scripts build a separate static FFmpeg executable (not a library linked into Undertow).\n"
    )
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    archive = dist / archive_name
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(bundle, arcname="undertow-ffmpeg-source")
    resources = ROOT / "resources"
    resources.mkdir(exist_ok=True)
    shutil.copy2(binary, resources / ("ffmpeg-win.exe" if platform == "windows" else "ffmpeg-mac"))
    shutil.copytree(notices, resources / "ffmpeg-licenses", dirs_exist_ok=True)
    print(f"Source archive: {archive}")


if __name__ == "__main__":
    package(Path(sys.argv[1]), *sys.argv[2:])
