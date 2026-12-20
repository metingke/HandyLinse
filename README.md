# HandyLinse

Macht das iPhone zur Webcam am Windows-PC. Bild zuschneiden, zoomen, drehen und Farben ändern;
Chrome, Discord und andere Programme sehen das Ergebnis als normale Kamera.
Auf dem iPhone ist keine App nötig. Das Video bleibt im eigenen Netzwerk.

**[HandyLinse.zip herunterladen](https://github.com/metingke/HandyLinse/releases/latest/download/HandyLinse.zip)**

Bisher nur mit einer simulierten Handykamera getestet, noch nicht mit einem echten iPhone.

## Einmalig einrichten

1. [OBS Studio](https://obsproject.com/download) installieren und PC neu starten.
   HandyLinse nutzt nur dessen virtuelle Kamera, OBS muss nicht laufen.
2. `HandyLinse.zip` entpacken und `HandyLinse.exe` starten.
   Windows warnt eventuell vor einem unbekannten Herausgeber, weil das Programm nicht signiert ist.
3. Fragt die Windows-Firewall nach, den Zugriff für private Netzwerke erlauben.

## Benutzen

1. iPhone und PC ins selbe WLAN.
2. QR-Code im Programm mit der iPhone-Kamera scannen und in Safari öffnen.
3. Safari warnt beim ersten Mal vor dem Zertifikat, weil es vom eigenen PC stammt:
   „Details einblenden“, dann „diese Website besuchen“.
4. „Kamera starten“ tippen und den Zugriff erlauben.
5. In Chrome auf der gewünschten Seite als Kamera „OBS Virtual Camera“ wählen.
   War Chrome schon offen, einmal komplett neu starten.

Safari muss auf dem iPhone im Vordergrund bleiben. Am PC darf man Tabs beliebig wechseln.

## Wenn etwas nicht klappt

- **Seite lädt nicht:** andere Adresse im Programm wählen; Firewall-Freigabe prüfen; kein Gäste-WLAN;
  das WLAN muss in Windows als „Privates Netzwerk“ eingestellt sein.
- **WLAN ruckelt:** iPhone per USB-Kabel anschließen, „Persönlicher Hotspot“ einschalten,
  im Programm „Neu suchen“ und die Adresse `172.20.10.x` wählen (braucht den Apple-Treiber).
  Achtung: Der PC kann dann über die mobilen Daten ins Internet gehen.
- **Kamera lässt sich nicht einschalten:** in OBS die virtuelle Kamera beenden.
- Manche Webseiten lehnen virtuelle Kameras ab. Das kann HandyLinse nicht ändern.

## Selbst bauen

Python 3.13: `pip install -r requirements.txt pyinstaller`, dann `.\build.ps1`.
Tests: `python tests\test_units.py` und `python tests\e2e_phone.py <Ausgabeordner>`.

## Lizenz

GPL-2.0, siehe [LICENSE](LICENSE). Die virtuelle Kamera wird über pyvirtualcam (GPL-2.0) angesprochen.
Lizenzen weiterer Bibliotheken liegen in der ZIP unter `_internal`.
