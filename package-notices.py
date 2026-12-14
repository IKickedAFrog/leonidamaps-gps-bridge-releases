"""Collect redistribution notices and identify the upstream source of the packaged runtime."""
from importlib import metadata
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from PyQt6.QtCore import qVersion

root = Path(__file__).resolve().parent
app = root / "build/desktop/Leonida Maps GPS Bridge"
licenses = app / "licenses"
licenses.mkdir(exist_ok=True)
shutil.copyfile(root / "release/START-HERE.txt", app / "START-HERE.txt")
shutil.copyfile(root / "release/GPL-3.0.txt", licenses / "GPL-3.0.txt")
shutil.copyfile(root / "release/LGPL-3.0.txt", licenses / "LGPL-3.0.txt")
v = qVersion()
python = ".".join(map(str, sys.version_info[:3]))
sources = ["Leonida Maps GPS Bridge and game adapter — GNU GPL version 3",
           "Matching source and build instructions: https://leonidamaps.net/gps-bridge/",
           f"CPython {python}: https://www.python.org/ftp/python/{python}/Python-{python}.tgz",
           f"Qt {v}: https://download.qt.io/archive/qt/{v.rsplit('.',1)[0]}/{v}/single/qt-everywhere-src-{v}.tar.xz"]
for path in (Path(sys.base_prefix)/"LICENSE.txt", Path(sysconfig.get_path("stdlib"))/"LICENSE.txt"):
    if path.is_file():
        shutil.copyfile(path, licenses/"Python.txt")
        break
packages = ["PyQt6", "PyQt6-sip", "PyQt6-Qt6", "PyInstaller", "Pillow"]
if sys.platform.startswith("linux"):
    packages.extend(("python-xlib", "six"))
for package in packages:
    try:
        dist = metadata.distribution(package)
    except metadata.PackageNotFoundError:
        if package == "PyQt6-Qt6" and sys.platform.startswith("linux"):
            continue   # A development build may use the distro's Qt.
        raise
    sources.append(f"{package} {dist.version}: https://pypi.org/project/{package}/{dist.version}/")
    for entry in dist.files or ():
        path = dist.locate_file(entry)
        if ".." in entry.parts or not path.is_file():
            continue
        if any(mark in entry.name.lower() for mark in ("copying", "license", "licence", "notice", "copyright")):
            if path.suffix.lower() in (".py", ".pyc", ".pyd", ".so", ".dll"):
                continue
            target = licenses/package/entry
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, target)
if sys.platform.startswith("linux"):
    # Include the distro copyright files for system libraries distributed in the frozen app.
    libdir = Path("/usr/lib") / sysconfig.get_config_var("MULTIARCH")
    names = {p.name for p in (app/"_internal").rglob("*.so*") if p.is_file()}
    paths = [str(libdir/n) for n in sorted(names) if (libdir/n).exists()]
    ownership = subprocess.run(["dpkg-query", "-S", *paths], text=True, capture_output=True)
    owners = {line.split(": ", 1)[0] for line in ownership.stdout.splitlines() if ": " in line}
    for pkg in sorted(owners):
        name = pkg.split(":")[0]
        notice = Path("/usr/share/doc") / name / "copyright"
        if notice.is_file():
            shutil.copyfile(notice, licenses / (name + ".copyright"))
        version = subprocess.check_output(["dpkg-query","-W","-f=${source:Package} ${source:Version}",pkg],text=True)
        src, ver = version.split()
        sources.append(f"{name} ({version}): https://launchpad.net/ubuntu/+source/{src}/{ver}")
(licenses/"SOURCES.txt").write_text("\n".join(sources)+"\n", encoding="utf-8")
