"""Vorschau des Handybildes mit verschiebbarem Zuschnittrahmen."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

MIN = 0.08  # kleinster Ausschnitt als Anteil des Bildes
GRIP = 14


def fit_aspect(rect, ratio):
    """Größtes Rechteck mit Seitenverhältnis `ratio` (in Bildanteilen) um dieselbe Mitte."""
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    if w / h > ratio:
        w = h * ratio
    else:
        h = w / ratio
    return clamp((cx - w / 2, cy - h / 2, w, h))


def clamp(rect):
    x, y, w, h = rect
    w, h = min(w, 1.0), min(h, 1.0)
    return (min(max(x, 0.0), 1 - w), min(max(y, 0.0), 1 - h), w, h)


class CropView(QWidget):
    changed = Signal(tuple)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 320)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setAccessibleName("Zuschnitt")
        self.image = None
        self.rect_n = (0.0, 0.0, 1.0, 1.0)
        self.aspect = None  # Breite/Höhe in Pixeln, None = frei
        self._drag = None

    # --- Zustand -----------------------------------------------------------
    def set_image(self, image):
        old = self.image.size() if self.image else None
        self.image = image
        if image and old != image.size() and self.aspect:
            self._apply(fit_aspect(self.rect_n, self._ratio()))
        self.update()

    def set_aspect(self, aspect):
        self.aspect = aspect
        if aspect and self.image:
            self._apply(fit_aspect((0, 0, 1, 1), self._ratio()))

    def set_rect(self, rect):
        self.rect_n = clamp(rect)
        self.update()

    def reset(self):
        full = (0.0, 0.0, 1.0, 1.0)
        self._apply(fit_aspect(full, self._ratio()) if self.aspect and self.image else full)

    def zoom(self, factor):
        x, y, w, h = self.rect_n
        factor = max(factor, MIN / min(w, h))
        factor = min(factor, 1 / max(w, h))
        nw, nh = w * factor, h * factor
        self._apply(clamp((x + (w - nw) / 2, y + (h - nh) / 2, nw, nh)))

    def _ratio(self):
        return self.aspect * self.image.height() / self.image.width()

    def _apply(self, rect):
        self.rect_n = rect
        self.changed.emit(rect)
        self.update()

    # --- Geometrie ---------------------------------------------------------
    def _image_rect(self):
        size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def _crop_rect(self):
        r, (x, y, w, h) = self._image_rect(), self.rect_n
        return QRectF(r.x() + x * r.width(), r.y() + y * r.height(), w * r.width(), h * r.height())

    def _hit(self, pos):
        c = self._crop_rect()
        for name, p in (("tl", c.topLeft()), ("tr", c.topRight()),
                        ("bl", c.bottomLeft()), ("br", c.bottomRight())):
            if (QPointF(pos) - p).manhattanLength() < GRIP * 1.6:
                return name
        return "move" if c.contains(pos) else None

    # --- Maus --------------------------------------------------------------
    def mousePressEvent(self, e):
        if self.image and e.button() == Qt.LeftButton:
            hit = self._hit(e.position())
            if hit:
                self._drag = (hit, e.position(), self.rect_n)

    def mouseMoveEvent(self, e):
        if not self.image:
            return
        if not self._drag:
            hit = self._hit(e.position())
            self.setCursor({"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,
                            "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,
                            "move": Qt.SizeAllCursor}.get(hit, Qt.ArrowCursor))
            return
        hit, start, (x, y, w, h) = self._drag
        area = self._image_rect()
        dx = (e.position().x() - start.x()) / area.width()
        dy = (e.position().y() - start.y()) / area.height()
        if hit == "move":
            self._apply(clamp((x + dx, y + dy, w, h)))
            return
        left, top = "l" in hit, "t" in hit
        ax, ay = (x + w if left else x), (y + h if top else y)  # feste Gegenecke
        max_w, max_h = (ax if left else 1 - ax), (ay if top else 1 - ay)
        nw = min(max(w + (-dx if left else dx), MIN), max_w)
        nh = min(max(h + (-dy if top else dy), MIN), max_h)
        if self.aspect:
            ratio = self._ratio()
            nw = min(max(nw, nh * ratio), max_w, max_h * ratio)
            nh = nw / ratio
        self._apply((ax - nw if left else ax, ay - nh if top else ay, nw, nh))

    def mouseReleaseEvent(self, e):
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        self._drag = None
        self.reset()

    def wheelEvent(self, e):
        if self.image and e.angleDelta().y():
            self.zoom(0.94 if e.angleDelta().y() > 0 else 1 / 0.94)

    # --- Zeichnen ----------------------------------------------------------
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0d0f13"))
        if not self.image:
            p.setPen(QColor("#8b95a5"))
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap,
                       "Noch kein Bild.\nQR-Code rechts mit dem iPhone scannen.")
            return
        area, c = self._image_rect(), self._crop_rect()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(area, self.image)
        shade = QColor(0, 0, 0, 150)
        p.fillRect(QRectF(area.left(), area.top(), area.width(), c.top() - area.top()), shade)
        p.fillRect(QRectF(area.left(), c.bottom(), area.width(), area.bottom() - c.bottom()), shade)
        p.fillRect(QRectF(area.left(), c.top(), c.left() - area.left(), c.height()), shade)
        p.fillRect(QRectF(c.right(), c.top(), area.right() - c.right(), c.height()), shade)
        p.setPen(QPen(QColor(255, 255, 255, 70), 1))
        for i in (1, 2):
            gx, gy = c.left() + c.width() * i / 3, c.top() + c.height() * i / 3
            p.drawLine(QPointF(gx, c.top()), QPointF(gx, c.bottom()))
            p.drawLine(QPointF(c.left(), gy), QPointF(c.right(), gy))
        p.setPen(QPen(QColor("#5b9bff"), 2))
        p.drawRect(c)
        for pt in (c.topLeft(), c.topRight(), c.bottomLeft(), c.bottomRight()):
            p.fillRect(QRectF(pt.x() - GRIP / 2, pt.y() - GRIP / 2, GRIP, GRIP), QColor("#5b9bff"))
