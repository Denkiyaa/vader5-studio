"""Takes a screenshot of every page of the GUI with a fake controller: python3 shots.py FOLDER"""

import os
import sys

from fake_controller import FakeController  # noqa: F401  (sets the path)
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from test_daemon import Rig
from vader5studio import gui, protocol as p
from vader5studio.client import Client


def spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


rig = Rig(edge=True, gpa6="gpa6" in sys.argv)
rig.configure(buttons={"M1": {"action": "key:KEY_LEFTCTRL+KEY_C"}, "M2": {"action": "macro:Combo"}, "LM": {"action": "gyro"},
                       "RB": {"action": "default", "turbo": 12}},
              macros={"Combo": {"steps": [{"action": "pad:A"}, {"action": "key:KEY_E", "kind": "press"}, {"action": "key:KEY_E", "kind": "release"}]}},
              gyro={"output": "mouse", "activation": "hold"}, led={"effect": "breath", "colors": ["#ff5a1f", "#3b82f6"]},
              sticks={"left": {"curve": 1.6, "deadzone": 0.1}}, profiles=[{"name": "Elden Ring", "app_id": 1245620, "overrides": {}}])
rig.fake.state = p.Input(lx=18000, ly=22000, lt=140, bits=p.bits_for("A", "M4", "LT"))
app = QApplication([])
gui.apply_theme(app)
window = gui.Window(Client(rig.path))
window.show()
spin(900)
out = sys.argv[1]
for i, page in enumerate(window.pages):
    window.side.setCurrentRow(i)
    spin(120)
    window.grab().save(os.path.join(out, f"{i}.png"))
window.client.close()
rig.close()
