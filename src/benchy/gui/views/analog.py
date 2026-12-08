"""Analog panel meter, like a moving-coil voltmeter or ammeter on a lab bench.

A cream scale plate with a 90° arc, a thin black needle pivoting from the
bottom, a mirror strip under the scale and the unit in the middle. The
digital value and the monitor name are shown below the plate.
"""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen

from benchy.core.units import NO_PREFIX_UNITS, format_eng

from .. import theme
from .base import AutoRange, MonitorView

HALF_SPAN_DEG = 45.0  # the scale runs from 45° left of vertical to 45° right
PLATE_ASPECT = 1.6  # widest scale plate, relative to its height
DIVISIONS = 50  # minor ticks; every 5th is medium, every 10th is major and labelled

CASE = "#2a2d33"
PLATE = "#f1ede2"
PLATE_EDGE = "#c9c3b3"
INK = "#1d1d1d"
ALARM_ZONE = "#d64541"
NEEDLE = "#111111"

_PREFIXES = {-12: "p", -9: "n", -6: "µ", -3: "m", 0: "", 3: "k", 6: "M", 9: "G"}


def scale_prefix(lo: float, hi: float, unit: str) -> tuple[float, str]:
    """Divisor and prefixed unit for the scale numbers, e.g. (1e-3, "mA") for 0..0.5 A."""
    top = max(abs(lo), abs(hi))
    if unit in NO_PREFIX_UNITS or top == 0 or not math.isfinite(top):
        return 1.0, unit
    exp = int(math.floor(math.log10(top) / 3) * 3)
    exp = max(-12, min(9, exp))
    return 10.0**exp, f"{_PREFIXES[exp]}{unit}"


def scale_label(value: float) -> str:
    """Short scale number: 0, 0.5, 1.5, 10, 250 (no trailing zeros)."""
    if abs(value) < 1e-9:
        return "0"
    text = f"{value:.3g}"
    return text.rstrip("0").rstrip(".") if "." in text and "e" not in text else text


class AnalogView(MonitorView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._target = math.nan
        self._shown = math.nan
        self._range = AutoRange()
        self._lo, self._hi = 0.0, 1.0
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._animate)
        self.setMinimumSize(180, 150)

    def set_data(self, t: np.ndarray, v: np.ndarray, stats: dict) -> None:
        self._target = float(v[-1]) if len(v) else math.nan
        self._lo, self._hi = self._range.update(self.cfg, stats or {})
        if not math.isfinite(self._shown):
            self._shown = self._target
        if not self._timer.isActive():
            self._timer.start()

    def _animate(self) -> None:
        if not (math.isfinite(self._target) and math.isfinite(self._shown)):
            self._shown = self._target
            self._timer.stop()
        else:
            diff = self._target - self._shown
            if abs(diff) <= (self._hi - self._lo) * 1e-4:
                self._shown = self._target
                self._timer.stop()
            else:
                self._shown += diff * 0.25
        self.update()

    def _angle(self, value: float) -> float:
        """Needle angle in degrees, counter-clockwise from the +x axis (90° = straight up)."""
        frac = (value - self._lo) / (self._hi - self._lo)
        frac = min(1.03, max(-0.03, frac))  # a needle pinned just past the end stops
        return 90.0 + HALF_SPAN_DEG - frac * 2 * HALF_SPAN_DEG

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())

        # ---- case and scale plate ----------------------------------------
        # A real panel meter has a fixed shape: in a wide window, centre a
        # meter body whose plate is at most PLATE_ASPECT times as wide as tall.
        strip_h = max(34.0, min(64.0, h * 0.2))  # readout strip under the plate
        margin = max(8.0, min(w, h) * 0.04)
        plate_h_max = h - 8 - 2 * margin - strip_h
        body_w = min(w - 8, plate_h_max * PLATE_ASPECT + 2 * margin)
        case = QRectF((w - body_w) / 2, 4, body_w, h - 8)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(CASE))
        p.drawRoundedRect(case, 10, 10)

        plate = QRectF(case.left() + margin, case.top() + margin,
                       case.width() - 2 * margin, case.height() - 2 * margin - strip_h)
        if plate.width() < 40 or plate.height() < 40:
            p.end()
            return
        grad = QLinearGradient(plate.topLeft(), plate.bottomLeft())
        grad.setColorAt(0, QColor("#f7f4ec"))
        grad.setColorAt(1, QColor("#e4dfd1"))
        p.setPen(QPen(QColor(PLATE_EDGE), 1.5))
        p.setBrush(grad)
        p.drawRoundedRect(plate, 4, 4)

        # Pivot below the plate's bottom edge; the arc sits in the upper part.
        sin_h = math.sin(math.radians(HALF_SPAN_DEG))
        radius = min(plate.width() * 0.39 / sin_h, plate.height() * 0.78)
        pivot = QPointF(plate.center().x(), plate.bottom() - plate.height() * 0.06)
        if pivot.y() - radius * 1.17 < plate.top():  # leave room for the numbers above the arc
            radius = (pivot.y() - plate.top()) / 1.17

        def point(angle: float, r: float) -> QPointF:
            rad = math.radians(angle)
            return QPointF(pivot.x() + math.cos(rad) * r, pivot.y() - math.sin(rad) * r)

        def arc(r: float, a_from: float, a_to: float, pen: QPen) -> None:
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            rect = QRectF(pivot.x() - r, pivot.y() - r, 2 * r, 2 * r)
            p.drawArc(rect, int(a_from * 16), int((a_to - a_from) * 16))

        left, right = 90 + HALF_SPAN_DEG, 90 - HALF_SPAN_DEG

        # ---- alarm zones and mirror strip ---------------------------------
        zone_pen = QPen(QColor(ALARM_ZONE), max(3.0, radius * 0.045), Qt.SolidLine, Qt.FlatCap)
        lo_alarm, hi_alarm = self.cfg.get("alarm_low"), self.cfg.get("alarm_high")
        zone_r = radius * 0.975
        if hi_alarm is not None and hi_alarm < self._hi:
            arc(zone_r, self._angle(max(hi_alarm, self._lo)), right, zone_pen)
        if lo_alarm is not None and lo_alarm > self._lo:
            arc(zone_r, left, self._angle(min(lo_alarm, self._hi)), zone_pen)

        mirror_w = max(3.0, radius * 0.05)
        mirror = QPen(QColor("#b9c0c8"), mirror_w, Qt.SolidLine, Qt.FlatCap)
        arc(radius * 0.86, left, right, mirror)
        arc(radius * 0.86 - mirror_w * 0.3, left, right, QPen(QColor("#e9edf1"), mirror_w * 0.25))

        # ---- scale ----------------------------------------------------------
        arc(radius, left, right, QPen(QColor(INK), max(1.0, radius * 0.008)))
        divisor, unit_text = scale_prefix(self._lo, self._hi, self.unit)
        number_font = QFont(self.font())
        number_font.setPixelSize(max(9, int(radius * 0.085)))
        p.setFont(number_font)
        for i in range(DIVISIONS + 1):
            angle = left - (left - right) * i / DIVISIONS
            major, medium = i % 10 == 0, i % 5 == 0
            length = radius * (0.10 if major else 0.065 if medium else 0.04)
            p.setPen(QPen(QColor(INK), max(1.0, radius * (0.012 if major else 0.007))))
            p.drawLine(point(angle, radius), point(angle, radius - length))
            if major:
                value = (self._lo + (self._hi - self._lo) * i / DIVISIONS) / divisor
                at = point(angle, radius * 1.09)
                p.setPen(QColor(INK))
                p.drawText(QRectF(at.x() - 40, at.y() - 12, 80, 24), Qt.AlignCenter, scale_label(value))

        # unit, large in the middle of the plate, as on a real panel meter
        unit_font = QFont(self.font())
        unit_font.setPixelSize(max(12, int(radius * 0.2)))
        unit_font.setBold(True)
        p.setFont(unit_font)
        p.setPen(QColor(INK))
        p.drawText(QRectF(pivot.x() - radius, pivot.y() - radius * 0.62, 2 * radius, radius * 0.3),
                   Qt.AlignCenter, unit_text or "")

        # ---- needle -----------------------------------------------------------
        if math.isfinite(self._shown):
            angle = self._angle(self._shown)
            tip = point(angle, radius * 0.99)
            base = point(angle, radius * 0.08)
            p.setPen(QPen(QColor(0, 0, 0, 60), max(1.5, radius * 0.012), Qt.SolidLine, Qt.RoundCap))
            p.drawLine(base + QPointF(2, 2), tip + QPointF(2, 2))  # soft shadow on the plate
            p.setPen(QPen(QColor(NEEDLE), max(1.2, radius * 0.009), Qt.SolidLine, Qt.RoundCap))
            p.drawLine(base, tip)

        # pivot cover: a dark half-disc at the bottom of the plate
        cover_r = radius * 0.13
        cover = QPainterPath()
        cover.moveTo(pivot.x() - cover_r, plate.bottom())
        cover.arcTo(QRectF(pivot.x() - cover_r, pivot.y() - cover_r, 2 * cover_r, 2 * cover_r), 180, -180)
        cover.lineTo(pivot.x() + cover_r, plate.bottom())
        cover.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3b3f46"))
        p.save()
        p.setClipRect(plate)
        p.drawPath(cover)
        p.restore()

        # zero-adjust screw on the case, under the plate
        screw_r = max(3.0, min(7.0, strip_h * 0.11))
        screw = QPointF(pivot.x(), plate.bottom() + margin * 0.5 + screw_r)
        p.setPen(QPen(QColor("#15171a"), 1))
        p.setBrush(QColor("#555b63"))
        p.drawEllipse(screw, screw_r, screw_r)
        p.setPen(QPen(QColor("#15171a"), max(1.0, screw_r * 0.35)))
        p.drawLine(screw + QPointF(-screw_r * 0.7, screw_r * 0.25), screw + QPointF(screw_r * 0.7, -screw_r * 0.25))

        # ---- digital readout and name under the plate -------------------------
        alarm = self.alarm_state(self._target)
        strip = QRectF(case.left() + margin, plate.bottom() + margin * 0.5 + 2 * screw_r + 2,
                       case.width() - 2 * margin, case.bottom() - plate.bottom() - margin * 0.5 - 2 * screw_r - 4)
        value_font = theme.mono_font(10, bold=True)
        value_font.setPixelSize(max(10, int(min(strip.height() * 0.5, w * 0.06))))
        p.setFont(value_font)
        p.setPen(QColor(theme.BAD if alarm else theme.LCD))
        p.drawText(QRectF(strip.left(), strip.top(), strip.width(), strip.height() * 0.62),
                   Qt.AlignCenter, format_eng(self._target, self.unit, self.digits))
        label_font = QFont(self.font())
        label_font.setPixelSize(max(8, int(strip.height() * 0.26)))
        p.setFont(label_font)
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRectF(strip.left(), strip.top() + strip.height() * 0.6, strip.width(), strip.height() * 0.4),
                   Qt.AlignCenter, self.cfg.get("name") or self.cfg.get("query", ""))
        p.end()
