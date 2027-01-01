"""The GUI connected to a running service (with a fake controller)."""

import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QEventLoop, QPointF, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox, QPushButton

from fake_controller import FakeController  # noqa: F401
from test_daemon import Rig
from vader5studio import gui, pages, protocol as p
from vader5studio.client import Client

app = QApplication.instance() or QApplication([])
gui.apply_theme(app)


def until(check, timeout=5000):
    loop, timer = QEventLoop(), QTimer(interval=10)
    timer.timeout.connect(lambda: check() and loop.quit())
    timer.start()
    QTimer.singleShot(timeout, loop.quit)
    loop.exec()
    timer.stop()
    assert check(), "timed out"


def push(page, text):
    next(b for b in page.findChildren(QPushButton) if b.text() == text).click()


class GuiTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = mock.patch.dict(os.environ, XDG_CONFIG_HOME=home.name)
        patch.start()
        self.addCleanup(patch.stop)

    def open(self, **fake):
        rig = Rig(**fake)
        self.addCleanup(rig.close)
        window = gui.Window(Client(rig.path))
        self.addCleanup(window.client.close)
        window.show()
        until(lambda: window.last_status.get("connected") or fake.get("allowed") is False and window.last_status)
        return rig, window

    def test_remap_reaches_config_file(self):
        rig, w = self.open()
        w.side.setCurrentRow(1)
        page = w.pages[1]
        scale, left, top = page.view._view()
        x, y, bw, bh = page.view.BOX["M3"]
        QTest.mouseClick(page.view, Qt.MouseButton.LeftButton, pos=QPointF(left + (x + bw / 2) * scale, top + (y + bh / 2) * scale).toPoint())
        self.assertEqual(page.current, "M3")
        page.editor.kind.select("key")
        page.editor.kind.chosen.emit("key")
        self.assertTrue(page.editor.key.isChecked())
        for kind, codes in ((QEvent.Type.KeyPress, (29, 46)), (QEvent.Type.KeyRelease, (46,))):
            for code in codes:
                app.sendEvent(page.editor.key, QKeyEvent(kind, 0, Qt.KeyboardModifier.NoModifier, code + 8, 0, 0))
        path = os.path.join(rig.dir.name, "config.json")
        until(lambda: os.path.exists(path) and "KEY_LEFTCTRL+KEY_C" in open(path).read())
        with open(path) as f:
            self.assertEqual(json.load(f)["base"]["buttons"]["M3"]["action"], "key:KEY_LEFTCTRL+KEY_C")
        push(page, "Reset this button")
        until(lambda: rig.daemon.config["base"]["buttons"] == {})

    def test_controller_press_selects_button(self):
        rig, w = self.open()
        w.side.setCurrentRow(1)
        rig.fake.state = p.Input(bits=p.bits_for("RM"))
        until(lambda: w.pages[1].current == "RM")

    def test_macro_record_assign_delete(self):
        rig, w = self.open()
        w.side.setCurrentRow(2)
        page = w.pages[2]
        with mock.patch.object(QInputDialog, "getText", return_value=("Combo", True)):
            push(page, "New macro")
        page.record.setChecked(True)
        for names in (("A",), ("A", "B"), ("B",), ()):
            rig.fake.state = p.Input(bits=p.bits_for(*names))
            until(lambda: page.recording["held"] == set(names))
        page.record.setChecked(False)
        self.assertEqual([(s["action"], s["kind"]) for s in page.macro["steps"]],
                         [("pad:A", "press"), ("pad:B", "press"), ("pad:A", "release"), ("pad:B", "release")])
        w.side.setCurrentRow(1)
        w.pages[1]._select("M1")
        w.pages[1].editor.kind.select("macro")
        w.pages[1].editor.kind.chosen.emit("macro")
        until(lambda: rig.daemon.config["base"]["buttons"].get("M1", {}).get("action") == "macro:Combo")
        w.side.setCurrentRow(2)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            push(page, "Delete")
        until(lambda: rig.daemon.config["macros"] == {} and rig.daemon.config["base"]["buttons"] == {})
        self.assertEqual(w.saved.text().count("⚠"), 0)

    def test_profile_scope(self):
        rig, w = self.open()
        w.settings.config["profiles"].append({"name": "Game", "app_id": 42, "process": "", "overrides": {}})
        w.settings.set_scope("Game")
        w.side.setCurrentRow(3)
        w.pages[3].parts["left"][1]["deadzone"].slider.setValue(20)
        until(lambda: rig.daemon.config["profiles"] and rig.daemon.config["profiles"][0]["overrides"])
        self.assertEqual(rig.daemon.config["profiles"][0]["overrides"]["sticks"]["left"]["deadzone"], 0.2)
        self.assertNotEqual(rig.daemon.config["base"]["sticks"]["left"]["deadzone"], 0.2)
        w.pages[3].scope_reset.click()
        until(lambda: not rig.daemon.config["profiles"][0]["overrides"])

    def test_every_slider_and_choice_is_accepted_by_service(self):
        for gpa6 in (False, True):
            rig, w = self.open(gpa6=gpa6)
            errors = []
            w.settings.saved.connect(lambda e: e and errors.append(e))
            for index in (3, 4, 5, 6, 7):
                w.side.setCurrentRow(index)
                page = w.pages[index]
                for combo in page.findChildren(pages.Combo):
                    for i in range(combo.count()):
                        combo.setCurrentIndex(i)
                        combo.chosen.emit(combo.currentData())
                        w.settings.save()
                for slider in page.findChildren(pages.Slider):
                    for value in (slider.slider.minimum(), slider.slider.maximum()):
                        slider.slider.setValue(value)
                        w.settings.save()
            done = []
            w.client.call("hello", lambda *a: done.append(a))
            until(lambda: done)
            self.assertEqual(errors, [])

    def test_permission_banner(self):
        rig, w = self.open(gpa6=True, allowed=False)
        until(lambda: w.banner_button.text() == "Allow")
        w.banner_button.click()
        until(lambda: w.last_status["connected"])
        until(lambda: w.banner.isHidden())

    def test_service_gone(self):
        rig, w = self.open()
        rig.daemon.running = False
        until(lambda: not w.client.online)
        self.assertFalse(w.stack.isEnabled())
        self.assertEqual(w.banner_button.text(), "Start driver")

    def test_tray_low_battery_once(self):
        _rig, w = self.open()
        tray = gui.Tray(w)
        with mock.patch.object(tray, "showMessage") as show:
            for battery in (50, 15, 14):
                tray.update_status({"connected": True, "battery": battery, "charging": False})
        self.assertEqual(show.call_count, 1)

    def test_close_goes_to_tray_and_menu_quits(self):
        _rig, w = self.open()
        tray = gui.Tray(w)
        with mock.patch.object(tray, "showMessage") as show:
            w.close()
            w.show()
            w.close()
        self.assertTrue(w.isHidden())
        self.assertEqual(show.call_count, 1)
        self.assertTrue(w.client.online)
        with mock.patch.object(QApplication, "quit"):
            tray.quit()
        self.assertFalse(w.stay_in_tray)

    def test_autostart_file(self):
        _rig, w = self.open()
        w._autostart(True)
        self.assertTrue(os.path.exists(gui.autostart_path()))
        w._autostart(False)
        self.assertFalse(os.path.exists(gui.autostart_path()))


if __name__ == "__main__":
    unittest.main()
