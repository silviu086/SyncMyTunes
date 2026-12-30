# PyInstaller settings; used through packaging/build.py
import os
import sys

root = os.path.dirname(SPECPATH)
icon, version = os.environ["SYNCMYTUNES_ICON"], os.environ["SYNCMYTUNES_VERSION"]

analysis = Analysis(
    [os.path.join(root, "app.pyw")],
    pathex=[root],
    datas=[(os.path.join(root, "README.md"), "."), (os.path.join(root, "LICENSE"), "."), (os.path.join(root, "PRIVACY.md"), "."), (os.path.join(root, "packaging", "LICENSES.md"), ".")],
    # parts of Python and Qt that the app never uses
    excludes=["tkinter", "unittest", "pydoc", "test", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtTest",
              "PySide6.QtSql", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtOpenGL", "PySide6.QtPrintSupport"],
)
unused = ("opengl32sw", "qt6quick", "qt6qml", "qt6pdf", "qt6virtualkeyboard", "d3dcompiler")
analysis.binaries = [b for b in analysis.binaries if not os.path.basename(b[0]).lower().startswith(unused)]
analysis.datas = [d for d in analysis.datas if "translations" not in d[0].replace("\\", "/").split("/")]

program = EXE(
    PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True,
    name="SyncMyTunes", console=False, icon=icon, upx=False,
)
# A folder rather than a single file: it starts faster, is flagged less often by antivirus
# programs, and keeps the Qt libraries replaceable, as their licence asks.
folder = COLLECT(program, analysis.binaries, analysis.datas, name="SyncMyTunes", upx=False)

if sys.platform == "darwin":
    BUNDLE(
        folder, name="SyncMyTunes.app", icon=icon, bundle_identifier="com.syncmytunes.app", version=version,
        info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "14.0",
                    "NSRequiresAquaSystemAppearance": False},
    )
