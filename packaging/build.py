"""Builds the stand-alone app, with Python and Qt inside. Run it on the system the app is for.

  python packaging/build.py

Windows: build/dist/SyncMyTunes/, then SyncMyTunes-<version>-setup.exe when Inno Setup
         is installed, otherwise a .zip
macOS:   build/dist/SyncMyTunes.app, then SyncMyTunes-<version>.dmg

Needs: pip install -r requirements-app.txt -r packaging/requirements-build.txt
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from syncmytunes import __version__  # noqa: E402

BUILD = Path(os.environ.get("SYNCMYTUNES_BUILD", ROOT / "build")).resolve()
DIST = BUILD / "dist"
NAME = "SyncMyTunes"


def make_icon():
    """Draws the app's own icon in the format of this system"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from syncmytunes.theme import app_icon
    icon = app_icon()
    if sys.platform != "darwin":
        images = []
        for size in (16, 24, 32, 48, 64, 128, 256):
            path = BUILD / f"icon-{size}.png"
            icon.pixmap(size, size).toImage().scaled(size, size).save(str(path))
            images.append((size, path.read_bytes()))
        target = BUILD / "icon.ico"
        target.write_bytes(ico(images))
    else:
        folder = BUILD / "icon.iconset"
        folder.mkdir(exist_ok=True)
        for size in (16, 32, 128, 256, 512):
            for factor, suffix in ((1, ""), (2, "@2x")):
                side = size * factor
                icon.pixmap(256, 256).toImage().scaled(side, side, mode=smooth()).save(
                    str(folder / f"icon_{size}x{size}{suffix}.png"))
        target = BUILD / "icon.icns"
        subprocess.run(["iconutil", "-c", "icns", str(folder), "-o", str(target)], check=True)
    del app
    return target


def smooth():
    from PySide6.QtCore import Qt
    return Qt.SmoothTransformation


def ico(images):
    """A Windows .ico file from [(size, png bytes)]"""
    head = b"\0\0\1\0" + len(images).to_bytes(2, "little")
    offset, table, data = 6 + 16 * len(images), b"", b""
    for size, png in images:
        side = bytes([size % 256])
        table += side + side + b"\0\0\1\0\x20\0" + len(png).to_bytes(4, "little") + (offset + len(data)).to_bytes(4, "little")
        data += png
    return head + table + data


def find_inno_setup():
    folders = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles")]
    folders.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"))
    return next((p for f in folders if f and (p := Path(f) / "Inno Setup 6" / "ISCC.exe").exists()), None)


def main():
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True)
    environment = {**os.environ, "SYNCMYTUNES_ICON": str(make_icon()), "SYNCMYTUNES_VERSION": __version__}
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", str(DIST), "--workpath",
                    str(BUILD / "work"), str(ROOT / "packaging" / "syncmytunes.spec")], check=True, env=environment)
    if sys.platform == "darwin":
        result = BUILD / f"{NAME}-{__version__}.dmg"
        folder = BUILD / "dmg"
        folder.mkdir()
        shutil.copytree(DIST / f"{NAME}.app", folder / f"{NAME}.app", symlinks=True)
        (folder / "Applications").symlink_to("/Applications")
        subprocess.run(["hdiutil", "create", "-volname", NAME, "-srcfolder", str(folder), "-ov", "-format", "UDZO",
                        str(result)], check=True)
    elif sys.platform == "win32" and (compiler := find_inno_setup()):
        subprocess.run([str(compiler), "/Qp", f"/DVersion={__version__}", f"/DSource={DIST / NAME}", f"/DOutput={BUILD}",
                        f"/DIcon={BUILD / 'icon.ico'}", str(ROOT / "packaging" / "windows.iss")], check=True)
        result = BUILD / f"{NAME}-{__version__}-setup.exe"
    else:
        result = Path(shutil.make_archive(str(BUILD / f"{NAME}-{__version__}"), "zip", DIST, NAME))
    print(f"\nReady: {result} ({result.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
