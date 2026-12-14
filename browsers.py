"""Open a private file with the player's selected web browser on Windows or Linux."""
import configparser
import os
from pathlib import Path
import shutil
import subprocess
import sys


SYSTEM = "system"
MANUAL = "manual"


def child_environment():
    env = os.environ.copy()
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        env.pop("LD_LIBRARY_PATH", None)
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
    return env


def query(*args):
    try:
        result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                                env=dict(child_environment(), LC_ALL="C"), timeout=2, check=True)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def desktop_file(app_id):
    if not app_id.endswith(".desktop") or Path(app_id).name != app_id:
        return None
    roots = [os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share",
             *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(os.pathsep)]
    for root in roots:
        path = Path(root) / "applications" / app_id
        if Path(root).is_absolute() and path.is_file():
            return path
    return None


def default_desktop_id():
    # GIO honors desktop registrations whose Exec path needs quoting.
    first = query("gio", "mime", "x-scheme-handler/https").splitlines()
    if first and first[0].startswith("Default application for "):
        app_id = first[0].rpartition(": ")[2]
        if app_id.endswith(".desktop"):
            return app_id
    return (query("xdg-mime", "query", "default", "x-scheme-handler/https")
            or query("xdg-settings", "get", "default-web-browser"))


def registered_browsers():
    if os.name == "nt":
        import winreg
        result = {}
        base = r"SOFTWARE\Clients\StartMenuInternet"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view) as apps:
                        for i in range(winreg.QueryInfoKey(apps)[0]):
                            app = winreg.EnumKey(apps, i)
                            try:
                                with winreg.OpenKey(apps, app + r"\Capabilities\URLAssociations") as protocols:
                                    prog_id = winreg.QueryValueEx(protocols, "https")[0]
                                with winreg.OpenKey(apps, app) as item:
                                    name = winreg.QueryValueEx(item, None)[0]
                                result.setdefault("windows:" + prog_id, name if name and not name.startswith("@") else app)
                            except OSError:
                                continue
                except OSError:
                    continue
        return result
    result = {}
    for line in query("gio", "mime", "x-scheme-handler/https").splitlines():
        app_id = line.strip()
        if not line.startswith((" ", "\t")) or not app_id.endswith(".desktop"):
            continue
        key = "desktop:" + app_id
        if key in result:
            continue
        name = app_id.removesuffix(".desktop")
        path = desktop_file(app_id)
        if path:
            entry = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                entry.read(path, encoding="utf-8")
                name = entry.get("Desktop Entry", "Name", fallback=name)
            except (configparser.Error, UnicodeError):
                pass
        result[key] = name
    return result


def windows_open(page, prog_id):
    import ctypes as c
    from ctypes import wintypes as w

    if not prog_id:
        # Ask the shell which application handles HTTPS for the signed-in user.
        buf = c.create_unicode_buffer(1024)
        size = w.DWORD(len(buf))
        if c.windll.shlwapi.AssocQueryStringW(0x1000, 20, "https", None, buf, c.byref(size)) != 0 or not buf.value:
            raise OSError("Windows could not identify the default web browser.")
        prog_id = buf.value

    class ShellExecuteInfo(c.Structure):
        _fields_ = [("cbSize", w.DWORD), ("fMask", w.ULONG), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR),
                    ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR),
                    ("nShow", c.c_int), ("hInstApp", w.HINSTANCE), ("lpIDList", c.c_void_p),
                    ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD),
                    ("hIcon", w.HANDLE), ("hProcess", w.HANDLE)]

    # Invoke the registered browser's open verb, including its normal launch arguments.
    # SEE_MASK_CLASSNAME | SEE_MASK_FLAG_NO_UI | SEE_MASK_NOASYNC.
    info = ShellExecuteInfo(cbSize=c.sizeof(ShellExecuteInfo), fMask=0x441, lpVerb="open",
                            lpClass=prog_id, lpFile=str(page), nShow=1)
    if not c.windll.shell32.ShellExecuteExW(c.byref(info)):
        raise c.WinError()


def open_browser(page, choice):
    uri = page.as_uri()
    frozen_windows = os.name == "nt" and getattr(sys, "frozen", False)
    if frozen_windows:
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        if choice.startswith("executable:"):
            binary = Path(choice.removeprefix("executable:"))
            if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
                raise OSError("The selected browser executable is unavailable.")
            if os.name == "nt" and binary.suffix.lower() != ".exe":
                raise OSError("Select a browser .exe file.")
            command = [str(binary), uri]
        elif os.name == "nt" and (choice == SYSTEM or choice.startswith("windows:")):
            windows_open(page, "" if choice == SYSTEM else choice.removeprefix("windows:"))
            return
        elif os.name != "nt" and (choice == SYSTEM or choice.startswith("desktop:")):
            app_id = default_desktop_id() if choice == SYSTEM else choice.removeprefix("desktop:")
            if not app_id.endswith(".desktop") or Path(app_id).name != app_id or app_id.startswith("-"):
                raise OSError("Could not identify the registered web browser.")
            path = desktop_file(app_id)
            if path and shutil.which("gio"):
                command = ["gio", "launch", str(path), uri]
            elif shutil.which("gtk-launch"):
                command = ["gtk-launch", app_id, uri]
            else:
                raise OSError("Could not launch the registered browser.")
            # These helpers dispatch to the desktop and exit. Report rejected registrations.
            try:
                subprocess.run(command, env=child_environment(), stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=True)
            except subprocess.SubprocessError as error:
                raise OSError("The desktop could not open the selected browser.") from error
            return
        else:
            raise OSError("Choose a browser installed on this computer.")
        subprocess.Popen(command, env=child_environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=os.name != "nt")
    finally:
        if frozen_windows:
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
