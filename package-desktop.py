"""Build an offline desktop bundle from an already compiled compatibility adapter."""
from pathlib import Path
import subprocess
import sys
import sysconfig

root = Path(__file__).resolve().parent
stage = root / "build" / "desktop"
stage.mkdir(exist_ok=True, parents=True)
adapter = root / "build/leonida_gps.dll"
if not adapter.is_file():
    raise SystemExit("Build the GPS mod with ./build-adapter before packaging.")
plugins = []
if sys.platform.startswith("linux"):
    libdir = Path("/usr/lib") / sysconfig.get_config_var("MULTIARCH")
    for soname in ("libxcb-icccm.so.4", "libxcb-keysyms.so.1", "libxcb-shape.so.0"):
        library = libdir / soname
        if not library.is_file():
            raise SystemExit(f"Missing Linux build dependency: {soname}")
        plugins.extend(["--add-binary", f"{library}:."])
    from PyQt6.QtCore import QLibraryInfo
    qt = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
    for group in ("platforms", "wayland-shell-integration", "wayland-decoration-client",
                  "wayland-graphics-integration-client", "xcbglintegrations", "iconengines"):
        for library in (qt/group).glob("*.so"):
            if group != "platforms" or library.name.startswith(("libqxcb", "libqoffscreen", "libqwayland")):
                plugins.extend(["--add-binary", f"{library}:PyQt6/Qt6/plugins/{group}"])
    svg = qt / "imageformats/libqsvg.so"
    if svg.is_file():
        plugins.extend(["--add-binary", f"{svg}:PyQt6/Qt6/plugins/imageformats"])
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
    "--name", "Leonida Maps GPS Bridge", "--distpath", str(stage),
    "--workpath", str(root/"build/freezer"), "--specpath", str(root/"build"),
    "--add-data", f"{root/'bridge-icon.svg'}:.", "--add-data", f"{adapter}:build",
    "--exclude-module", "tkinter", "--exclude-module", "matplotlib", "--exclude-module", "numpy",
    *plugins, str(root/"desktop.py")
], check=True, cwd=root)
subprocess.run([sys.executable, str(root/"package-notices.py")], check=True, cwd=root)
