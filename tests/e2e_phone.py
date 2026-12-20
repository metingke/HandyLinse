"""Echtes Programmfenster + Chrome mit simulierter Kamera als "Handy".  Aufruf: e2e_phone.py <Ausgabeordner>"""
import asyncio
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["HANDYLINSE_DATA"] = os.path.join(tmp, "data")
sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
import aiohttp
import cv2
import numpy as np
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import main

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
out = Path(sys.argv[1])
app = QApplication([])
app.setStyleSheet(main.STYLE)
win = main.Window()
win.setAttribute(Qt.WA_DontShowOnScreen)
win.show()
fails = []


def check(name, ok, info=""):
    print("OK  " if ok else "FAIL", name, info, flush=True)
    if not ok:
        fails.append(name)


def pump(sec, until=lambda: False):
    end = time.time() + sec
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(.01)
    return until()


def status(url):
    try:
        return urllib.request.urlopen(url, context=ssl._create_unverified_context()).status
    except urllib.error.HTTPError as e:
        return e.code


url = win.server.url(win.ips.currentText())
check("Seite mit Schlüssel", status(url) == 200)
check("Seite ohne Schlüssel gesperrt", status(url.split("?")[0]) == 403)
pix = win.qr.pixmap().toImage().convertToFormat(QImage.Format_RGB888)
arr = np.frombuffer(pix.constBits(), np.uint8).reshape(pix.height(), pix.bytesPerLine())[:, :pix.width() * 3]
check("QR-Code lesbar", cv2.QRCodeDetector().detectAndDecode(
    arr.reshape(pix.height(), pix.width(), 3).copy())[0] == url)
pump(1)
print("Kamera-Hinweis:", win.cam_label.text().replace("\n", " "))
chrome = subprocess.Popen([CHROME, "--headless=new", "--use-fake-device-for-media-stream=fps=30",
                           "--use-fake-ui-for-media-stream", "--ignore-certificate-errors",
                           "--remote-debugging-port=9333", f"--user-data-dir={tmp}/chrome", url],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def js(code):
    async def run():
        async with aiohttp.ClientSession() as s:
            for _ in range(40):
                try:
                    tabs = await (await s.get("http://127.0.0.1:9333/json")).json()
                    tab = next(t for t in tabs if t["type"] == "page" and "8" in t["url"])
                    break
                except (aiohttp.ClientError, StopIteration):
                    await asyncio.sleep(.25)
            async with s.ws_connect(tab["webSocketDebuggerUrl"]) as ws:
                await ws.send_json({"id": 1, "method": "Runtime.evaluate", "params": {
                    "expression": code, "userGesture": True, "awaitPromise": True}})
                while True:
                    m = await ws.receive_json()
                    if m.get("id") == 1:
                        if "exceptionDetails" in m["result"]:
                            print("JS-Fehler:", m["result"]["exceptionDetails"], flush=True)
                        return m["result"]["result"].get("value")
    box = []
    t = threading.Thread(target=lambda: box.append(asyncio.run(run())))
    t.start()
    pump(20, lambda: not t.is_alive())
    return box[0] if box else None


try:
    ready = "Boolean(document.getElementById('start')?.onclick)"
    for _ in range(40):
        if js(ready):
            break
        pump(.25)
    js("document.getElementById('start').click()")
    check("Video kommt an", pump(15, lambda: win.crop.image is not None))
    pump(6)
    print("Handyseite:", js("document.getElementById('status').textContent"))
    print("Programm:", win.status.text())
    fps = float(win.status.text().split("·")[-1].split()[0]) if "·" in win.status.text() else 0
    check("Bildrate", fps >= 25, fps)

    check("Volle Auflösung 720p", "1280×720" in win.status.text())

    next(b for b in win.aspects.buttons() if b.text() == "1:1").click()
    r = win.crop.rect_n
    check("1:1-Ausschnitt", abs(r[2] * win.crop.image.width() - r[3] * win.crop.image.height()) < 3, r)
    win.crop.zoom(.6)
    before = win.crop.rect_n
    c = win.crop._crop_rect().center().toPoint()
    QTest.mousePress(win.crop, Qt.LeftButton, pos=c)
    QTest.mouseMove(win.crop, c + QPoint(60, 20))
    QTest.mouseRelease(win.crop, Qt.LeftButton, pos=c + QPoint(60, 20))
    check("Rahmen verschieben", win.crop.rect_n[0] > before[0] and win.engine.settings.crop == win.crop.rect_n)
    win.fit.setCurrentIndex(2)
    pump(1)
    win.grab().save(str(out / "fenster.png"))

    js("document.getElementById('flip').click()")
    pump(3)
    check("Kamerawechsel hält Verbindung", win.crop.image is not None)
    js("(document.getElementById('res').value='1080',document.getElementById('res').onchange())")
    pump(8)
    check("Volle Auflösung 1080p", "1920×1080" in win.status.text(), win.status.text())
    js("pc.close(); again()")
    pump(6)
    check("Neuverbindung", win.crop.image is not None, win.status.text())
finally:
    chrome.terminate()
check("Trennung erkannt", pump(12, lambda: win.crop.image is None))
win.close()
check("Einstellungen gespeichert", (Path(os.environ["HANDYLINSE_DATA"]) / "config.json").exists())
print("FEHLER:" if fails else "ALLES OK", fails or "")
os._exit(bool(fails))
