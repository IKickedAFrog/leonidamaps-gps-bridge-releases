"""Find installed providers and the current user's local GPS feed."""
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

WINDOWS = os.name == "nt"
STOCK = "LarpCity"
MOD_NAME = "leonida_gps.dll"


def state_dir():
    if WINDOWS:
        # Use the same Windows known folder as the native adapter.
        import ctypes
        path = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x1c, None, 0, path) != 0:
            raise OSError("Windows could not locate your Local AppData folder.")
        return Path(path.value) / "LeonidaMapsGPS"
    return Path.home() / ".leonidamaps-gps"


def regular(info):
    return not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def private_dir(path):
    info = path.lstat()
    return (regular(info) and stat.S_ISDIR(info.st_mode)
            and (WINDOWS or (info.st_uid == os.getuid() and not info.st_mode & 0o077)))


def prepare_state():
    directory = state_dir()
    directory.mkdir(mode=0o700, exist_ok=True)
    if not private_dir(directory):
        raise OSError("GPS storage must be a private folder owned by your account.")
    return directory


def snapshot_in(directory, filename="player.json"):
    try:
        if private_dir(directory):
            path = directory / filename
            info = path.lstat()
            if regular(info) and stat.S_ISREG(info.st_mode) and (WINDOWS or info.st_uid == os.getuid()):
                return info.st_mtime_ns, path
    except OSError:
        pass
    return None


def newest_snapshot():
    now = time.time()

    def fresh(fix):
        return fix is not None and -1 <= now - fix[0] / 1e9 < 2

    directory = state_dir()
    native = snapshot_in(directory, "stock-player.json")
    if fresh(native):
        return native[1]
    standard = snapshot_in(directory)
    native_fixes = [native] if native else []
    other_fixes = [standard] if standard else []
    profile = Path(os.environ.get("LEONIDA_PILOT_DATA") or Path.home() / ".cache/whiplash-gameconfig/gps-survey")
    if not WINDOWS and profile.is_dir():
        roots = {profile, Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()), Path(tempfile.gettempdir())}
        for root in roots:
            for run in root.glob("leonida-gps.????????"):
                if fix := snapshot_in(run, "stock-player.json"):
                    native_fixes.append(fix)
                if fix := snapshot_in(run):
                    other_fixes.append(fix)
    # Prefer the standalone game when an older plugin or external producer
    # happens to be writing at the same time. Keep stale status if all stop.
    fixes = [fix for fix in native_fixes if fresh(fix)] or [fix for fix in other_fixes if fresh(fix)]
    fixes = fixes or native_fixes + other_fixes
    return max(fixes)[1] if fixes else None


def stock_root(folder):
    for path in (folder, *list(folder.parents)[:3]):
        if not (path / "bin/larp.exe").is_file():
            continue
        try:
            with (path / "BUILD.txt").open("rb") as file:
                if file.read(128).lower().startswith(b"larpcity v"):
                    return path
        except OSError:
            pass
        if (path / "series-x.cmd").is_file() and (path / "bin/shader-replace").is_dir():
            return path
    return None


def providers(folder):
    folder = Path(folder)
    root = stock_root(folder)
    if not root:
        return {}
    return {root / "mods" / MOD_NAME: STOCK}


def selected_providers(folder):
    if not folder.is_absolute() or not folder.is_dir():
        return {}
    root = stock_root(folder)
    return providers(root) if root and folder in (root, root / "bin", root / "mods") else {}


def steam_roots(home):
    if WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                yield Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            pass
        if base := os.environ.get("ProgramFiles(x86)"):
            yield Path(base) / "Steam"
    else:
        yield home / ".local/share/Steam"
        yield home / ".steam/steam"
        yield home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"


def steam_libraries(root):
    yield root
    try:
        with (root / "steamapps/libraryfolders.vdf").open(encoding="utf-8-sig") as file:
            data = file.read(1024 * 1024)
        for value in re.findall(r'^\s*"path"\s+"((?:\\.|[^"\\])*)"', data, re.MULTILINE | re.IGNORECASE):
            path = Path(value.replace("\\\\", "\\"))
            if path.is_absolute():
                yield path
    except (OSError, UnicodeError):
        pass


def discover(saved=None):
    """Bounded lookup in common install locations and registered Steam libraries."""
    candidates = []
    home = Path.home()
    if saved:
        candidates.append(Path(saved))
    if root := os.environ.get("LARP_MODS"):
        candidates.append(Path(root))
    roots = [home / "Games", home / "Downloads", home / ".local/share", Path(sys.executable).parent]
    if WINDOWS:
        roots.extend(Path(os.environ[k]) for k in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k))
    for steam in steam_roots(home):
        roots.extend(lib / "steamapps/common" for lib in steam_libraries(steam))
    for root in dict.fromkeys(roots):
        for name in ("Larp", "LarpCity", "larp", "Grand Theft Auto VI", "Grand Theft Auto 6"):
            candidates.append(root / name)
        # Keep lookups shallow, including arbitrarily renamed Steam installs.
        if root.name == "common":
            try:
                candidates.extend(p for p in root.iterdir() if p.is_dir())
            except OSError:
                pass
    found = {}
    for folder in dict.fromkeys(candidates):
        if folder.is_dir():
            found.update(providers(folder))
    return found


def checked_path(path, *, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or not regular(info):
        raise OSError(f"Choose the actual installation. This path is a link or has an unexpected type: {path}")
    return True


def publish_file(destination, data, *, replace, expected_digest=None):
    # Stage in the destination directory so publication is atomic on that drive.
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".leonida-", delete=False) as output:
        tmp = Path(output.name)
        try:
            output.write(data)
            output.close()
            if replace:
                if expected_digest is not None:
                    verify_installed(destination, expected_digest)
                os.replace(tmp, destination)
            elif WINDOWS:
                os.rename(tmp, destination)  # Windows rename never overwrites.
            else:
                # Linux renameat2 also works on game drives without hard links.
                import ctypes
                libc = ctypes.CDLL(None, use_errno=True)
                if hasattr(libc, "renameat2"):
                    if libc.renameat2(-100, os.fsencode(tmp), -100, os.fsencode(destination), 1):
                        code = ctypes.get_errno()
                        if code not in (errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL):
                            raise OSError(code, os.strerror(code), str(destination))
                        os.link(tmp, destination)
                else:
                    os.link(tmp, destination)
        finally:
            tmp.unlink(missing_ok=True)


MAX_ADAPTER_BYTES = 16 * 1024 * 1024
# Before install receipts, these public standalone releases installed the same filename.
# Recognize their exact bytes so existing players can upgrade and roll back once.
RELEASED_ADAPTERS = frozenset({
    "c1ff5fc1ff9ee59a62c4c7c60fd2670c9a3be0e2ac988ec5ed3eedb5b3bb1e06",  # b9911a7218d4
    "f21e50720e2f0d21788bca24b2722dfff0ce2f37183d50bdb899246e1d7897fb",  # 94d2fda2e1a8
    "8849437cf217527f6119281a959c41d616c12e658aef5f4781f6283845c3832e",  # 0595516099a5
})


@dataclass(frozen=True)
class AdapterStatus:
    state: str
    can_restore: bool
    installed_digest: str | None
    bundled_digest: str
    launcher_version: str | None


def install_root(destination):
    root = stock_root(destination.parent)
    if not destination.is_absolute() or not root or destination != root / "mods" / MOD_NAME:
        raise OSError("Select the LarpCity launcher folder containing bin/larp.exe.")
    checked_path(root, directory=True)
    checked_path(destination.parent, directory=True)
    return root


def launcher_version(root):
    try:
        with (root / "BUILD.txt").open("rb") as source:
            match = re.match(rb"LarpCity v([0-9]+(?:\.[0-9]+){1,3})(?=[\s-]|$)", source.read(128), re.I)
            return match[1].decode("ascii") if match else None
    except OSError:
        return None


def receipt_path(destination):
    # Separate records for each installation. No local path is stored or transmitted.
    identity = os.path.normcase(str(destination.parent.resolve() / MOD_NAME))
    return state_dir() / ("adapter-" + hashlib.sha256(os.fsencode(identity)).hexdigest() + ".receipt")


def receipt_bytes(digest, previous):
    header = f"{digest}\n{hashlib.sha256(previous).hexdigest()}\n"
    return header.encode("ascii") + previous


def load_receipt(path):
    if not path.parent.exists():
        return None, b""
    if not private_dir(path.parent):
        raise OSError("GPS storage must be a private folder owned by your account.")
    if not checked_path(path):
        return None, b""
    # Single atomic record: installed digest, previous digest, and previous DLL.
    with path.open("rb") as source:
        target = source.readline(66).rstrip(b"\n")
        previous_hash = source.readline(66).rstrip(b"\n")
        previous = source.read(MAX_ADAPTER_BYTES + 1)
    if len(previous) > MAX_ADAPTER_BYTES:
        raise OSError("The private GPS mod rollback record exceeds the supported size.")
    if not re.fullmatch(rb"[0-9a-f]{64}", target) or previous_hash != hashlib.sha256(previous).hexdigest().encode():
        raise OSError("The private GPS mod rollback record is damaged.")
    return target.decode("ascii"), previous


@contextmanager
def install_lock():
    path = prepare_state() / "adapter-install.lock"
    checked_path(path)
    with path.open("a+b") as lock:
        lock.seek(0)
        if WINDOWS:
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # Closing the descriptor releases the lock even after an error.


def installed_digest(path):
    if not checked_path(path):
        return None
    with path.open("rb") as source:
        if os.fstat(source.fileno()).st_size > MAX_ADAPTER_BYTES:
            return None
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_installed(path, expected_digest):
    # Re-check immediately before changing the DLL. The install lock also serializes all bridge writers.
    if installed_digest(path) != expected_digest:
        raise OSError("The installed mod changed during setup. Try again.")


def inspect_adapter(destination, bundle):
    root = install_root(destination)
    present = checked_path(destination)
    path = receipt_path(destination)
    target, previous = load_receipt(path)
    previous_digest = hashlib.sha256(previous).hexdigest() if previous else None
    with (Path(bundle) / MOD_NAME).open("rb") as source:
        data = source.read(MAX_ADAPTER_BYTES + 1)
    if len(data) > MAX_ADAPTER_BYTES:
        raise OSError("The bundled GPS mod exceeds the supported size.")
    if not data:
        raise OSError("The bundled GPS mod is empty.")
    bundled = hashlib.sha256(data).hexdigest()
    installed = None
    state = "missing"
    if present:
        installed = installed_digest(destination)
        if installed == bundled:
            state = "current"
        elif installed and (installed in (target, previous_digest) or installed in RELEASED_ADAPTERS):
            state = "different"
        else:
            state = "unmanaged"
    can_restore = bool(previous and installed == target and installed != previous_digest)
    status = AdapterStatus(state, can_restore, installed, bundled, launcher_version(root))
    return status, data, (target, previous), path


def adapter_status(destination, bundle):
    return inspect_adapter(Path(destination), bundle)[0]


def require_managed(status):
    if status.state == "unmanaged":
        raise OSError("An unrecognized leonida_gps.dll is in this mods folder. Move it to a safe place before setup.")


def install_adapter(destination, bundle):
    destination = Path(destination)
    with install_lock():
        status, data, (target, backup), path = inspect_adapter(destination, bundle)
        require_managed(status)
        if status.state == "current" and (status.installed_digest == target or
                (backup and hashlib.sha256(backup).hexdigest() == status.installed_digest)):
            return False
        present = status.state != "missing"
        previous = b""
        if status.state == "different":
            with destination.open("rb") as source:
                previous = source.read(MAX_ADAPTER_BYTES + 1)
            if hashlib.sha256(previous).hexdigest() != status.installed_digest:
                raise OSError("The installed mod changed during setup. Try again.")
        # Write the recovery record first. Both builds remain recognizable after an interrupted update.
        publish_file(path, receipt_bytes(status.bundled_digest, previous), replace=target is not None)
        if status.state == "current":
            return False
        try:
            destination.parent.mkdir(exist_ok=True)
            publish_file(destination, data, replace=present, expected_digest=status.installed_digest)
        except OSError:
            # A running game may lock the mod on Windows. Preserve the earlier rollback.
            if target is None:
                path.unlink()
            else:
                publish_file(path, receipt_bytes(target, backup), replace=True)
            raise
        return True


def restore_adapter(destination, bundle):
    destination = Path(destination)
    with install_lock():
        status, _, (_, previous), _ = inspect_adapter(destination, bundle)
        require_managed(status)
        if not status.can_restore:
            return False
        publish_file(destination, previous, replace=True, expected_digest=status.installed_digest)
        return True


def remove_adapter(destination, bundle):
    destination = Path(destination)
    with install_lock():
        status, _, _, path = inspect_adapter(destination, bundle)
        require_managed(status)
        if status.state != "missing":
            verify_installed(destination, status.installed_digest)
            destination.unlink()
        path.unlink(missing_ok=True)
        return status.state != "missing"
