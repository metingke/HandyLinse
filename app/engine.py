"""Bildverarbeitung: neuestes Handybild -> Drehen/Zuschneiden/Farben -> virtuelle Kamera."""
import threading
import time
from dataclasses import dataclass, field, replace

import cv2
import numpy as np

SIZES = {"720p": (1280, 720), "1080p": (1920, 1080), "480p (4:3)": (640, 480)}
FPS = 30
SIGNAL_TIMEOUT = 3.0  # Sekunden ohne neues Bild, bis die Platzhalterkarte kommt


@dataclass(frozen=True)
class Settings:
    crop: tuple = (0.0, 0.0, 1.0, 1.0)  # x, y, Breite, Höhe als Anteil des Bildes
    rotation: int = 0  # 0, 90, 180, 270 im Uhrzeigersinn
    mirror: bool = False
    fit: str = "fill"  # fill = füllen, bars = schwarze Ränder, blur = unscharfe Ränder
    look: str = "normal"  # normal, bw, warm, cool, vivid
    brightness: int = 0  # -100..100
    contrast: int = 0
    saturation: int = 0
    paused: bool = False  # Schwarzbild
    frozen: bool = False  # Standbild
    size: str = "720p"


def orient(img, s):
    codes = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
    if s.rotation in codes:
        img = cv2.rotate(img, codes[s.rotation])
    return cv2.flip(img, 1) if s.mirror else img


def crop(img, rect):
    h, w = img.shape[:2]
    x, y, cw, ch = rect
    x0 = min(max(int(round(x * w)), 0), w - 2)
    y0 = min(max(int(round(y * h)), 0), h - 2)
    x1 = min(max(int(round((x + cw) * w)), x0 + 2), w)
    y1 = min(max(int(round((y + ch) * h)), y0 + 2), h)
    return img[y0:y1, x0:x1]


def _scaled(img, scale, tw, th, cover):
    h, w = img.shape[:2]
    if cover:
        # Erst auf das Zielformat beschneiden, dann skalieren: spart Rechenzeit.
        cw, ch = min(w, max(1, round(tw / scale))), min(h, max(1, round(th / scale)))
        x, y = (w - cw) // 2, (h - ch) // 2
        img, size = img[y:y + ch, x:x + cw], (tw, th)
    else:
        size = (min(tw, max(1, round(w * scale))), min(th, max(1, round(h * scale))))
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)


def fit(img, tw, th, mode):
    h, w = img.shape[:2]
    if mode == "fill":
        return _scaled(img, max(tw / w, th / h), tw, th, True)
    front = _scaled(img, min(tw / w, th / h), tw, th, False)
    if mode == "blur":
        sw, sh = tw // 8, th // 8
        back = _scaled(img, max(sw / w, sh / h), sw, sh, True)
        back = cv2.resize(cv2.GaussianBlur(back, (0, 0), 5), (tw, th)) // 2
    else:
        back = np.zeros((th, tw, 3), np.uint8)
    fh, fw = front.shape[:2]
    y, x = (th - fh) // 2, (tw - fw) // 2
    back[y:y + fh, x:x + fw] = front
    return back


def grade(img, s):
    sat = 1 + s.saturation / 100
    if s.look == "bw":
        sat = 0
    elif s.look == "vivid":
        sat *= 1.35
    if abs(sat - 1) > 0.01:
        gray = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        img = cv2.addWeighted(img, sat, gray, 1 - sat, 0)
    contrast = (1 + s.contrast / 100) * (1.08 if s.look == "vivid" else 1)
    gain = {"warm": (1.10, 1.0, 0.86), "cool": (0.90, 1.0, 1.10)}.get(s.look, (1, 1, 1))
    if contrast != 1 or s.brightness or gain != (1, 1, 1):
        ramp = (np.arange(256, dtype=np.float32) - 128) * contrast + 128 + s.brightness
        lut = np.stack([np.clip(ramp * g, 0, 255) for g in gain], axis=1).astype(np.uint8)
        img = cv2.LUT(img, lut.reshape(1, 256, 3))
    return img


def render(source, s):
    tw, th = SIZES[s.size]
    return grade(fit(crop(source, s.crop), tw, th, s.fit), s)


def card(size, text):
    tw, th = SIZES[size]
    img = np.full((th, tw, 3), (22, 25, 31), np.uint8)
    scale = th / 720
    (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
    cv2.putText(img, text, ((tw - w) // 2, (th + h) // 2), cv2.FONT_HERSHEY_SIMPLEX, scale,
                (150, 160, 175), 2, cv2.LINE_AA)
    return img


class Engine(threading.Thread):
    def __init__(self, on_frame, on_camera):
        """on_frame(quelle|None, ausgabe, fps) und on_camera(name|None, fehler|None)."""
        super().__init__(daemon=True)
        self.on_frame, self.on_camera = on_frame, on_camera
        self.settings = Settings()
        self.camera_wanted = False
        self._latest = None
        self._latest_at = 0.0
        self._count = 0
        self._stop_event = threading.Event()

    def push(self, rgb):
        self._latest_at = time.monotonic()
        self._latest = rgb
        self._count += 1

    def clear(self):
        self._latest = None

    def update(self, **changes):
        self.settings = replace(self.settings, **changes)

    def stop(self):
        self._stop_event.set()
        self.join(3)

    def run(self):
        cam = cam_size = held = None
        fps, seen, fps_at = 0.0, 0, time.monotonic()
        due = time.monotonic()
        while not self._stop_event.is_set():
            s = self.settings
            if cam and (not self.camera_wanted or cam_size != s.size):
                cam.close()
                cam = None
                self.on_camera(None, None)
            if self.camera_wanted and cam is None:
                try:
                    import pyvirtualcam
                    w, h = SIZES[s.size]
                    cam, cam_size = pyvirtualcam.Camera(w, h, FPS, print_fps=False), s.size
                    self.on_camera(cam.device, None)
                except Exception as e:
                    self.camera_wanted = False
                    self.on_camera(None, str(e))

            now = time.monotonic()
            raw = self._latest
            live = raw is not None and now - self._latest_at < SIGNAL_TIMEOUT
            source = orient(raw, s) if live else None
            if not s.frozen:
                held = None
            if s.paused:
                out = card(s.size, "Pause")
            elif held is not None:
                out = held
            elif source is not None:
                out = render(source, s)
                if s.frozen:
                    held = out
            else:
                out = card(s.size, "Kein Handy verbunden")
            if cam:
                try:
                    cam.send(np.ascontiguousarray(out))
                except Exception as e:
                    cam.close()
                    cam, self.camera_wanted = None, False
                    self.on_camera(None, str(e))

            if now - fps_at >= 1:
                fps, seen, fps_at = (self._count - seen) / (now - fps_at), self._count, now
            self.on_frame(source, out, fps)

            due += 1 / FPS
            wait = due - time.monotonic()
            if wait > 0:
                self._stop_event.wait(wait)
            else:
                due = time.monotonic()
        if cam:
            cam.close()
