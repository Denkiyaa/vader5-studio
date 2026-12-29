"""Ana pencere, tepsi simgesi ve arayüzün başlatılması."""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QMainWindow, QMenu, QPushButton,
                               QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from . import APP_ID, APP_NAME, config as cfg, pages
from .client import Client, Settings, service
from .widgets import ACCENT, BG, CARD, DIM, OK, STYLE, TEXT, WARN, Check, Combo, label

PROBLEMS = {
    "no_device": "Kumanda bulunamadı. Alıcıyı ya da kabloyu tak ve kumandayı aç.",
    "silent": "Alıcı takılı ama kumanda yanıt vermiyor. Kumandayı açmak için Home tuşuna bas.",
    "starting": "Kumanda hazırlanıyor…",
    "permission": "Kumandaya erişim izni yok. Alıcıyı çıkarıp yeniden tak; düzelmezse oturumu kapatıp aç.",
    "uinput": "Sanal kol oluşturulamadı (/dev/uinput izni yok). Oturumu kapatıp aç.",
    "open_failed": "Kumanda açılamadı; başka bir program kullanıyor olabilir. Alıcıyı çıkarıp yeniden tak.",
}


def icon() -> QIcon:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.svg")
    return QIcon(path)


def tray_icon(active: bool) -> QIcon:
    if active:
        return icon()
    pixmap = icon().pixmap(64, 64)
    grey = QPixmap(pixmap.size())
    grey.fill(Qt.GlobalColor.transparent)
    painter = QPainter(grey)
    painter.setOpacity(0.4)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return QIcon(grey)


def autostart_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "autostart", f"{APP_ID}-tray.desktop")


class Window(QMainWindow):
    def __init__(self, client: Client | None = None, first_run: bool = False):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 800)
        self.setMinimumSize(900, 600)
        self.client = client or Client(parent=self)
        self.settings = Settings(self.client)
        self.last_status: dict = {}
        self._first_run = first_run
        self.stay_in_tray = False
        self.on_hidden = lambda: None

        self.side = QListWidget(objectName="side")
        self.side.setFixedWidth(210)
        self.stack = QStackedWidget()
        self.pages = [cls(self.settings) for cls in (
            pages.Overview, pages.Buttons, pages.Macros, pages.Sticks, pages.Triggers, pages.Gyro, pages.Rumble,
            pages.Lights, pages.Profiles, pages.Device)]
        for page in self.pages:
            self.side.addItem(page.title)
            self.stack.addWidget(page)
        self.side.currentRowChanged.connect(self._page_changed)
        self.pages[8].open_editor = lambda: self.side.setCurrentRow(1)

        self.scope = Combo()
        self.scope.setMinimumWidth(220)
        self.scope.setAccessibleName("Düzenlenen profil")
        self.scope.chosen.connect(self.settings.set_scope)
        self.state = label("", "dim")
        self.saved = label("", "dim")
        top = QHBoxLayout()
        top.setContentsMargins(28, 12, 28, 0)
        top.setSpacing(12)
        top.addWidget(label("Düzenlenen:", "dim"))
        top.addWidget(self.scope)
        top.addWidget(self.saved)
        top.addStretch(1)
        top.addWidget(self.state)

        self.banner = QFrame(objectName="banner")
        line = QHBoxLayout(self.banner)
        self.banner_text = label("", wrap=True)
        self.banner_button = QPushButton()
        self.banner_button.clicked.connect(self._banner_action)
        line.addWidget(self.banner_text, 1)
        line.addWidget(self.banner_button)
        banner_box = QHBoxLayout()
        banner_box.setContentsMargins(28, 10, 28, 0)
        banner_box.addWidget(self.banner)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        logo = QLabel(f"  {APP_NAME}")
        logo.setStyleSheet("background: #101216; font-size: 16px; font-weight: 600; padding: 18px 8px 10px 8px;")
        self.tray_check = Check("Açılışta tepside dur", self._autostart)
        self.tray_check.setChecked(os.path.exists(autostart_path()))
        self.tray_check.setStyleSheet("background: #101216; padding: 14px;")
        left.addWidget(logo)
        left.addWidget(self.side, 1)
        left.addWidget(self.tray_check)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addLayout(top)
        right.addLayout(banner_box)
        right.addWidget(self.stack, 1)
        root = QWidget(objectName="page")
        box = QHBoxLayout(root)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addLayout(left)
        box.addLayout(right, 1)
        self.setCentralWidget(root)

        self.settings.changed.connect(self._fill_scope)
        self.settings.saved.connect(self._on_saved)
        self.client.connected.connect(self._on_connected)
        self.client.status.connect(self._on_status)
        self.client.input.connect(lambda m: self.stack.currentWidget().on_input(m))
        self._fill_scope()
        self.side.setCurrentRow(0)
        self._show_offline()
        self.client.connect_now()
        if first_run:
            QTimer.singleShot(1500, lambda: self.client.online or self._start_service())

    # --- Servis ---

    def _start_service(self) -> None:
        ok, error = service("enable", "--now")
        if not ok:
            self._set_banner(f"Sürücü başlatılamadı: {error}", "Yeniden dene", "start")

    def _on_connected(self, on: bool) -> None:
        if on:
            self.client.call("hello", self._hello)
            self.client.call("watch", on=self.isVisible())
        else:
            self._show_offline()

    def _hello(self, error, result) -> None:
        if not error:
            self.settings.load(result["config"])
            self._on_status(result["status"])
            if self._first_run:  # ayar dosyası oluşsun; kapatılan sürücü sonraki açılışta zorla başlatılmasın
                self._first_run = False
                self.settings.save()

    def _show_offline(self) -> None:
        self.stack.setEnabled(False)
        self.state.setText("Sürücü kapalı")
        self._set_banner("Sürücü servisi çalışmıyor.", "Sürücüyü başlat", "start")

    def _on_status(self, s: dict) -> None:
        self.last_status = s
        self.stack.setEnabled(True)
        color = OK if s["connected"] else WARN
        battery = f" · %{s['battery']}" if s["connected"] and s["battery"] is not None else ""
        self.state.setText(f'<span style="color:{color}">●</span> {"Bağlı" if s["connected"] else "Bağlı değil"}{battery}')
        for page in self.pages:
            page.on_status(s)
        if s.get("config_error"):
            self._set_banner(f"Ayar dosyası bozuk, varsayılanlar kullanılıyor. {s['config_error']}")
        elif s["allowed"] is False and not s["connected"]:
            self._set_banner("Kumanda, başka programların girişleri okumasına izin vermiyor.", "İzin ver", "allow")
        elif s["problem"] and not (s["connected"] and s["problem"] == "silent"):
            self._set_banner(PROBLEMS.get(s["problem"], s["problem"]))
        else:
            self.banner.hide()

    def _set_banner(self, text: str, button: str = "", action: str = "") -> None:
        self.banner_text.setText(text)
        self.banner_button.setText(button)
        self.banner_button.setVisible(bool(button))
        self._action = action
        self.banner.show()

    def _banner_action(self) -> None:
        if self._action == "start":
            self._start_service()
            self.client.connect_now()
        elif self._action == "allow":
            self.client.call("allow_third_party")

    # --- Pencere ---

    def _page_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.pages[index].reload()
        if self.last_status:
            self.pages[index].on_status(self.last_status)

    def _fill_scope(self) -> None:
        self.scope.fill([(None, "Genel ayarlar")] + [(p["name"], p["name"]) for p in self.settings.config["profiles"]])
        self.scope.select(self.settings.scope)

    def _on_saved(self, error: str) -> None:
        self.saved.setText(f"⚠ {error}" if error else "Kaydedildi")
        if not error:
            QTimer.singleShot(1500, lambda: self.saved.text() == "Kaydedildi" and self.saved.setText(""))

    def _autostart(self, on: bool) -> None:
        path = autostart_path()
        if on:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"[Desktop Entry]\nType=Application\nName={APP_NAME}\nExec=vader5-studio tray\nIcon={APP_ID}\nTryExec=vader5-studio\n")
        elif os.path.exists(path):
            os.unlink(path)

    def showEvent(self, event):  # noqa: N802
        self.client.call("watch", on=True)
        super().showEvent(event)

    def closeEvent(self, event):  # noqa: N802
        self.settings.save() if self.settings._timer.isActive() else None
        self.client.call("watch", on=False)
        if self.stay_in_tray:
            event.ignore()
            self.hide()
            self.on_hidden()
        else:
            event.accept()
            QTimer.singleShot(100, QApplication.quit)


class Tray(QSystemTrayIcon):
    def __init__(self, window: Window):
        super().__init__(tray_icon(False), window)
        self.window, self._active, self._warned = window, False, False
        menu = QMenu()
        for text, action in (("Aç", self.open), ("Çıkış (sürücü çalışmayı sürdürür)", self.quit)):
            item = QAction(text, menu)
            item.triggered.connect(action)
            menu.addAction(item)
        self._menu = menu
        self._told = False
        window.stay_in_tray = True
        window.on_hidden = self._hidden
        self.setContextMenu(menu)
        self.setToolTip(APP_NAME)
        self.activated.connect(lambda reason: reason == self.ActivationReason.Trigger and self.open())
        window.client.status.connect(self.update_status)

    def open(self) -> None:
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def quit(self) -> None:
        self.window.stay_in_tray = False
        self.window.close()

    def _hidden(self) -> None:
        if not self._told:
            self._told = True
            self.showMessage(APP_NAME, "Tepside çalışmaya devam ediyor. Açmak için simgeye tıkla.", icon())

    def update_status(self, s: dict) -> None:
        if s["connected"] != self._active:
            self._active = s["connected"]
            self.setIcon(tray_icon(self._active))
        battery, limit = s["battery"], self.window.settings.config["general"]["low_battery"]
        text = "Bağlı değil" if not s["connected"] else f"Pil %{battery}" if battery is not None else "Bağlı"
        self.setToolTip(f"{APP_NAME}\n{text}")
        if battery is None or not s["connected"]:
            return
        if s["charging"] or battery > limit:
            self._warned = False
        elif limit and not self._warned:
            self._warned = True
            self.showMessage(APP_NAME, f"Kumandanın pili azaldı: %{battery}", self.MessageIcon.Warning)


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in ((roles.Window, BG), (roles.Base, "#14161b"), (roles.AlternateBase, CARD), (roles.Button, "#2a2e38"),
                        (roles.Text, TEXT), (roles.WindowText, TEXT), (roles.ButtonText, TEXT), (roles.ToolTipText, TEXT),
                        (roles.ToolTipBase, CARD), (roles.Highlight, ACCENT), (roles.HighlightedText, "#1b0d05"),
                        (roles.PlaceholderText, DIM)):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def main(tray: bool = False) -> int:
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(icon())
    name = os.path.join(os.path.dirname(cfg.runtime_socket()), "vader5-studio-gui.sock")
    probe = QLocalSocket()
    probe.connectToServer(name)
    if probe.waitForConnected(300):  # zaten açık: onun penceresini öne getir
        probe.write(b"tray" if tray else b"open")
        probe.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(name)
    apply_theme(app)
    window = Window(first_run=not os.path.exists(cfg.config_path()))
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    server.listen(name)
    app.setQuitOnLastWindowClosed(False)
    has_tray = QSystemTrayIcon.isSystemTrayAvailable()
    if has_tray:
        Tray(window).show()
    if not (tray and has_tray):
        window.show()

    def knock():
        connection = server.nextPendingConnection()

        def read():
            if bytes(connection.readAll()) == b"open":
                window.show()
                window.raise_()
                window.activateWindow()

        connection.readyRead.connect(read)
        connection.disconnected.connect(connection.deleteLater)
        read()

    server.newConnection.connect(knock)
    code = app.exec()
    window.client.close()
    return code
