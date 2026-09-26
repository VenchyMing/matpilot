"""Build a native archive on the target operating system."""

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("release"))
    parser.add_argument("--work", type=Path, default=Path("build-desktop"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    work = args.work.resolve()
    output.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(output),
            "--workpath",
            str(work),
            str(root / "MatPilotDesktop.spec"),
        ],
        check=True,
        cwd=root,
    )
    system = platform.system().lower()
    arch = platform.machine().lower()
    sys.path.insert(0, str(root))
    from matpilot import __version__

    name = f"MatPilot-{__version__}-{system}-{arch}"
    folder = "MatPilot.app" if sys.platform == "darwin" else "MatPilotDesktop"
    # tar preserves executable bits and macOS bundle symlinks.
    archive = shutil.make_archive(
        str(output / name),
        "zip" if sys.platform == "win32" else "gztar",
        root_dir=output,
        base_dir=folder,
    )
    print(archive)


if __name__ == "__main__":
    main()
