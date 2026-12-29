"""Arayüz sayfaları."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QTableWidget, QVBoxLayout, QWidget)

from . import config as cfg, games
from .client import Settings, service
from .protocol import EFFECTS
from .widgets import (DIM, ActionEditor, Check, Combo, ControllerView, CurveView, NoWheel, Slider, button_name, card,
                      describe, label, percent, row)


class Page(QScrollArea):
    title = ""
    section: str | None = None  # profil bazında özelleştirilebilen bölüm

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings, self.client = settings, settings.client
        self.setWidgetResizable(True)
        self.setFrameShape(self.Shape.NoFrame)
        content = QWidget(objectName="content")
        self.setWidget(content)
        self.box = QVBoxLayout(content)
        self.box.setContentsMargins(28, 22, 28, 28)
        self.box.setSpacing(16)
        head = QHBoxLayout()
        head.addWidget(label(self.title, "title"))
        head.addStretch(1)
        self.scope_note = label("", "dim")
        self.scope_reset = QPushButton("Genel ayara dön")
        self.scope_reset.clicked.connect(self._reset_scope)
        head.addWidget(self.scope_note)
        head.addWidget(self.scope_reset)
        self.box.addLayout(head)
        self.build()
        self.box.addStretch(1)
        settings.changed.connect(self.reload)
        self.reload()

    def _reset_scope(self) -> None:
        self.settings.clear(self.section)

    def _update_scope(self) -> None:
        scoped = bool(self.section and self.settings.profile())
        custom = scoped and self.settings.is_custom(self.section)
        self.scope_note.setText(f"“{self.settings.scope}” profiline özel" if custom else
                                "Genel ayar kullanılıyor; değiştirirsen bu profile özel olur" if scoped else "")
        self.scope_reset.setVisible(custom)

    def reload(self) -> None:
        self._update_scope()
        self.refresh()

    def store(self, value: dict) -> None:
        self.settings.set(self.section, value)
        self._update_scope()

    def build(self) -> None: ...

    def refresh(self) -> None: ...

    def on_status(self, status: dict) -> None: ...

    def on_input(self, message: dict) -> None: ...


class Overview(Page):
    title = "Genel Bakış"

    def build(self):
        cards = QHBoxLayout()
        self.values = {}
        for key, name in (("model", "Kumanda"), ("battery", "Pil"), ("link", "Bağlantı"), ("profile", "Etkin profil")):
            frame, box = card()
            box.setSpacing(4)
            box.addWidget(label(name, "dim"))
            self.values[key] = label("–", "cardTitle", True)
            box.addWidget(self.values[key])
            cards.addWidget(frame, 1)
        self.box.addLayout(cards)
        frame, box = card("Canlı görünüm", "Tuşlara basıp çubukları oynatarak kumandayı dene.")
        self.view = ControllerView()
        self.view.setMinimumHeight(360)
        box.addWidget(self.view)
        self.box.addWidget(frame)
        line = QHBoxLayout()
        line.addWidget(label("Profili elle değiştir"))
        self.profile = Combo()
        self.profile.chosen.connect(lambda name: self.client.call("select_profile", name=name))
        line.addWidget(self.profile)
        line.addWidget(label("Profili olan bir oyun açıldığında kendiliğinden değişir.", "dim", True), 1)
        self.box.addLayout(line)

    def refresh(self):
        current = self.profile.currentData()
        self.profile.fill([(None, "Genel")] + [(p["name"], p["name"]) for p in self.settings.config["profiles"]])
        self.profile.select(current)

    def on_status(self, s):
        on = s.get("connected")
        self.values["model"].setText((s.get("model") or "Bağlı değil") + (f"\nFirmware {s['firmware']}" if s.get("firmware") else ""))
        battery = s.get("battery")
        self.values["battery"].setText("–" if battery is None else f"%{battery}" + (" · şarj oluyor" if s.get("charging") else ""))
        self.values["link"].setText(f"{'Kablosuz alıcı' if s['wireless'] else 'USB kablo'}\n{s['rate']:.0f} rapor/sn" if on else "–")
        self.values["profile"].setText(s.get("profile") or "Genel")
        self.profile.select(s.get("profile"))
        if not on:
            self.view.clear()

    def on_input(self, message):
        self.view.set_input(message)


class Buttons(Page):
    title = "Tuşlar"
    section = "buttons"

    def build(self):
        self.current = "M1"
        layers = QHBoxLayout()
        self.normal, self.shift = QPushButton("Normal", checkable=True), QPushButton("Shift katmanı", checkable=True)
        for button, section in ((self.normal, "buttons"), (self.shift, "shift_buttons")):
            button.clicked.connect(lambda _c, s=section: self._layer(s))
            layers.addWidget(button)
        layers.addWidget(label("Shift katmanı, “Shift” atadığın tuş basılıyken geçerli olan ikinci tuş takımıdır.", "dim", True), 1)
        self.box.addLayout(layers)
        body = QHBoxLayout()
        frame, box = card("", "Düzenlemek için çizimdeki tuşa tıkla ya da kumandada tuşa bas.")
        self.view = ControllerView(clickable=True)
        self.view.clicked.connect(self._select)
        box.addWidget(self.view, 1)
        body.addWidget(frame, 3)
        frame, box = card()
        self.name = label("", "cardTitle")
        self.editor = ActionEditor()
        self.editor.changed.connect(lambda action: self._edit(action=action))
        self.note = label("", "dim", True)
        self.turbo = Slider("Turbo", 0, 30, 1, lambda v: f"{v:.0f} /sn" if v else "Kapalı")
        self.turbo.changed.connect(lambda v: self._edit(turbo=int(v)))
        self.toggle = Check("Bir basışta aç, tekrar basınca kapat", lambda on: self._edit(turbo_toggle=on))
        reset = QPushButton("Bu tuşu sıfırla")
        reset.clicked.connect(lambda: self._edit(action="default", turbo=0, turbo_toggle=False, redraw=True))
        for widget in (self.name, self.editor, self.note, self.turbo, self.toggle, reset):
            box.addWidget(widget)
        box.addWidget(label("Atanmış tuşlar", "cardTitle"))
        self.summary = label("", "dim", True)
        box.addWidget(self.summary)
        box.addStretch(1)
        body.addWidget(frame, 2)
        self.box.addLayout(body)

    def _layer(self, section):
        self.section = section
        self.reload()

    def _select(self, name):
        self.current = name
        self.refresh()

    def _edit(self, redraw=False, **changes):
        table = self.settings.get(self.section)
        binding = {"action": "default", "turbo": 0, "turbo_toggle": False} | table.get(self.current, {}) | changes
        if binding["action"] == "default" and not binding["turbo"]:
            table.pop(self.current, None)
        else:
            table[self.current] = binding
        self.store(table)
        self._summary(table)
        if redraw:
            self.refresh()

    def _summary(self, table):
        self.view.mapped = set(table)
        self.view.update()
        lines = [f"{button_name(b)} → {describe(v['action'])}" + (f" · turbo {v['turbo']}/sn" if v["turbo"] else "")
                 for b, v in table.items()]
        self.summary.setText("\n".join(lines) or "Henüz atama yok.")
        action = table.get(self.current, {}).get("action", "default")
        self.toggle.setEnabled(bool(table.get(self.current, {}).get("turbo")))
        self.turbo.setEnabled(action.split(":")[0] in ("default", "pad", "key", "mouse"))
        self.note.setText("Turbo tuşu kumandadan yalnızca kısa bir vuruş olarak gelir; “basılı tut” türü eylemler bu tuşta "
                          "çalışmaz." if self.current == "TURBO" else "")
        self.note.setVisible(self.current == "TURBO")

    def refresh(self):
        self.normal.setChecked(self.section == "buttons")
        self.shift.setChecked(self.section == "shift_buttons")
        table = self.settings.get(self.section)
        binding = table.get(self.current, {})
        self.view.selected = self.current
        self.name.setText(button_name(self.current))
        self.editor.set_macros(self.settings.config["macros"])
        self.editor.set(binding.get("action", "default"))
        self.turbo.set(binding.get("turbo", 0))
        self.toggle.setChecked(binding.get("turbo_toggle", False))
        self._summary(table)

    def on_input(self, message):
        fresh = [b for b in message["buttons"] if b not in self.view.pressed]
        self.view.set_input(message)
        if fresh and not self.editor.key.isChecked():
            self._select(fresh[0])


class Spin(NoWheel, QSpinBox):
    pass


class Macros(Page):
    title = "Makrolar"
    STEP = {"action": "pad:A", "kind": "tap", "delay": 50}

    def build(self):
        self.recording = None
        body = QHBoxLayout()
        frame, box = card("Makrolar")
        frame.setFixedWidth(230)
        self.list = QListWidget(objectName="list")
        self.list.currentRowChanged.connect(lambda _r: self._show())
        box.addWidget(self.list)
        for text, action in (("Yeni makro", self._add), ("Yeniden adlandır", self._rename), ("Sil", self._delete)):
            button = QPushButton(text)
            button.clicked.connect(action)
            box.addWidget(button)
        body.addWidget(frame)
        self.panel, box = card()
        self.mode = Combo((("once", "Bir kez oynat"), ("hold", "Basılı tutarken tekrarla"), ("toggle", "Aç / kapat, açıkken tekrarla")))
        self.mode.chosen.connect(lambda v: self._change(mode=v))
        self.gap = Spin(minimum=0, maximum=60000, singleStep=10, suffix=" ms")
        self.gap.valueChanged.connect(lambda v: self._change(gap=v))
        box.addLayout(row("Oynatma", self.mode))
        box.addLayout(row("Tekrar arası bekleme", self.gap))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Eylem", "Tür", "Sonra bekle"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 130)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setMinimumHeight(330)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        box.addWidget(self.table)
        buttons = QHBoxLayout()
        self.record = QPushButton("Kumandadan kaydet", checkable=True)
        self.record.toggled.connect(self._record)
        for text, action in (("Adım ekle", self._add_step), ("Yukarı", lambda: self._move(-1)),
                             ("Aşağı", lambda: self._move(1)), ("Adımı sil", self._delete_step)):
            button = QPushButton(text)
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.record)
        box.addLayout(buttons)
        self.hint = label("Makroyu bir tuşa atamak için Tuşlar sayfasında “Makro” seç.", "dim", True)
        box.addWidget(self.hint)
        body.addWidget(self.panel, 1)
        self.box.addLayout(body)

    @property
    def name(self):
        item = self.list.currentItem()
        return item.text() if item else None

    @property
    def macro(self):
        return self.settings.config["macros"].get(self.name)

    def refresh(self):
        current = self.name
        names = list(self.settings.config["macros"])
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(names)
        self.list.setCurrentRow(names.index(current) if current in names else 0 if names else -1)
        self.list.blockSignals(False)
        self._show()

    def _show(self):
        macro = self.macro
        self.panel.setEnabled(macro is not None)
        self.table.setRowCount(0)
        if macro is None:
            return
        self.mode.select(macro["mode"])
        self.gap.blockSignals(True)
        self.gap.setValue(int(macro["gap"]))
        self.gap.blockSignals(False)
        for index, step in enumerate(macro["steps"]):
            self.table.insertRow(index)
            editor = ActionEditor(("pad", "key", "mouse", "wheel"))
            editor.set(step["action"])
            editor.changed.connect(lambda v, i=index: self._set_step(i, action=v))
            kind = Combo((("tap", "Bas-bırak"), ("press", "Bas"), ("release", "Bırak")))
            kind.select(step["kind"])
            kind.chosen.connect(lambda v, i=index: self._set_step(i, kind=v))
            delay = Spin(minimum=0, maximum=60000, singleStep=10, suffix=" ms")
            delay.setValue(int(step["delay"]))
            delay.valueChanged.connect(lambda v, i=index: self._set_step(i, delay=v))
            for column, widget in enumerate((editor, kind, delay)):
                self.table.setCellWidget(index, column, widget)

    def _change(self, **values):
        if self.macro is not None:
            self.macro.update(values)
            self.settings.touch()

    def _set_step(self, index, **values):
        self.macro["steps"][index].update(values)
        self.settings.touch()

    def _ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "Makro adı:", text=text)
        name = name.strip()
        if ok and name in self.settings.config["macros"] and name != text:
            QMessageBox.warning(self, title, "Bu adda bir makro zaten var.")
            return None
        return name if ok and name else None

    def _add(self):
        if name := self._ask_name("Yeni makro"):
            self.settings.config["macros"][name] = {"mode": "once", "gap": 100, "steps": [dict(self.STEP)]}
            self.settings.touch()
            self.refresh()
            self.list.setCurrentRow(self.list.count() - 1)

    def _tables(self):
        config = self.settings.config
        for holder in (config["base"], *(p["overrides"] for p in config["profiles"])):
            for section in ("buttons", "shift_buttons"):
                if section in holder:
                    yield holder[section]

    def _rename(self):
        old = self.name
        if old and (name := self._ask_name("Yeniden adlandır", old)) and name != old:
            macros = self.settings.config["macros"]
            self.settings.config["macros"] = {name if k == old else k: v for k, v in macros.items()}
            for table in self._tables():
                for binding in table.values():
                    if binding["action"] == f"macro:{old}":
                        binding["action"] = f"macro:{name}"
            self.list.currentItem().setText(name)
            self.settings.touch()
            self.settings.changed.emit()

    def _delete(self):
        name = self.name
        if not name or QMessageBox.question(self, "Makroyu sil", f"“{name}” silinsin mi? Atandığı tuşlar varsayılana döner.") \
                != QMessageBox.StandardButton.Yes:
            return
        del self.settings.config["macros"][name]
        for table in self._tables():
            for button in [b for b, v in table.items() if v["action"] == f"macro:{name}"]:
                del table[button]
        self.settings.touch()
        self.settings.changed.emit()

    def _add_step(self):
        row_index = self.table.currentRow()
        at = row_index + 1 if row_index >= 0 else len(self.macro["steps"])
        self.macro["steps"].insert(at, dict(self.STEP))
        self._steps_changed(at)

    def _delete_step(self):
        at = self.table.currentRow()
        if at >= 0:
            del self.macro["steps"][at]
            self._steps_changed(min(at, len(self.macro["steps"]) - 1))

    def _move(self, by):
        at, steps = self.table.currentRow(), self.macro["steps"]
        if at >= 0 and 0 <= at + by < len(steps):
            steps[at], steps[at + by] = steps[at + by], steps[at]
            self._steps_changed(at + by)

    def _steps_changed(self, select):
        self.settings.touch()
        self._show()
        self.table.selectRow(select)

    def _record(self, on):
        self.record.setText("Kaydı bitir" if on else "Kumandadan kaydet")
        if on:
            self.recording = {"events": [], "held": set()}
            self.hint.setText("Kayıt sürüyor: kumandada tuşlara bas, sonra “Kaydı bitir”e tıkla. Mevcut adımların yerini alır.")
            return
        recording, self.recording = self.recording, None
        self.hint.setText("Makroyu bir tuşa atamak için Tuşlar sayfasında “Makro” seç.")
        if recording and recording["events"] and self.macro is not None:
            self.macro["steps"] = steps_from(recording["events"])
            self._steps_changed(0)

    def on_input(self, message):
        if self.recording is None:
            return
        now, held = set(message["buttons"]), self.recording["held"]
        for name in sorted(now - held):
            self.recording["events"].append((message["t"], name, "press"))
        for name in sorted(held - now):
            self.recording["events"].append((message["t"], name, "release"))
        self.recording["held"] = now

    def hideEvent(self, event):  # noqa: N802
        self.record.setChecked(False)
        super().hideEvent(event)


def steps_from(events) -> list[dict]:
    """Kaydedilen (ms, tuş, basma/bırakma) olaylarını makro adımlarına çevirir."""
    pressed, clean = set(), []
    for at, name, kind in events:
        if kind == "release" and name not in pressed:
            continue
        (pressed.add if kind == "press" else pressed.discard)(name)
        clean.append((at, name, kind))
    clean += [(clean[-1][0] + 30, name, "release") for name in sorted(pressed)] if clean else []
    steps = [{"action": f"pad:{name}", "kind": kind, "delay": (clean[i + 1][0] - at) if i + 1 < len(clean) else 0}
             for i, (at, name, kind) in enumerate(clean)]
    return steps[:500]


class Sticks(Page):
    title = "Çubuklar"
    section = "sticks"
    MODES = (("stick", "Normal çubuk"), ("mouse", "Fare imleci"), ("wasd", "W A S D"), ("arrows", "Ok tuşları"), ("scroll", "Kaydırma"))

    def build(self):
        line = QHBoxLayout()
        self.parts = {}
        for side, name in (("left", "Sol çubuk"), ("right", "Sağ çubuk")):
            frame, box = card(name)
            mode = Combo(self.MODES)
            mode.chosen.connect(lambda v, s=side: self._set(s, "mode", v))
            box.addLayout(row("Görevi", mode))
            sliders = {
                "deadzone": Slider("Ölü bölge", 0, 0.5, 0.01, percent, "Çubuk kendiliğinden kayıyorsa artır."),
                "outer": Slider("Dış ölü bölge", 0, 0.3, 0.01, percent, "Tam itişe daha erken ulaşır."),
                "curve": Slider("Tepki eğrisi", 0.4, 3, 0.05, lambda v: f"{v:.2f}", "1 düz; üstü merkezde daha hassas, altı daha hızlı."),
                "speed": Slider("Hız", 100, 3000, 50, lambda v: f"{v:.0f}", "Fare ve kaydırma görevinde kullanılır."),
            }
            for key, slider in sliders.items():
                slider.changed.connect(lambda v, s=side, k=key: self._set(s, k, v))
                box.addWidget(slider)
            checks = {k: Check(t, lambda on, s=side, k=k: self._set(s, k, on))
                      for k, t in (("invert_x", "Yatayı ters çevir"), ("invert_y", "Dikeyi ters çevir"))}
            for check in checks.values():
                box.addWidget(check)
            curve = CurveView()
            box.addWidget(curve, 0, Qt.AlignmentFlag.AlignHCenter)
            self.parts[side] = (mode, sliders, checks, curve)
            line.addWidget(frame, 1)
        self.box.addLayout(line)
        self.swap = Check("Sol ve sağ çubuğun yerini değiştir", lambda on: self.store(self.settings.get("sticks") | {"swap": on}))
        self.box.addWidget(self.swap)

    def _set(self, side, key, value):
        data = self.settings.get("sticks")
        data[side][key] = value
        self.store(data)
        self._draw(side, data[side])

    def _draw(self, side, s):
        curve = self.parts[side][3]
        curve.function = lambda x: max(0.0, min(1.0, (x - s["deadzone"]) / max(0.01, 1 - s["outer"] - s["deadzone"]))) ** s["curve"]
        curve.update()
        self.parts[side][1]["speed"].setVisible(s["mode"] in ("mouse", "scroll"))

    def refresh(self):
        data = self.settings.get("sticks")
        self.swap.setChecked(data["swap"])
        for side, (mode, sliders, checks, _curve) in self.parts.items():
            mode.select(data[side]["mode"])
            for key, widget in sliders.items():
                widget.set(data[side][key])
            for key, widget in checks.items():
                widget.setChecked(data[side][key])
            self._draw(side, data[side])

    def on_input(self, message):
        lx, ly, rx, ry = (v / 32767 for v in message["sticks"])
        pairs = [(lx, ly), (rx, ry)]
        if self.swap.isChecked():
            pairs.reverse()
        for (x, y), side in zip(pairs, ("left", "right")):
            self.parts[side][3].set_live((x * x + y * y) ** 0.5)


class Triggers(Page):
    title = "Tetikler"
    section = "triggers"

    def build(self):
        line = QHBoxLayout()
        self.parts = {}
        for side, name in (("left", "Sol tetik (LT)"), ("right", "Sağ tetik (RT)")):
            frame, box = card(name)
            start = Slider("Başlangıç", 0, 0.9, 0.01, percent, "Bu noktaya kadar basılmamış sayılır.")
            end = Slider("Bitiş", 0.05, 1, 0.01, percent, "Bu noktada tam basılmış sayılır.")
            hair = Check("Anında ateş (hafif dokunuş = tam basış)", lambda on, s=side: self._set(s, "hair", on))
            start.changed.connect(lambda v, s=side: self._set(s, "start", v))
            end.changed.connect(lambda v, s=side: self._set(s, "end", v))
            curve = CurveView()
            for widget in (start, end, hair):
                box.addWidget(widget)
            box.addWidget(curve, 0, Qt.AlignmentFlag.AlignHCenter)
            self.parts[side] = (start, end, hair, curve)
            line.addWidget(frame, 1)
        self.box.addLayout(line)
        self.box.addWidget(label("Kumandanın arkasındaki mekanik tetik kilidi açıksa tetiğin yolu kısalır; bitiş değerini "
                                 "ona göre düşürebilirsin.", "dim", True))

    def _set(self, side, key, value):
        data = self.settings.get("triggers")
        t = data[side]
        t[key] = value
        if key == "start":
            t["end"] = max(t["end"], round(value + 0.05, 2))
        elif key == "end":
            t["start"] = max(0.0, min(t["start"], round(value - 0.05, 2)))
        self.store(data)
        self._fill(side, t)

    def _fill(self, side, t):
        start, end, hair, curve = self.parts[side]
        start.set(t["start"])
        end.set(t["end"])
        hair.setChecked(t["hair"])
        curve.function = (lambda x: float(x > max(t["start"], 0.02))) if t["hair"] else (lambda x: (x - t["start"]) / (t["end"] - t["start"]))
        curve.update()

    def refresh(self):
        data = self.settings.get("triggers")
        for side in self.parts:
            self._fill(side, data[side])

    def on_input(self, message):
        for side, value in zip(("left", "right"), message["triggers"]):
            self.parts[side][3].set_live(value / 255)


class Gyro(Page):
    title = "Gyro"
    section = "gyro"

    def build(self):
        frame, box = card("Hareketle nişan alma", "Steam Input’un gyro ayarlarını kullanacaksan çıkışı “Steam / oyun kullansın” bırak. Fare ya da "
                          "çubuk seçersen gyroyu bu program uygular ve Steam’e hareket gönderilmez.")
        self.combos = {
            "output": ("Çıkış", Combo((("off", "Steam / oyun kullansın"), ("mouse", "Fare"), ("right", "Sağ çubuk"), ("left", "Sol çubuk")))),
            "activation": ("Ne zaman çalışsın", Combo((("always", "Her zaman"), ("hold", "Gyro tuşu basılıyken"), ("toggle", "Gyro tuşuyla aç / kapat")))),
            "space": ("Dönüş ekseni", Combo((("player", "Odaya göre (önerilen)"), ("controller", "Kumandaya göre")))),
        }
        for key, (text, combo) in self.combos.items():
            combo.chosen.connect(lambda v, k=key: self._set(k, v))
            box.addLayout(row(text, combo))
        self.warning = label("", "dim", True)
        box.addWidget(self.warning)
        self.box.addWidget(frame)
        frame, box = card("Hassasiyet")
        self.sliders = {
            "sensitivity": Slider("Hassasiyet", 1, 60, 0.5, lambda v: f"{v:.1f}"),
            "vertical": Slider("Dikey oran", 0, 2, 0.05, percent),
            "tighten": Slider("Titreme yumuşatma", 0, 10, 0.5, lambda v: f"{v:.1f} °/sn", "Çok yavaş hareketleri bastırır. Ağır geliyorsa azalt."),
            "stick_min": Slider("En az çubuk itişi", 0, 0.4, 0.01, percent, "Yalnızca çubuk çıkışında: oyunun ölü bölgesini aşar."),
        }
        for key, slider in self.sliders.items():
            slider.changed.connect(lambda v, k=key: self._set(k, v))
            box.addWidget(slider)
        self.checks = {k: Check(t, lambda on, k=k: self._set(k, on))
                       for k, t in (("invert_x", "Yatayı ters çevir"), ("invert_y", "Dikeyi ters çevir"))}
        for check in self.checks.values():
            box.addWidget(check)
        self.box.addWidget(frame)
        self.box.addWidget(label("Kendiliğinden kayma olursa kumandayı birkaç saniye masaya bırak; sıfır noktası otomatik ayarlanır.", "dim", True))

    def _set(self, key, value):
        self.store(self.settings.get("gyro") | {key: value})
        self._note()

    def _note(self):
        data = self.settings.get("gyro")
        actions = {b["action"] for s in ("buttons", "shift_buttons") for b in self.settings.get(s).values()}
        missing = data["output"] != "off" and data["activation"] != "always" and "gyro" not in actions
        self.warning.setText("⚠ Henüz gyro tuşu yok: Tuşlar sayfasında bir tuşa “Gyro aç / tut” ata." if missing else "")
        self.warning.setVisible(missing)

    def refresh(self):
        data = self.settings.get("gyro")
        for key, (_t, combo) in self.combos.items():
            combo.select(data[key])
        for key, slider in self.sliders.items():
            slider.set(data[key])
        for key, check in self.checks.items():
            check.setChecked(data[key])
        self._note()

    def showEvent(self, event):  # noqa: N802
        self._note()
        super().showEvent(event)


class Rumble(Page):
    title = "Titreşim"
    section = "rumble"

    def build(self):
        frame, box = card("Titreşim gücü")
        self.sliders = {
            "left": Slider("Sol motor (güçlü)", 0, 1, 0.05, percent),
            "right": Slider("Sağ motor (hafif)", 0, 1, 0.05, percent),
            "triggers": Slider("Tetik motorları", 0, 1, 0.05, percent,
                               "Oyunun titreşimini tetiklere de verir. Kablosuzda titreşim sırasında küçük gecikme yapabilir."),
        }
        for key, slider in self.sliders.items():
            slider.changed.connect(lambda v, k=key: self.store(self.settings.get("rumble") | {k: v}))
            box.addWidget(slider)
        line = QHBoxLayout()
        for text, strong, weak in (("Güçlü motoru dene", 255, 0), ("Hafif motoru dene", 0, 255), ("İkisini dene", 255, 255)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c, a=strong, b=weak: self.client.call("test_rumble", strong=a, weak=b))
            line.addWidget(button)
        line.addStretch(1)
        box.addLayout(line)
        self.box.addWidget(frame)

    def refresh(self):
        data = self.settings.get("rumble")
        for key, slider in self.sliders.items():
            slider.set(data[key])


class Lights(Page):
    title = "Işık"
    section = "led"
    NAMES = {"controller": "Kumandanın kendi ışığı", "off": "Kapalı", "static": "Sabit renk", "breath": "Nefes",
             "cycle": "Renk geçişi", "rainbow": "Gökkuşağı", "zones": "Bölge bölge renk", "wave": "Dalga", "strobe": "Yanıp sönme"}

    def build(self):
        self.gpa6 = False
        frame, box = card("LED şeridi")
        self.effect = Combo()
        self.effect.chosen.connect(lambda v: self._set(effect=v))
        box.addLayout(row("Efekt", self.effect))
        self.colors = QHBoxLayout()
        holder = QWidget()
        holder.setLayout(self.colors)
        self.color_row = QWidget()
        self.color_row.setLayout(row("Renkler", holder))
        self.color_row.layout().setContentsMargins(0, 0, 0, 0)
        self.colors.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.color_row)
        self.brightness = Slider("Parlaklık", 0, 100, 5, lambda v: f"%{v:.0f}")
        self.brightness.changed.connect(lambda v: self._set(brightness=int(v)))
        self.speed = Slider("Hız", 1, 10, 1, lambda v: f"{v:.0f}")
        self.speed.changed.connect(lambda v: self._set(speed=int(v)))
        box.addWidget(self.brightness)
        box.addWidget(self.speed)
        self.note = label("", "dim", True)
        box.addWidget(self.note)
        self.box.addWidget(frame)

    def _set(self, **changes):
        self.store(self.settings.get("led") | changes)
        self._draw()

    def _draw(self):
        led = self.settings.get("led")
        low, high, animated, _ = EFFECTS[led["effect"]]
        self.color_row.setVisible(high > 0)
        self.speed.setVisible(animated)
        self.brightness.setVisible(led["effect"] not in ("controller", "off"))
        while self.colors.count():
            self.colors.takeAt(0).widget().deleteLater()
        colors = led["colors"][:max(high, 1)]
        while len(colors) < low:
            colors.append(colors[-1])
        for index, color in enumerate(colors):
            button = QPushButton()
            button.setFixedSize(38, 32)
            button.setAccessibleName(f"Renk {index + 1}: {color}")
            button.setToolTip(f"{color} – değiştirmek için tıkla")
            button.setStyleSheet(f"background: {color}; border: 1px solid {DIM};")
            button.clicked.connect(lambda _c, i=index: self._pick(colors, i))
            self.colors.addWidget(button)
        for text, tip, show, change in (("+", "Renk ekle", len(colors) < high, lambda: self._set(colors=colors + [colors[-1]])),
                                        ("−", "Son rengi çıkar", len(colors) > low, lambda: self._set(colors=colors[:-1]))):
            if show and high > 1:
                button = QPushButton(text, toolTip=tip)
                button.setFixedWidth(42)
                button.clicked.connect(change)
                self.colors.addWidget(button)
        spacer = QWidget()
        self.colors.addWidget(spacer, 1)

    def _pick(self, colors, index):
        chosen = QColorDialog.getColor(QColor(colors[index]), self, "Renk seç")
        if chosen.isValid():
            self._set(colors=colors[:index] + [chosen.name()] + colors[index + 1:])

    def refresh(self):
        led = self.settings.get("led")
        self.effect.fill([(k, v) for k, v in self.NAMES.items()
                          if not self.gpa6 or k == "controller" or EFFECTS[k][3] is not None or k == led["effect"]])
        self.effect.select(led["effect"])
        self.brightness.set(led["brightness"])
        self.speed.set(led["speed"])
        self._draw()

    def on_status(self, s):
        if s["gpa6"] != self.gpa6:
            self.gpa6 = s["gpa6"]
            self.refresh()
        if s.get("led_error"):
            self.note.setText(f"⚠ Işık ayarlanamadı: {s['led_error']}")
        elif self.gpa6:
            self.note.setText("7.2 firmware'inde ışık ayarı kumandada kalıcı olabilir. Özgün ayarın yedeklendi; geri almak "
                              "için “Kumandanın kendi ışığı”nı seç.")
        else:
            self.note.setText("Işık ayarı kumandaya kalıcı yazılmaz; kumandayı kapatıp açınca kendi ışığına döner, sürücü yeniden uygular.")


class GameDialog(QDialog):
    def __init__(self, parent, taken, profile=None):
        super().__init__(parent)
        self.setWindowTitle("Oyun profili")
        self.setMinimumWidth(460)
        self.taken = taken
        self.game = Combo([(None, "Steam oyunu seç (isteğe bağlı)")] + games.steam_games())
        self.game.setMaxVisibleItems(20)
        self.name, self.process = QLineEdit(), QLineEdit(placeholderText="ör. oyun.exe")
        self.game.chosen.connect(lambda v: v and self.name.setText(self.game.currentText()))
        box = QVBoxLayout(self)
        box.addLayout(row("Steam oyunu", self.game))
        box.addLayout(row("Profil adı", self.name))
        box.addLayout(row("Program adı", self.process))
        box.addWidget(label("Steam dışı oyunlar için çalışan programın adını yaz. İkisi de boşsa profil yalnızca elle seçilir.", "dim", True))
        self.error = label("", wrap=True)
        box.addWidget(self.error)
        buttons = QDialogButtonBox()
        buttons.addButton("Kaydet", QDialogButtonBox.ButtonRole.AcceptRole).setObjectName("primary")
        buttons.addButton("Vazgeç", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        if profile:
            app_id = profile["app_id"]
            if app_id is not None and self.game.findData(app_id) < 0:
                self.game.addItem(f"Steam {app_id}", app_id)
            self.game.select(app_id)
            self.name.setText(profile["name"])
            self.process.setText(profile["process"])

    def _accept(self):
        name = self.name.text().strip()
        if not name or name in self.taken:
            self.error.setText("Bu adda bir profil zaten var." if name else "Profile bir ad ver.")
            return
        self.accept()

    def values(self):
        return {"name": self.name.text().strip(), "app_id": self.game.currentData(), "process": self.process.text().strip()}


class Profiles(Page):
    title = "Oyun Profilleri"

    def build(self):
        frame, box = card("Profiller", "Oyun açılınca profili kendiliğinden devreye girer. Profilde değiştirmediğin her şey genel ayarlardan gelir.")
        self.list = QListWidget(objectName="list")
        self.list.setMinimumHeight(260)
        self.list.itemDoubleClicked.connect(lambda _i: self._edit())
        box.addWidget(self.list)
        line = QHBoxLayout()
        for text, action in (("Yeni profil", self._add), ("Ayarlarını düzenle", self._edit), ("Oyunu değiştir", self._change), ("Sil", self._delete)):
            button = QPushButton(text)
            button.clicked.connect(action)
            line.addWidget(button)
        line.addStretch(1)
        box.addLayout(line)
        self.box.addWidget(frame)
        self.open_editor = lambda: None  # ana pencere bağlar

    @property
    def profiles(self):
        return self.settings.config["profiles"]

    def _current(self):
        at = self.list.currentRow()
        return self.profiles[at] if 0 <= at < len(self.profiles) else None

    def refresh(self):
        at = self.list.currentRow()
        self.list.clear()
        for p in self.profiles:
            target = f"Steam {p['app_id']}" if p["app_id"] is not None else p["process"] or "elle seçilir"
            self.list.addItem(QListWidgetItem(f"{p['name']}   ·   {target}   ·   {len(p['overrides'])} özel bölüm"))
        self.list.setCurrentRow(min(max(at, 0), len(self.profiles) - 1))

    def _add(self):
        dialog = GameDialog(self, {p["name"] for p in self.profiles})
        if dialog.exec():
            self.profiles.append(dialog.values() | {"overrides": {}})
            self.settings.save()
            self.settings.set_scope(self.profiles[-1]["name"])
            self.open_editor()

    def _edit(self):
        if profile := self._current():
            self.settings.set_scope(profile["name"])
            self.open_editor()

    def _change(self):
        if profile := self._current():
            dialog = GameDialog(self, {p["name"] for p in self.profiles} - {profile["name"]}, copy.deepcopy(profile))
            if dialog.exec():
                old = profile["name"]
                profile.update(dialog.values())
                if self.settings.scope == old:
                    self.settings.scope = profile["name"]
                self.settings.save()
                self.settings.changed.emit()

    def _delete(self):
        profile = self._current()
        if profile and QMessageBox.question(self, "Profili sil", f"“{profile['name']}” profili silinsin mi?") == QMessageBox.StandardButton.Yes:
            self.profiles.remove(profile)
            if self.settings.scope == profile["name"]:
                self.settings.scope = None
            self.settings.save()
            self.settings.changed.emit()


class Device(Page):
    title = "Kumanda ve Sürücü"
    FEATURES = (("fast_swap", "Fn + A/B/X/Y ile kumandadaki profili değiştirme"), ("gyro_debounce", "Gyro titreme filtresi"),
                ("stick_debounce", "Çubuk titreme filtresi"), ("stick_autocal", "Çubukları otomatik ortalama"),
                ("stick_rebound", "Çubuk geri sekme filtresi"))

    def build(self):
        frame, box = card("Kumandada saklanan ayarlar", "Bunlar kumandanın içine yazılır ve başka bilgisayarda da geçerli olur.")
        self.sleep = Combo(((None, "Seç…"), (1, "1 dakika"), (5, "5 dakika"), (15, "15 dakika"), (30, "30 dakika"), (60, "1 saat"), (180, "3 saat")))
        self.sleep.chosen.connect(lambda v: v is not None and self._send("set_sleep", minutes=v))
        box.addLayout(row("Uyku süresi", self.sleep))
        self.features = {}
        for name, text in self.FEATURES:
            check = Check(text, lambda on, n=name: self._send("set_feature", name=n, on=on))
            self.features[name] = check
            box.addWidget(check)
        self.feature_note = label("", "dim", True)
        box.addWidget(self.feature_note)
        self.box.addWidget(frame)
        frame, box = card("Sürücü")
        self.info = label("", "dim", True)
        box.addWidget(self.info)
        self.pad = Combo((("edge", "DualSense Edge (gyro Steam’de çalışır)"), ("xbox", "Xbox Elite 2 (gyro Steam’de görünmez)")))
        self.pad.chosen.connect(self._pad)
        box.addLayout(row("Oyunlar bunu görsün", self.pad))
        self.pad_note = label("", "dim", True)
        box.addWidget(self.pad_note)
        self.transport = Combo((("auto", "Otomatik (önerilen)"), ("usb", "Yalnızca USB"), ("hidraw", "Yalnızca hidraw")))
        self.transport.chosen.connect(self._transport)
        box.addLayout(row("Bağlantı yöntemi", self.transport))
        self.battery = Slider("Pil uyarısı", 0, 50, 10, lambda v: f"%{v:.0f}" if v else "Kapalı", "Uyarı için tepsi simgesi açık olmalı.")
        self.battery.changed.connect(self._battery)
        box.addWidget(self.battery)
        line = QHBoxLayout()
        for text, args in (("Yeniden başlat", ("restart",)), ("Sürücüyü kapat", ("disable", "--now"))):
            button = QPushButton(text)
            button.clicked.connect(lambda _c, a=args: self._service(a))
            line.addWidget(button)
        line.addStretch(1)
        box.addLayout(line)
        box.addWidget(label("Sürücü kapalıyken kumanda sıradan bir Xbox kolu gibi çalışır.", "dim", True))
        self.box.addWidget(frame)

    def _send(self, cmd, **args):
        self.client.call(cmd, lambda error, _r: error and QMessageBox.warning(self, "Kumanda", error), **args)

    def _service(self, args):
        ok, error = service(*args)
        if not ok:
            QMessageBox.warning(self, "Sürücü", error or "İşlem başarısız.")

    def _transport(self, value):
        self.settings.config["general"]["transport"] = value
        self.settings.touch()

    def _pad(self, value):
        self.settings.config["general"]["pad"] = value
        self.settings.touch()

    def _battery(self, value):
        self.settings.config["general"]["low_battery"] = int(value)
        self.settings.touch()

    def refresh(self):
        general = self.settings.config["general"]
        self.transport.select(general["transport"])
        self.pad.select(general["pad"])
        self.battery.set(general["low_battery"])

    def on_status(self, s):
        hw, on = s.get("hw"), bool(s.get("connected"))
        self.sleep.setEnabled(on)
        if hw:
            if self.sleep.findData(hw["sleep"]) < 0:
                self.sleep.addItem(f"{hw['sleep']} dakika" if hw["sleep"] else "Hiç", hw["sleep"])
            self.sleep.select(hw["sleep"])
        for name, check in self.features.items():
            known = hw and name in hw["features"]
            check.setVisible(not s["gpa6"])
            check.setEnabled(bool(on and known))
            check.setChecked(bool(known and hw["features"][name]))
        self.feature_note.setText("Diğer kumanda içi ayarlar 7.2 firmware'inde bu sürücüyle değiştirilemiyor." if s["gpa6"] else "")
        self.feature_note.setVisible(s["gpa6"])
        if self.settings.config["general"]["pad"] == "edge" and s.get("pad") == "xbox":
            self.pad_note.setText("⚠ DualSense Edge oluşturulamadı (/dev/uhid izni yok), şimdilik Xbox kolu kullanılıyor. "
                                  "Oturumu kapatıp aç.")
        else:
            self.pad_note.setText("DualSense Edge’de M1-M4 arka tuş, C ve Z dokunmatik yüzeyin sol ve sağ yarısı, FN mikrofon "
                                  "tuşu olur. LM, RM ve Turbo’nun karşılığı yok; Tuşlar sayfasından atayabilirsin. Oyunda "
                                  "PlayStation simgeleri görünebilir.")
        link = {"usb": "USB (doğrudan)", "hidraw": "hidraw (yedek)"}.get(s.get("transport"), "yok")
        self.info.setText(f"Sürüm {s['version']} · bağlantı: {link} · alıcı firmware: {s.get('receiver_firmware') or '–'}"
                          + ("\n⚠ Kumandanın kendi Xbox kolu gizlenemedi; oyunlarda iki kumanda görünebilir. "
                             "Alıcıyı ya da kabloyu çıkarıp yeniden tak." if s.get("basic_pad_hidden") is False else ""))
