#!/usr/bin/python3
"""Connect the live Leonida Maps website to the local game."""
import errno
import os
from pathlib import Path
import subprocess
import sys
import threading
import tempfile
import time

from PyQt6.QtCore import QSettings, QStandardPaths, QTimer, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget

from companion import BRIDGE_VERSION, Feed, PORT, WEBSITE, normalize_snapshot, open_feed_server, sample
import probe
from browsers import MANUAL, SYSTEM, open_browser, registered_browsers

ROOT = Path(__file__).resolve().parent
from locations import (MOD_NAME, adapter_status, discover, install_adapter, newest_snapshot,
                       prepare_state, remove_adapter, restore_adapter, selected_providers,
                       state_dir, stock_root)

ADAPTERS = ROOT / "build"
MOD_LABELS = {
    "missing": "GPS mod is missing",
    "current": "Matches this bridge",
    "different": "Another recognized GPS build is installed",
    "unmanaged": "Unrecognized file at mods/leonida_gps.dll",
}
FOLDER_GUIDE = ("Choose the mods folder in the LarpCity installation you play (usually Larp/mods). "
                "The bin folder beside it contains larp.exe. If mods doesn’t exist yet, "
                "choose the Larp folder containing bin and the bridge will create mods.")


def install_location(dest):
    return stock_root(dest.parent) or dest.parent.parent


class LauncherFolderDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Find your LarpCity mods folder")
        self.resize(490, 200)
        layout = QVBoxLayout(self)
        guide = QLabel(FOLDER_GUIDE)
        guide.setWordWrap(True)
        layout.addWidget(guide)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setPlaceholderText("Paste the path to Larp/mods or click Browse")
        self.path.setAccessibleName("LarpCity mods or launcher folder")
        row.addWidget(self.path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        layout.addLayout(row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Use this folder")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.path.textChanged.connect(self.check_folder)
        self.check_folder("")

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose your LarpCity mods or launcher folder", self.path.text())
        if folder:
            self.path.setText(folder)

    def check_folder(self, text):
        self.matches = selected_providers(Path(text)) if text else {}
        self.confirm.setEnabled(bool(self.matches))
        if self.matches:
            dest = next(iter(self.matches))
            self.status.setText(f"GPS mod will be installed at\n{dest}")
        else:
            self.status.setText("No launcher found here. Choose Larp/mods, or the LarpCity folder containing bin/larp.exe."
                                if text else "")


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("LeonidaMaps", "GPSBridge")
        self.setWindowTitle("Leonida Maps GPS Bridge")
        self.setWindowIcon(QIcon(str(ROOT/"bridge-icon.svg")))
        self.resize(400,235)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22,20,22,18)
        title = QLabel("Game GPS")
        font = title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize()+5)
        title.setFont(font)
        layout.addWidget(title)
        form = QFormLayout()
        self.game = QLabel("Looking for the game…")
        self.browser = QLabel("Disconnected")
        self.mod = QLabel()
        self.mod.setWordWrap(True)
        form.addRow("Game",self.game)
        form.addRow("Map",self.browser)
        form.addRow("Installed mod", self.mod)
        self.browser_choice = QComboBox()
        self.browser_choice.addItem("System default browser", SYSTEM)
        for key, name in sorted(registered_browsers().items(), key=lambda pair: pair[1].casefold()):
            self.browser_choice.addItem(name, key)
        self.browser_choice.addItem("Paste into an open browser", MANUAL)
        self.browser_choice.addItem("Choose a browser executable…", "browse")
        self.preferred = self.settings.value("browser", SYSTEM, type=str)
        if self.browser_choice.findData(self.preferred) < 0:
            self.add_saved_browser(self.preferred)
        self.browser_choice.setCurrentIndex(self.browser_choice.findData(self.preferred))
        self.browser_choice.activated.connect(self.choose_browser)
        form.addRow("Open map in", self.browser_choice)
        layout.addLayout(form)
        choices = self.game_choices()
        self.select_detected_installation(choices)
        self.needs_setup = self.install_info is None or self.install_info.state == "missing"
        self.folder_guide = QLabel(FOLDER_GUIDE)
        self.folder_guide.setWordWrap(True)
        self.folder_guide.setVisible(self.needs_setup)
        layout.addWidget(self.folder_guide)
        self.notice = QLabel("Click Connect to pair the map with your game.")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        if self.needs_setup:
            if len(choices) == 1:
                dest = next(iter(choices))
                self.notice.setText(f"Detected installation: {install_location(dest)}\nClose LarpCity before installing GPS.")
            else:
                self.notice.setText("Close LarpCity before installing GPS.")
        elif self.install_info.state == "different":
            self.notice.setText("Open GPS sources to update the mod for the installation you play.")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        row = QHBoxLayout()
        self.toggle = QPushButton("Connect")
        self.toggle.setDefault(True)
        self.toggle.clicked.connect(self.toggle_connection)
        row.addWidget(self.toggle)
        self.open_map = QPushButton("Open map")
        self.open_map.clicked.connect(self.show_map)
        row.addWidget(self.open_map)
        self.setup = QPushButton("Set up LarpCity GPS" if self.needs_setup else "GPS sources…")
        self.setup.clicked.connect(self.configure)
        if self.needs_setup:
            row.insertWidget(0, self.setup)
            self.setup.setDefault(True)
            self.toggle.setDefault(False)
            self.setup.setFocus()
        else:
            row.addWidget(self.setup)
        self.start = QPushButton("Start pilot game")
        self.start.clicked.connect(self.start_game)
        row.addWidget(self.start)
        layout.addLayout(row)
        self.diagnostics = QPushButton("Copy diagnostics")
        self.diagnostics.setToolTip("Copy versions and connection status for support. Your locations and pairing details stay private.")
        self.diagnostics.clicked.connect(self.copy_diagnostics)
        layout.addWidget(self.diagnostics, alignment=Qt.AlignmentFlag.AlignLeft)
        self.start.setVisible((ROOT/"pilot").is_file() and
                              (ROOT.parent.parent/"larpcity-linux.sh").is_file() and
                              bool(os.environ.get("LEONIDA_PILOT_ROOT") and os.environ.get("LEONIDA_GAME_LAUNCHER")))
        self.feed = Feed(None)
        try:
            prepare_state()
        except OSError as error:
            self.notice.setText(str(error))
        self.server = None
        self.game_process = None
        self.handoff = None
        self.open_map.hide()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(600)
        self.refresh()

    def add_saved_browser(self, key):
        label = key.partition(":")[2] or key
        if key.startswith("executable:"):
            label = Path(label).name
        self.browser_choice.insertItem(self.browser_choice.count() - 2, label, key)

    def choose_browser(self, index):
        choice = self.browser_choice.itemData(index)
        if choice == "browse":
            path, _ = QFileDialog.getOpenFileName(self, "Choose your browser executable", "",
                                                  "Programs (*.exe)" if os.name == "nt" else "All files (*)")
            if not path:
                self.browser_choice.setCurrentIndex(self.browser_choice.findData(self.preferred))
                return
            choice = "executable:" + path
            if self.browser_choice.findData(choice) < 0:
                self.add_saved_browser(choice)
            self.browser_choice.setCurrentIndex(self.browser_choice.findData(choice))
        self.preferred = choice
        self.settings.setValue("browser", choice)
        if self.feed.enabled:
            self.notice.setText("Click Open map to pair the selected browser.")

    def game_choices(self):
        return discover(self.settings.value("installation", "", type=str))

    def select_detected_installation(self, choices):
        saved = self.settings.value("installation", "", type=str)
        selected = next((dest for dest in choices if str(dest.parent) == saved), None)
        if not selected and not saved and len(choices) == 1:
            selected = next(iter(choices))
        self.destination = selected
        self.read_install_status()

    def read_install_status(self):
        self.install_info = None
        if not self.destination:
            self.mod.setText("Choose your LarpCity installation")
            return
        try:
            self.install_info = adapter_status(self.destination, ADAPTERS)
        except OSError:
            self.mod.setText("Couldn’t verify the installation")
            return
        version = self.install_info.launcher_version
        label = MOD_LABELS[self.install_info.state]
        if version and version != "1.3.0":
            label += f" · LarpCity {version} is untested with this bridge"
        self.mod.setText(label)

    def copy_diagnostics(self):
        # Compose from known fields; notices, pairing links and filesystem paths can be private.
        self.read_install_status()
        info = self.install_info
        path = newest_snapshot()
        frame = sample(path) if path else None
        fresh = frame is not None and -1000 <= time.time() * 1000 - frame["at"] < 2000
        usable = fresh and frame["status"] in ("tracking", "paused")
        def present(field):
            if not usable:
                return "unknown"
            return "present" if frame.get(field) is not None else "none reported"
        with self.feed.lock:
            browser = ("connected" if self.feed.streams else "waiting for browser") if self.feed.enabled else "disconnected"
        game = frame["status"] if fresh else ("stale" if frame else "no signal")
        source = ("standalone mod" if path.name == "stock-player.json" else "external provider") if path else "unknown"
        lines = [
            f"Leonida Maps GPS Bridge {BRIDGE_VERSION} ({'Windows' if os.name == 'nt' else 'Linux'})",
            f"Installation: {'selected' if self.destination else 'undetermined'}",
            f"LarpCity version: {(info.launcher_version if info else None) or 'unknown'}",
            "Game title build supported by this reader: 1.0.2.1",
            f"Mod: {self.mod.text()}",
            f"Installed mod SHA-256: {(info.installed_digest if info else None) or 'unknown'}",
            f"Bundled mod SHA-256: {(info.bundled_digest if info else None) or 'unknown'}",
            f"Signal: {game} ({source})",
            f"Map: {browser}",
            f"Position: {present('xyz')}",
            f"Manual waypoint: {present('waypoint')}",
            f"Mission waypoint: {present('missionWaypoint')}",
        ]
        QApplication.clipboard().setText("\n".join(lines))
        self.notice.setText("Diagnostics copied. You can paste the report into a support message.")

    def setup_complete(self):
        if self.needs_setup:
            self.needs_setup = False
            self.folder_guide.hide()
            self.setup.setText("GPS sources…")
            self.setup.setDefault(False)
            self.toggle.setDefault(True)
            self.toggle.setFocus()

    def pick_game_folder(self):
        dialog = LauncherFolderDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.matches:
            self.choose_installation(dialog.matches, include_tools=False)

    def choose_installation(self, choices, *, include_tools):
        if not include_tools and len(choices) == 1:
            dest = next(iter(choices))
        else:
            paths = {f"{kind}  —  {path.parent}": path for path, kind in choices.items()}
            browse = "Choose a LarpCity mods or launcher folder…"
            inspect = "Open my GPS data folder"
            options = [*paths, browse, inspect] if include_tools else list(paths)
            choice, ok = QInputDialog.getItem(self, "GPS sources", "Choose the LarpCity installation you play.",
                                              options, 0, False)
            if not ok:
                return
            if choice == browse:
                return self.pick_game_folder()
            if choice == inspect:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(prepare_state())))
                return
            dest = paths[choice]
        self.setup_stock(dest)

    def configure(self):
        try:
            choices = self.game_choices()
            if self.needs_setup and not choices:
                self.pick_game_folder()
            else:
                self.choose_installation(choices, include_tools=not self.needs_setup or len(choices) > 1)
        except OSError as error:
            self.notice.setText(f"GPS setup could not finish. {error}")

    def setup_stock(self, dest):
        info = adapter_status(dest, ADAPTERS)
        prompt = QMessageBox(self)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setWindowTitle("Install GPS for stock LarpCity" if info.state == "missing" else "Manage LarpCity GPS")
        prompt.setText(f"LarpCity launcher confirmed\n{install_location(dest)}")
        detail = {"missing": "Install the bundled GPS mod here?",
                  "current": "The installed mod matches this bridge.",
                  "different": "Updating keeps a copy of the installed mod so you can restore it.",
                  "unmanaged": "An unfamiliar file uses the GPS mod’s name. Move it yourself or choose another installation."}
        prompt.setInformativeText(f"{detail[info.state]}\n\n{dest}\n\nClose LarpCity before changing the mod.")
        install = restore = remove = None
        if info.state != "unmanaged":
            install = prompt.addButton("Update" if info.state == "different" else "Install", QMessageBox.ButtonRole.AcceptRole)
            prompt.setDefaultButton(install)
        if info.can_restore:
            restore = prompt.addButton("Restore previous mod", QMessageBox.ButtonRole.ActionRole)
        if info.state in ("current", "different"):
            remove = prompt.addButton("Remove GPS mod…", QMessageBox.ButtonRole.ActionRole)
        elsewhere = prompt.addButton("Choose another folder…", QMessageBox.ButtonRole.ActionRole)
        prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.exec()
        action = prompt.clickedButton()
        if action == elsewhere:
            return self.pick_game_folder()
        if action is None or action not in (install, restore, remove):
            return
        if action == remove:
            answer = QMessageBox.question(self, "Remove the Leonida GPS mod?",
                                          "Remove the GPS mod from this LarpCity installation?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                          QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return
            remove_adapter(dest, ADAPTERS)
            message = "GPS mod removed. You can install it again from this window."
        elif action == restore:
            changed = restore_adapter(dest, ADAPTERS)
            message = ("Previous GPS mod restored. Start LarpCity to use it." if changed
                       else "There is no previous GPS mod to restore.")
        else:
            prepare_state()
            changed = install_adapter(dest, ADAPTERS)
            message = ("GPS mod installed. Start the game with your usual launcher and click Connect." if changed
                       else "GPS mod is current. Start the game with your usual launcher and click Connect.")
        self.settings.setValue("installation", str(dest.parent))
        self.destination = dest
        self.read_install_status()
        if action == remove:
            self.needs_setup = True
            self.folder_guide.show()
            self.setup.setText("Set up LarpCity GPS")
            self.setup.setDefault(True)
            self.toggle.setDefault(False)
        else:
            self.setup_complete()
        self.notice.setText(message)

    def show_map(self):
        # Opening a private HTML file keeps the secret out of process arguments.
        if self.handoff is not None:
            self.handoff.cleanup()
        try:
            self.handoff = tempfile.TemporaryDirectory(prefix="map-open-", dir=prepare_state())
        except OSError as error:
            self.notice.setText(f"Couldn’t prepare private browser pairing. {error}")
            return
        page = Path(self.handoff.name)/"map.html"
        url = self.feed.launch_url(WEBSITE)
        try:
            page.write_text('<!doctype html><meta name="referrer" content="no-referrer">'
                            f'<meta http-equiv="refresh" content="0;url={url}">'
                            f'<a href="{url}">Open Leonida Maps</a>', encoding="utf-8")
            if self.preferred == MANUAL:
                QApplication.clipboard().setText(page.as_uri())
                self.notice.setText("Pairing file link copied. Paste it into your browser’s address bar within two minutes.")
                return
            open_browser(page, self.preferred)
        except OSError as error:
            self.handoff.cleanup()
            self.handoff = None
            self.notice.setText(f"{error} Choose another option under Open map in, then click Open map.")
            return
        self.notice.setText("Allow access to this device if your browser asks.")

    def stop_sharing(self):
        self.feed.enable(False)
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.handoff:
            self.handoff.cleanup()
            self.handoff = None

    def toggle_connection(self):
        if self.feed.enabled:
            self.stop_sharing()
            self.notice.setText("Position sharing is off.")
        else:
            if self.server is None:
                try:
                    self.server = open_feed_server(self.feed)
                    threading.Thread(target=self.server.serve_forever,kwargs={"poll_interval":.1},daemon=True).start()
                except OSError as error:
                    if error.errno == errno.EADDRINUSE:
                        self.notice.setText(f"Another app is using GPS port {PORT}. Close the other bridge and click Connect again.")
                    else:
                        self.notice.setText(f"Couldn’t start the GPS connection. {error}")
                    return
            self.feed.enable(True)
            self.show_map()
        self.refresh()

    def start_game(self):
        try:
            # The copied game session can outlive this controls window.
            self.game_process = subprocess.Popen([str(ROOT/"pilot"),"source"],start_new_session=True,
                                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                                 stderr=subprocess.DEVNULL)
            self.notice.setText("Starting the GPS-enabled game profile…")
        except OSError as error:
            self.notice.setText(f"Couldn’t start the game. {error}")
        self.refresh()

    def refresh(self):
        path = newest_snapshot()
        frame = sample(path) if path else None
        with self.feed.lock:
            self.feed.path = path
            viewers = len(self.feed.streams)
            enabled = self.feed.enabled
        fresh = frame is not None and -1000 <= time.time()*1000-frame["at"] < 2000
        if fresh:
            if self.needs_setup and not self.destination and path.name == "stock-player.json":
                self.setup_complete()
                self.notice.setText("GPS signal found. Click Connect to open the map.")
            self.game.setText({"tracking":"Live position","paused":"Paused","waiting":"Waiting for the player"}[frame["status"]])
        else:
            self.game.setText("Signal stale" if frame else "Waiting for GPS-enabled game")
        self.browser.setText(("Connected" if viewers else "Waiting for browser") if enabled else "Disconnected")
        self.toggle.setText("Disconnect" if enabled else "Connect")
        self.open_map.setVisible(enabled)
        running = self.game_process is not None and self.game_process.poll() is None
        if self.game_process is not None and not running:
            if self.game_process.returncode:
                self.notice.setText("The pilot game could not start. Close any other game session before starting the pilot.")
            self.game_process = None
        self.start.setEnabled(not fresh and not running)

    def closeEvent(self,event):
        self.poll.stop()
        self.stop_sharing()
        super().closeEvent(event)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--probe-batch":
        probe.batch(Path(sys.argv[2]), Path(sys.argv[3]), normalize_snapshot)
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName("Leonida Maps GPS Bridge")
    app.setDesktopFileName("net.leonidamaps.GPSBridge")
    if sys.argv[1:] == ["--check-package"]:
        # This exercises the actual frozen entry point without opening the browser.
        window = Window()
        ok = (ADAPTERS/MOD_NAME).is_file() and not window.feed.enabled and window.server is None
        window.close()
        return 0 if ok else 1
    if os.name == "nt":
        from hashlib import sha256
        user = sha256(str(state_dir()).casefold().encode()).hexdigest()[:20]
        socket_path = f"leonidamaps-gps-{user}"
    else:
        socket_path = str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation))/"leonida-gps-window")
    instance = QLocalSocket()
    instance.connectToServer(socket_path)
    if instance.waitForConnected(300):
        instance.disconnectFromServer()
        return 0
    guard = QLocalServer()
    guard.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not guard.listen(socket_path):
        from PyQt6.QtNetwork import QAbstractSocket
        if guard.serverError() != QAbstractSocket.SocketError.AddressInUseError:
            return 1
        # A concurrent launch may have won after our first connection attempt.
        instance.abort()
        instance.connectToServer(socket_path)
        if instance.waitForConnected(300):
            return 0
        QLocalServer.removeServer(socket_path)
        if not guard.listen(socket_path):
            return 1
    window = Window()
    def activate():
        while guard.hasPendingConnections():
            guard.nextPendingConnection().deleteLater()
        window.showNormal()
        window.raise_()
        window.activateWindow()
    guard.newConnection.connect(activate)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
