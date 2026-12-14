"""Package the corresponding desktop and adapter source without project or player data."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

root = Path(__file__).resolve().parent
files = (
    "probe.py", "release/probe-reference.mjs", "desktop.py", "browsers.py", "companion.py", "locations.py", "fuel_hud.py",
    "bridge-icon.svg", "player.c", "gps_output.c", "gps_output.h", "build-adapter", "package-desktop.py",
    "package-source.py", "package-notices.py",
    ".github/workflows/endorse-release.yml", "release/check-archives.sh",
    "release/BUILD.md", "release/START-HERE.txt", "release/requirements.txt", "release/PROTOCOL.md",
    "release/LGPL-3.0.txt", "release/GPL-3.0.txt",
)
out = root / "build/LeonidaMapsGPS-source.zip"
out.parent.mkdir(exist_ok=True)
with ZipFile(out, "w") as archive:
    entries = {name: name for name in files}
    entries.update({"README.md": "release/BUILD.md", "COPYING": "release/GPL-3.0.txt"})
    for name, source in sorted(entries.items()):
        entry = ZipInfo(name)  # Stable timestamps and modes across source checkouts.
        entry.create_system = 3
        mode = 0o100755 if name in ("build-adapter", "desktop.py") else 0o100644
        entry.external_attr = mode << 16
        archive.writestr(entry, (root / source).read_bytes(), compress_type=ZIP_DEFLATED)
