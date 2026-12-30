"""How the desktop app looks: colours, icons and small widgets, after the macOS conventions."""
import sys

from PySide6.QtCore import QByteArray, QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Property
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QListView, QPushButton, QVBoxLayout, QWidget

LIGHT = {"page": "#F5F5F7", "side": "#E8E8EC", "side_on": "#D3D3D9", "group": "#FFFFFF", "line": "#E1E1E5",
         "text": "#1D1D1F", "soft": "#65656B", "accent": "#0066D6", "accent_down": "#0055B3", "on_accent": "#FFFFFF",
         "button": "#FFFFFF", "button_line": "#CFCFD5", "hover": "#F0F0F3", "stripe": "#FAFAFB", "pick": "#DCEBFD",
         "track": "#C9C9CF", "good": "#1C7C3C", "warn": "#955400", "bad": "#C4281C"}
DARK = {"page": "#1E1E20", "side": "#29292C", "side_on": "#434348", "group": "#2A2A2D", "line": "#3A3A3F",
        "text": "#F2F2F4", "soft": "#A6A6AD", "accent": "#3C94FF", "accent_down": "#6AAEFF", "on_accent": "#06182B",
        "button": "#3A3A3E", "button_line": "#4C4C52", "hover": "#47474C", "stripe": "#2F2F32", "pick": "#1F3B5C",
        "track": "#5A5A60", "good": "#5FD07F", "warn": "#F2B04C", "bad": "#FF8A80"}
colours = dict(LIGHT)

FONT = '".AppleSystemUIFont"' if sys.platform == "darwin" else '"Segoe UI Variable Text", "Segoe UI"'
SERVICE_COLOURS = {"spotify": "#178A43", "tidal": "#4A4A54", "youtube": "#D1261B"}


def set_dark(dark):
    colours.update(DARK if dark else LIGHT)


def style():
    c = colours
    return f"""
    QWidget {{ color: {c['text']}; font-family: {FONT}; font-size: 13px; }}
    QMainWindow, #page, #scroll, QScrollArea {{ background: {c['page']}; border: none; }}
    #side {{ background: {c['side']}; border-right: 1px solid {c['line']}; }}
    #caption {{ color: {c['soft']}; font-size: 11px; font-weight: 600; }}
    #brand {{ font-size: 14px; font-weight: 600; }}
    #nav {{ background: transparent; border: none; border-radius: 6px; text-align: left; padding: 6px 9px; }}
    #nav:hover {{ background: {c['hover']}; }}
    #nav:checked {{ background: {c['side_on']}; font-weight: 600; }}
    #nav:focus {{ border: 2px solid {c['accent']}; padding: 4px 7px; }}
    #badge {{ background: {c['accent']}; color: {c['on_accent']}; border-radius: 9px; padding: 1px 6px;
        font-size: 11px; font-weight: 600; min-width: 8px; }}
    #toolbar {{ background: {c['page']}; border-bottom: 1px solid {c['line']}; }}
    #title {{ font-size: 17px; font-weight: 600; }}
    #big {{ font-size: 22px; font-weight: 600; }}
    #heading {{ font-size: 13px; font-weight: 600; }}
    #strong {{ font-weight: 600; }}
    #soft {{ color: {c['soft']}; }}
    #small {{ color: {c['soft']}; font-size: 12px; }}
    #good {{ color: {c['good']}; }} #warn {{ color: {c['warn']}; }} #bad {{ color: {c['bad']}; }}
    #group {{ background: {c['group']}; border: 1px solid {c['line']}; border-radius: 10px; }}
    #hairline {{ background: {c['line']}; border: none; }}
    #player {{ background: {c['group']}; border-top: 1px solid {c['line']}; }}
    QPushButton {{ background: {c['button']}; border: 1px solid {c['button_line']}; border-radius: 6px;
        padding: 4px 12px; min-height: 18px; }}
    QPushButton:hover {{ background: {c['hover']}; }}
    QPushButton:focus {{ border: 2px solid {c['accent']}; padding: 3px 11px; }}
    QPushButton:disabled {{ color: {c['soft']}; background: {c['page']}; border-color: {c['line']}; }}
    QPushButton#main {{ background: {c['accent']}; color: {c['on_accent']}; border-color: {c['accent']}; font-weight: 600; }}
    QPushButton#main:hover {{ background: {c['accent_down']}; border-color: {c['accent_down']}; }}
    QPushButton#main:disabled {{ background: {c['line']}; color: {c['soft']}; border-color: {c['line']}; }}
    QPushButton#danger {{ color: {c['bad']}; }}
    QPushButton#link, QPushButton#round {{ background: transparent; border: none; color: {c['accent']}; padding: 4px 6px; }}
    QPushButton#link:hover {{ text-decoration: underline; }}
    QPushButton#round {{ border-radius: 14px; padding: 0; }}
    QPushButton#round:hover {{ background: {c['hover']}; }}
    QPushButton#link:focus, QPushButton#round:focus {{ border: 2px solid {c['accent']}; padding: 2px 4px; border-radius: 6px; }}
    QLineEdit, QComboBox, QTimeEdit {{ background: {c['button']}; border: 1px solid {c['button_line']};
        border-radius: 6px; padding: 4px 8px; min-height: 18px; selection-background-color: {c['accent']};
        selection-color: {c['on_accent']}; }}
    QLineEdit:focus, QComboBox:focus, QTimeEdit:focus {{ border: 2px solid {c['accent']}; padding: 3px 7px; }}
    QComboBox {{ padding-right: 24px; }} QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox QAbstractItemView {{ background: {c['group']}; border: 1px solid {c['line']};
        selection-background-color: {c['pick']}; selection-color: {c['text']}; padding: 4px; outline: none; }}
    QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 0 8px; border-radius: 4px; }}
    QTableWidget {{ background: {c['group']}; alternate-background-color: {c['stripe']}; border: 1px solid {c['line']};
        border-radius: 10px; selection-background-color: {c['pick']}; selection-color: {c['text']}; outline: none; }}
    QTableWidget::item {{ padding: 4px 8px; border: none; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{ background: {c['group']}; color: {c['soft']}; border: none; font-size: 12px;
        border-bottom: 1px solid {c['line']}; padding: 7px 8px; text-align: left; }}
    QHeaderView::section:first {{ border-top-left-radius: 10px; }} QHeaderView::section:last {{ border-top-right-radius: 10px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {c['track']}; border-radius: 3px; min-height: 36px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QProgressBar {{ background: {c['line']}; border: none; border-radius: 2px; max-height: 4px; }}
    QProgressBar::chunk {{ background: {c['accent']}; border-radius: 2px; }}
    QMenu {{ background: {c['group']}; border: 1px solid {c['line']}; padding: 4px; }}
    QMenu::item {{ padding: 5px 20px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {c['accent']}; color: {c['on_accent']}; }}
    QMenu::item:disabled {{ color: {c['soft']}; }}
    QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 8px; }}
    QToolTip {{ background: {c['group']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 4px; }}
    """


# ---------------------------------------------------------------- icons

ICONS = {
    "Home": '<path d="M3 11.5 12 4l9 7.5M5.5 9.5V20h13V9.5M10 20v-5.5h4V20"/>',
    "Playlists": '<path d="M4 6h11M4 11h11M4 16h6"/><circle cx="16.5" cy="17.5" r="2.5"/><path d="M19 17.5V9l2 1"/>',
    "To review": '<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.6a2.5 2.5 0 1 1 3.4 2.3c-.7.3-1 .8-1 1.6"/><path d="M12 16.6v.1"/>',
    "Activity": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5.2l3.4 2"/>',
    "Accounts": '<circle cx="12" cy="8.5" r="3.7"/><path d="M4.5 20c.6-4 3.6-6 7.5-6s6.9 2 7.5 6"/>',
    "Settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
    "Local music": '<path d="M3.5 18.5v-12h6l2 2.5h9v9.5z"/><circle cx="10.7" cy="15.2" r="1.3"/><path d="M12 15.2v-4l2.5.7"/>',
    "sync": '<path d="M19.5 11a7.6 7.6 0 0 0-13.6-3.7L4 9.5M4 5v4.5h4.5M4.5 13a7.6 7.6 0 0 0 13.6 3.7l1.9-2.2M20 19v-4.5h-4.5"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/>',
    "back": '<path d="m14.5 5-7 7 7 7"/>',
    "plus": '<path d="M12 5.5v13M5.5 12h13"/>', "minus": '<path d="M5.5 12h13"/>',
    "check": '<path d="m5 12.5 4.8 4.7L19 7.5"/>', "alert": '<path d="M12 6v7.5M12 17.7v.1"/>',
    "play": '<path fill="COLOUR" d="M8 5.5v13l10.5-6.5z"/>', "stop": '<rect fill="COLOUR" x="7" y="7" width="10" height="10" rx="1.5"/>',
}
_cache = {}


def pixmap(name, colour, size=18, ratio=2.0):
    key = name, colour, size, ratio
    if key not in _cache:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
               f'stroke-width="1.700" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
        image = QPixmap(round(size * ratio), round(size * ratio))
        image.fill(Qt.transparent)
        painter = QPainter(image)
        QSvgRenderer(QByteArray(svg.replace("COLOUR", colour).encode())).render(painter)
        painter.end()
        image.setDevicePixelRatio(ratio)
        _cache[key] = image
    return _cache[key]


def icon(name, colour="text", size=18):
    return QIcon(pixmap(name, colours.get(colour, colour), size))


def app_icon(status=None):
    """Two arrows going round; a coloured corner dot shows the status."""
    result = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        image = QPixmap(size, size)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 64, size / 64)
        shade = QLinearGradient(0, 2, 0, 62)
        shade.setColorAt(0, QColor("#3E9BFF"))
        shade.setColorAt(1, QColor("#0059C7"))
        p.setPen(Qt.NoPen)
        p.setBrush(shade)
        p.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("white"), 6, Qt.SolidLine, Qt.RoundCap))
        for start in (30, 210):
            p.drawArc(QRectF(16, 16, 32, 32), start * 16, 115 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawPolygon(QPolygonF([QPointF(39, 26), QPointF(54, 26), QPointF(48, 13)]))
        p.drawPolygon(QPolygonF([QPointF(25, 38), QPointF(10, 38), QPointF(16, 51)]))
        if status:
            p.setPen(QPen(QColor("white"), 4))
            p.setBrush(QColor({"good": "#1FA35C", "warn": "#F2A100", "bad": "#D93025", "busy": "#8E8E93"}[status]))
            p.drawEllipse(QRectF(36, 36, 26, 26))
        p.end()
        result.addPixmap(image)
    return result


# ---------------------------------------------------------------- widgets

class Switch(QCheckBox):
    """An on/off switch. Works like a check box, also with the keyboard."""

    def __init__(self, text=""):
        super().__init__(text)
        self._spot = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.motion = QPropertyAnimation(self, b"spot", self)
        self.motion.setDuration(120)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._move)

    def _move(self, on):
        self.motion.stop()
        if not self.isVisible():
            self._spot = float(on)
            return self.update()
        self.motion.setStartValue(self._spot)
        self.motion.setEndValue(float(on))
        self.motion.start()

    def _get(self):
        return self._spot

    def _set(self, value):
        self._spot = value
        self.update()

    spot = Property(float, _get, _set)

    def sizeHint(self):
        width = self.fontMetrics().horizontalAdvance(self.text())
        return QSize(38 + (width + 10 if width else 0), 24)

    minimumSizeHint = sizeHint

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        top = (self.height() - 18) / 2
        body = QRectF(2, top, 32, 18)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(colours["accent" if self._spot > 0.5 else "track"]))
        p.drawRoundedRect(body, 9, 9)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(4 + 14 * self._spot, top + 2, 14, 14))
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(colours["accent"]), 1.5))
            p.drawRoundedRect(body.adjusted(-1.5, -2, 1.5, 2), 11, 11)
        if self.text():
            p.setPen(QColor(colours["text"]))
            p.drawText(self.rect().adjusted(44, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())


class Combo(QComboBox):
    """A drop-down list with a simple arrow, whose open list always shows every option in full"""

    def __init__(self):
        super().__init__()
        self.setView(QListView())
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.setMaxVisibleItems(12)

    def showPopup(self):
        view = self.view()
        view.setMinimumWidth(max(self.width(), view.sizeHintForColumn(0) + 28))
        view.setMinimumHeight(sum(view.sizeHintForRow(i) for i in range(min(self.count(), 12))) + 10)
        super().showPopup()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(colours["soft"]), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 13, self.height() / 2
        p.drawPolyline(QPolygonF([QPointF(x - 3.5, y - 1.5), QPointF(x, y + 2), QPointF(x + 3.5, y - 1.5)]))


class Tile(QWidget):
    """A small coloured square with a letter or an icon"""

    def __init__(self, colour, text="", glyph=None, size=28):
        super().__init__()
        self.colour, self.text, self.glyph = colour, text, glyph
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.colour))
        size = self.width()
        p.drawRoundedRect(self.rect(), size * 0.24, size * 0.24)
        if self.glyph:
            inner = round(size * 0.66)
            p.drawPixmap(round((size - inner) / 2), round((size - inner) / 2), pixmap(self.glyph, "#FFFFFF", inner))
        else:
            font = p.font()
            font.setPixelSize(round(size * 0.5))
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor("white"))
            p.drawText(self.rect(), Qt.AlignCenter, self.text)


def service_tile(name, size=28):
    return Tile(SERVICE_COLOURS[name], {"spotify": "S", "tidal": "T", "youtube": "Y"}[name], size=size)


def label(text, name=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def restyle(widget, name):
    """Changes which style rules a widget follows"""
    widget.setObjectName(name)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def button(text, action, name=None, tip=None, glyph=None):
    widget = QPushButton(text)
    widget.setCursor(Qt.PointingHandCursor)
    if name:
        widget.setObjectName(name)
    if tip:
        widget.setToolTip(tip)
    if glyph:
        widget.setIcon(icon(glyph, "on_accent" if name == "main" else "accent" if name in ("link", "round") else "text", 16))
        if not text:
            widget.setAccessibleName(tip or glyph)
    widget.clicked.connect(lambda: action())
    return widget


def row(*items, spacing=10):
    """Widgets side by side; None is free space. Wrapping texts take the free space."""
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, QWidget):
            layout.addWidget(item, 1 if isinstance(item, QLabel) and item.wordWrap() else 0)
        else:
            layout.addLayout(item, 1 if isinstance(item, QVBoxLayout) else 0)
    return layout


def column(*items, spacing=2):
    layout = QVBoxLayout()
    layout.setSpacing(spacing)
    for item in items:
        layout.addWidget(item) if isinstance(item, QWidget) else layout.addLayout(item)
    return layout


def group(*rows, padding=11):
    """A rounded box whose rows are separated by hairlines"""
    frame = QFrame()
    frame.setObjectName("group")
    outer = QVBoxLayout(frame)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    for number, item in enumerate(rows):
        if number:
            line = QFrame()
            line.setObjectName("hairline")
            line.setFixedHeight(1)
            holder = QHBoxLayout()
            holder.setContentsMargins(14, 0, 0, 0)
            holder.addWidget(line)
            outer.addLayout(holder)
        inner = QVBoxLayout()
        inner.setContentsMargins(14, padding, 14, padding)
        inner.addWidget(item) if isinstance(item, QWidget) else inner.addLayout(item)
        outer.addLayout(inner)
    return frame


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())
