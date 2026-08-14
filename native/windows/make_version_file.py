"""Generates the Windows version-info resource PyInstaller embeds into Undertow.exe
(FileDescription, ProductName, FileVersion, etc. -- the metadata Explorer's Properties
dialog reads, and the same fields native/windows/AudioCaptureHelper.cpp reads back out of
other apps' exes to label them in the source dropdown). Reads the version from version.py
so it doesn't have to be hand-maintained separately -- see .github/workflows/build.yml,
which rewrites version.py before invoking this, then passes the file this writes to
`pyinstaller --version-file`.

Usage: python native/windows/make_version_file.py <output_path>
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from version import __version__

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    """'1.2.3' -> (1, 2, 3, 0); tolerates a trailing '+build' suffix since Windows'
    four-integer FILEVERSION has no room for one."""
    parts = [int(p) for p in re.split(r"[.+]", version)[:3]]
    parts += [0] * (3 - len(parts))
    return (*parts, 0)


def build_version_info() -> VSVersionInfo:
    version_tuple = _version_tuple(__version__)
    return VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=version_tuple,
            prodvers=version_tuple,
            mask=0x3F,
            flags=0x0,
            OS=0x4,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "040904B0",
                        [
                            StringStruct("CompanyName", "Passages Converge"),
                            StringStruct("FileDescription", "Undertow"),
                            StringStruct("FileVersion", __version__),
                            StringStruct("InternalName", "Undertow"),
                            StringStruct("OriginalFilename", "Undertow.exe"),
                            StringStruct("ProductName", "Undertow"),
                            StringStruct("ProductVersion", __version__),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python make_version_file.py <output_path>", file=sys.stderr)
        sys.exit(1)
    out_path = Path(sys.argv[1])
    out_path.write_text(str(build_version_info()), encoding="utf-8")
    print(f"Wrote {out_path} (version {__version__})")
