"""Archive the signed app and verify the bundle users will actually extract."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def verify(app: Path):
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)


def package(app: Path, archive: Path):
    app = app.resolve()
    archive = archive.resolve()
    verify(app)
    # Plain zip -r follows symlinks, breaking versioned frameworks and signatures.
    subprocess.run([
        "ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(archive),
    ], check=True)
    with tempfile.TemporaryDirectory(prefix="undertow-package-") as directory:
        subprocess.run(["ditto", "-x", "-k", str(archive), directory], check=True)
        extracted = Path(directory) / app.name
        for link in app.rglob("*"):
            if link.is_symlink():
                restored = extracted / link.relative_to(app)
                if not restored.is_symlink() or restored.readlink() != link.readlink():
                    raise RuntimeError(f"Archive did not preserve symlink: {link.relative_to(app)}")
        verify(extracted)
    print(f"Verified signed app and extracted archive: {archive}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    package(args.app, args.archive)
