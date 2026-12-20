"""HandyLinse: iPhone als zuschneidbare Webcam für Chrome, Discord und andere."""
import json
import os
import secrets
import sys
import threading
from pathlib import Path

import cv2
import numpy as np
import qrcode
from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from crop_view import CropView
from engine import SIZES, Engine
from server import PhoneServer, local_ips

DATA = Path(os.environ.get("HANDYLINSE_DATA") or Path(os.environ["APPDATA"]) / "HandyLinse")
ASPECTS = {"Frei": None, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1.0, "9:16": 9 / 16}
FITS = {"Bild füllen": "fill", "Schwarze Ränder": "bars", "Unscharfe Ränder": "blur"}
LOOKS = {"Normal": "normal", "Schwarz-Weiß": "bw", "Warm": "warm", "Kühl": "cool", "Kräftig": "vivid"}
SAVED = ("rotation", "mirror", "fit", "look", "brightness", "contrast", "saturation", "size", "crop")

STYLE = """
QWidget{background:#16191f;color:#e8ecf2;font-family:'Segoe UI';font-size:10pt}
QGroupBox{border:1px solid #2b313c;border-radius:8px;margin-top:10px;padding:10px 8px 8px}
QGroupBox::title{subcontrol-origin:margin;left:10px;padding:0 4px;color:#9aa5b5}
QPushButton,QComboBox{background:#262c37;border:1px solid #353d4b;border-radius:6px;padding:6px 10px}
QPushButton:hover{background:#303846} QPushButton:focus,QComboBox:focus{border-color:#5b9bff}
QPushButton:checked{background:#2f6fe0;border-color:#5b9bff}
QPushButton#cam{font-weight:600;padding:10px}
QScrollArea{border:0} QLabel#muted{color:#9aa5b5}
"""


class Bridge(QObject):
    state = Signal(str)
    camera = Signal(object, object)


def to_qimage(rgb, max_w=960):
    h, w = rgb.shape[:2]
    if w > max_w:
        rgb = cv2.resize(rgb, (max_w, max(1, h * max_w // w)), interpolation=cv2.INTER_AREA)
        h, w = rgb.shape[:2]
    return QImage(rgb.tobytes(), w, h, 3 * w, QImage.Format_RGB888).copy()


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("HandyLinse")
        self.resize(1180, 760)
        DATA.mkdir(parents=True, exist_ok=True)
        self.config = self._load()
        self.bridge = Bridge()
        self.bridge.state.connect(self._phone_state)
        self.bridge.camera.connect(self._camera_state)
        self._lock, self._frame = threading.Lock(), None

        self.engine = Engine(self._store_frame, self.bridge.camera.emit)
        self.server = PhoneServer(DATA, self.config["token"], self.engine.push, self.bridge.state.emit)
        self._build()
        self._restore()

        self.server.start()
        self.server.ready.wait(10)
        if self.server.error or not self.server.port:
            QMessageBox.critical(self, "HandyLinse", f"Server startet nicht: {self.server.error}")
        self._refresh_ips()
        self.engine.camera_wanted = True
        self.engine.start()
        self.timer = QTimer(self, interval=40, timeout=self._paint)
        self.timer.start()

    # --- Aufbau ------------------------------------------------------------
    def _build(self):
        self.crop = CropView()
        self.crop.changed.connect(lambda r: self.engine.update(crop=r))
        self.preview = QLabel(alignment=Qt.AlignCenter)
        self.preview.setFixedSize(320, 180)
        self.preview.setAccessibleName("Vorschau der Webcam")
        self.status = QLabel("Warte auf das iPhone …")

        side = QVBoxLayout()
        side.addWidget(self._box("Das sieht Chrome", self._camera_box()))
        side.addWidget(self._box("iPhone verbinden", self._connect_box()))
        side.addWidget(self._box("Zuschnitt", self._crop_box()))
        side.addWidget(self._box("Bild", self._look_box()))
        side.addStretch()
        panel = QWidget()
        panel.setLayout(side)
        scroll = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        scroll.setWidget(panel)
        scroll.setFixedWidth(390)

        left = QVBoxLayout()
        left.addWidget(self.crop, 1)
        left.addWidget(self.status)
        hint = QLabel("Rahmen ziehen: verschieben · Ecken: Größe · Mausrad: Zoom · Doppelklick: zurücksetzen")
        hint.setObjectName("muted")
        left.addWidget(hint)
        root = QWidget()
        row = QHBoxLayout(root)
        row.addLayout(left, 1)
        row.addWidget(scroll)
        self.setCentralWidget(root)

    @staticmethod
    def _box(title, layout):
        box = QGroupBox(title)
        box.setLayout(layout)
        return box

    def _camera_box(self):
        self.cam_button = QPushButton("Webcam einschalten", clicked=self._toggle_camera)
        self.cam_button.setObjectName("cam")
        self.cam_label = QLabel("", wordWrap=True)
        self.obs_button = QPushButton("OBS Studio herunterladen", clicked=lambda:
                                      QDesktopServices.openUrl(QUrl("https://obsproject.com/download")))
        self.obs_button.hide()
        self.pause = QPushButton("Pause (Bild aus)", checkable=True)
        self.pause.toggled.connect(lambda on: self.engine.update(paused=on))
        self.freeze = QPushButton("Standbild", checkable=True)
        self.freeze.toggled.connect(lambda on: self.engine.update(frozen=on))
        box = QVBoxLayout()
        box.addWidget(self.preview, alignment=Qt.AlignCenter)
        for w in (self.cam_button, self.cam_label, self.obs_button):
            box.addWidget(w)
        row = QHBoxLayout()
        row.addWidget(self.pause)
        row.addWidget(self.freeze)
        box.addLayout(row)
        return box

    def _connect_box(self):
        self.qr = QLabel(alignment=Qt.AlignCenter)
        self.ips = QComboBox()
        self.ips.setAccessibleName("Netzwerkadresse des PCs")
        self.ips.currentTextChanged.connect(self._show_qr)
        text = QLabel("iPhone und PC ins selbe WLAN. QR-Code mit der Kamera-App scannen. "
                      "Safari warnt einmal: „Details einblenden“, dann „diese Website besuchen“. "
                      "Klappt es nicht, unten eine andere Adresse wählen.", wordWrap=True)
        text.setObjectName("muted")
        row = QHBoxLayout()
        row.addWidget(self.ips, 1)
        row.addWidget(QPushButton("Neu suchen", clicked=self._refresh_ips))
        copy = QPushButton("Link kopieren", clicked=lambda:
                           QApplication.clipboard().setText(self.server.url(self.ips.currentText())))
        box = QVBoxLayout()
        box.addWidget(self.qr)
        box.addWidget(text)
        box.addLayout(row)
        box.addWidget(copy)
        return box

    def _crop_box(self):
        self.aspects = QButtonGroup(self)
        grid = QGridLayout()
        for i, name in enumerate(ASPECTS):
            b = QPushButton(name, checkable=True, checked=i == 0)
            self.aspects.addButton(b)
            b.clicked.connect(lambda _, n=name: self.crop.set_aspect(ASPECTS[n]))
            grid.addWidget(b, i // 3, i % 3)
        grid.addWidget(QPushButton("Zurücksetzen", clicked=self.crop.reset), 1, 2)
        grid.addWidget(QPushButton("Drehen", clicked=self._rotate), 2, 0)
        self.mirror = QCheckBox("Spiegeln")
        self.mirror.toggled.connect(lambda on: self.engine.update(mirror=on))
        grid.addWidget(self.mirror, 2, 1)
        self.fit = self._combo(FITS, "fit")
        grid.addWidget(self.fit, 3, 0, 1, 3)
        return grid

    def _look_box(self):
        form = QFormLayout()
        self.look = self._combo(LOOKS, "look")
        form.addRow("Modus", self.look)
        self.sliders = {}
        for label, key in (("Helligkeit", "brightness"), ("Kontrast", "contrast"), ("Farbe", "saturation")):
            s = QSlider(Qt.Horizontal, minimum=-100, maximum=100)
            s.setAccessibleName(label)
            s.valueChanged.connect(lambda v, k=key: self.engine.update(**{k: v}))
            self.sliders[key] = s
            form.addRow(label, s)
        form.addRow("", QPushButton("Bild zurücksetzen", clicked=self._reset_look))
        self.size_box = self._combo({k: k for k in SIZES}, "size")
        form.addRow("Ausgabe", self.size_box)
        return form

    def _combo(self, options, key):
        c = QComboBox()
        for label, value in options.items():
            c.addItem(label, value)
        c.currentIndexChanged.connect(lambda _: self.engine.update(**{key: c.currentData()}))
        return c

    # --- Einstellungen -----------------------------------------------------
    def _load(self):
        config = {}
        try:
            config = json.loads((DATA / "config.json").read_text("utf-8"))
        except (OSError, ValueError):
            pass
        if not isinstance(config, dict):
            config = {}
        config.setdefault("token", secrets.token_urlsafe(12))
        config.setdefault("settings", {})
        return config

    def _restore(self):
        saved = self.config["settings"]
        for combo, key in ((self.fit, "fit"), (self.look, "look"), (self.size_box, "size")):
            i = combo.findData(saved.get(key))
            if i >= 0:
                combo.setCurrentIndex(i)
        for key, slider in self.sliders.items():
            slider.setValue(int(saved.get(key, 0)))
        self.mirror.setChecked(bool(saved.get("mirror")))
        rotation = saved.get("rotation", 0)
        self.engine.update(rotation=rotation if rotation in (0, 90, 180, 270) else 0)
        rect = saved.get("crop")
        if isinstance(rect, list) and len(rect) == 4 and min(rect[2:]) > 0:
            self.crop.set_rect(tuple(rect))
            self.engine.update(crop=self.crop.rect_n)

    def _save(self):
        self.config["settings"] = {k: getattr(self.engine.settings, k) for k in SAVED}
        try:
            (DATA / "config.json").write_text(json.dumps(self.config, indent=2), "utf-8")
        except OSError:
            pass

    # --- Aktionen ----------------------------------------------------------
    def _rotate(self):
        self.engine.update(rotation=(self.engine.settings.rotation + 90) % 360)

    def _reset_look(self):
        self.look.setCurrentIndex(0)
        for s in self.sliders.values():
            s.setValue(0)

    def _toggle_camera(self):
        self.engine.camera_wanted = not self.engine.camera_wanted

    def _refresh_ips(self):
        if not self.server.port:
            return
        self.server.refresh_cert()
        current, ips = self.ips.currentText(), local_ips()
        self.ips.clear()
        self.ips.addItems(ips)
        if current in ips:
            self.ips.setCurrentText(current)

    def _show_qr(self, ip):
        if not ip or not self.server.port:
            return
        code = qrcode.QRCode(border=3)
        code.add_data(self.server.url(ip))
        dark = np.array(code.get_matrix(), bool).repeat(5, 0).repeat(5, 1)
        self.qr.setPixmap(QPixmap.fromImage(to_qimage(np.where(dark[..., None], 0, 255)
                                                      .astype(np.uint8).repeat(3, 2))))

    # --- Rückmeldungen -----------------------------------------------------
    def _phone_state(self, state):
        if state == "disconnected":
            self.engine.clear()

    def _camera_state(self, name, error):
        self.cam_button.setText("Webcam ausschalten" if name else "Webcam einschalten")
        self.obs_button.setVisible(bool(error))
        if name:
            self.cam_label.setText(f"Läuft. In Chrome als Kamera „{name}“ wählen.")
        elif error:
            self.cam_label.setText("Keine virtuelle Kamera verfügbar. Einmalig OBS Studio installieren, "
                                   "dann hier einschalten. Falls OBS offen ist, dort die virtuelle Kamera "
                                   f"beenden.\n({error.strip()[:200]})")
        else:
            self.cam_label.setText("Webcam ist aus.")

    def _store_frame(self, source, out, fps):
        with self._lock:
            self._frame = (source, out, fps)

    def _paint(self):
        with self._lock:
            frame, self._frame = self._frame, None
        if not frame or self.isMinimized():
            return
        source, out, fps = frame
        self.crop.set_image(to_qimage(source) if source is not None else None)
        small = QPixmap.fromImage(to_qimage(out, 320))
        self.preview.setPixmap(small.scaled(320, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if source is None:
            self.status.setText("Warte auf das iPhone …")
        else:
            h, w = source.shape[:2]
            self.status.setText(f"iPhone verbunden · {w}×{h} · {fps:.0f} Bilder/s")

    def closeEvent(self, e):
        self.timer.stop()
        self._save()
        self.engine.stop()
        self.server.stop()
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
