"""One monitored variable: header controls, display and statistics."""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from benchy.core.export import write_samples_csv
from benchy.core.statistics import window_stats

from . import theme
from .stats_panel import StatsPanel
from .views import VIEW_TYPES, create_view


def _tool(glyph: str, tip: str, color: str = theme.TEXT, checkable: bool = False) -> QToolButton:
    b = QToolButton()
    b.setIcon(theme.glyph_icon(glyph, color))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setAutoRaise(True)
    return b


class MonitorWindow(QWidget):
    start_requested = Signal(str)
    stop_requested = Signal(str)
    reset_requested = Signal(str)
    edit_requested = Signal(str)
    settings_changed = Signal(str, dict)  # monitor id, changed config keys

    SAVE_DELAY_MS = 400  # wait for the knobs to settle before saving view settings

    STATS_INTERVAL = 0.25  # s

    def __init__(self, cfg: dict, instrument_name: str, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.monitor_id = cfg["id"]
        self.running = False
        self._status: dict = {}
        self._stats: dict = {}
        self._gen = None
        self._t: deque[float] = deque(maxlen=cfg.get("history", 10000))
        self._v: deque[float] = deque(maxlen=cfg.get("history", 10000))
        self._dirty = False
        self._last_stats_update = 0.0
        self._unsaved: dict = {}
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(self.SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._save_view_settings)

        # header
        self.title = QLabel()
        self.title.setProperty("heading", True)
        self.subtitle = QLabel()
        self.subtitle.setProperty("muted", True)
        self.state_label = QLabel()
        self.display_combo = QComboBox()
        for key, (label, _) in VIEW_TYPES.items():
            self.display_combo.addItem(label, key)
        self.display_combo.setToolTip("Display type")
        self.run_button = _tool("", "Start / stop sampling")
        self.reset_button = _tool("↺", "Reset statistics and data")
        self.stats_button = _tool("Σ", "Show statistics", checkable=True)
        self.stats_button.setChecked(True)
        self.edit_button = _tool("✎", "Edit monitor settings")
        self.export_button = _tool("⇩", "Export data to CSV")

        header = QHBoxLayout()
        header.setContentsMargins(6, 4, 6, 0)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        header.addLayout(titles, 1)
        header.addWidget(self.state_label)
        header.addWidget(self.display_combo)
        for b in (self.run_button, self.reset_button, self.stats_button, self.edit_button, self.export_button):
            header.addWidget(b)

        self.view = create_view(cfg.get("display", "digital"))
        self.view.settings_changed.connect(self._view_settings_changed)
        self.stats_panel = StatsPanel()
        self.stats_scroll = QScrollArea()
        self.stats_scroll.setWidget(self.stats_panel)
        self.stats_scroll.setWidgetResizable(True)
        self.stats_scroll.setFrameShape(QScrollArea.NoFrame)
        self.stats_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stats_scroll.setMinimumWidth(self.stats_panel.minimumWidth() + 14)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.view)
        self.splitter.addWidget(self.stats_scroll)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(header)
        layout.addWidget(self.splitter, 1)

        self.run_button.clicked.connect(self._toggle_run)
        self.reset_button.clicked.connect(lambda: self.reset_requested.emit(self.monitor_id))
        self.edit_button.clicked.connect(lambda: self.edit_requested.emit(self.monitor_id))
        self.export_button.clicked.connect(self.export_csv)
        self.stats_button.toggled.connect(self.stats_scroll.setVisible)
        self.display_combo.currentIndexChanged.connect(self._display_selected)

        self.apply_config(cfg, instrument_name)
        self.set_status({"running": False})

    # ---- configuration -----------------------------------------------------
    def apply_config(self, cfg: dict, instrument_name: str) -> None:
        old_display = self.cfg.get("display")
        self.cfg = cfg
        self.title.setText(cfg.get("name") or cfg["query"])
        self.subtitle.setText(f"{instrument_name}  •  {cfg['query']}  •  {cfg['rate_hz']:g} Hz")
        self.setWindowTitle(f"{cfg.get('name') or cfg['query']} — {instrument_name}")
        history = int(cfg.get("history", 10000))
        if history != self._t.maxlen:
            self._t = deque(self._t, maxlen=history)
            self._v = deque(self._v, maxlen=history)
        display = cfg.get("display", "digital")
        if display != old_display or self.view is None:
            self._swap_view(display)
        self.display_combo.blockSignals(True)
        self.display_combo.setCurrentIndex(max(0, self.display_combo.findData(display)))
        self.display_combo.blockSignals(False)
        self.view.set_config(cfg)
        self._dirty = True

    def _swap_view(self, display: str) -> None:
        new_view = create_view(display)
        new_view.settings_changed.connect(self._view_settings_changed)
        new_view.set_config(self.cfg)
        old = self.splitter.replaceWidget(0, new_view)
        if old is not None:
            old.deleteLater()
        self.view = new_view
        self._dirty = True

    def _display_selected(self) -> None:
        key = self.display_combo.currentData()
        self.cfg = {**self.cfg, "display": key}
        self._swap_view(key)
        self.settings_changed.emit(self.monitor_id, {"display": key})

    def _view_settings_changed(self, changes: dict) -> None:
        self.cfg = {**self.cfg, **changes}
        self._unsaved.update(changes)
        self._save_timer.start()

    def _save_view_settings(self) -> None:
        changes, self._unsaved = self._unsaved, {}
        if changes:
            self.settings_changed.emit(self.monitor_id, changes)

    # ---- data --------------------------------------------------------------
    def ingest(self, entry: dict) -> None:
        if entry.get("gen") != self._gen:
            self._gen = entry.get("gen")
            self._t.clear()
            self._v.clear()
            self._dirty = True
        if entry.get("t"):
            self._t.extend(entry["t"])
            self._v.extend(entry["v"])
            self._dirty = True
        if "stats" in entry:
            self._stats = entry["stats"]
        self.set_status(entry)

    def set_status(self, status: dict) -> None:
        self._status = status
        running = bool(status.get("running"))
        error = status.get("last_error", "")
        if running != self.running or not self.state_label.text():
            self.running = running
            self.run_button.setIcon(theme.shape_icon("stop" if running else "play", theme.BAD if running else theme.GOOD))
            self.run_button.setToolTip("Stop sampling" if running else "Start sampling")
        if running:
            text, color = "● RUN", theme.GOOD
        elif error:
            text, color = "● STOPPED", theme.BAD
        else:
            text, color = "● STOP", theme.MUTED
        self.state_label.setText(text)
        self.state_label.setStyleSheet(f"color: {color}; font-weight: bold;")
        self.state_label.setToolTip(error)

    def refresh(self) -> None:
        if not self._dirty or not self.isVisible():
            return
        self._dirty = False
        t = np.fromiter(self._t, dtype=float, count=len(self._t))
        v = np.fromiter(self._v, dtype=float, count=len(self._v))
        self.view.set_data(t, v, self._stats)
        now = time.monotonic()
        if self.stats_scroll.isVisible() and now - self._last_stats_update >= self.STATS_INTERVAL:
            self._last_stats_update = now
            self.stats_panel.update_stats(self.cfg, self._stats, window_stats(t[-2000:], v[-2000:]), self._status)

    def last_value(self) -> float | None:
        return self._v[-1] if self._v else None

    # ---- actions --------------------------------------------------------------
    def _toggle_run(self) -> None:
        (self.stop_requested if self.running else self.start_requested).emit(self.monitor_id)

    def export_csv(self) -> None:
        if not self._t:
            QMessageBox.information(self, "Export", "There is no data to export yet.")
            return
        name = (self.cfg.get("name") or "monitor").replace(" ", "_")
        default = f"{name}_{datetime.now():%Y%m%d_%H%M%S}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Export data", default, "CSV files (*.csv)")
        if not path:
            return
        count = write_samples_csv(path, self._t, self._v,
                                  name=self.cfg.get("name", ""), query=self.cfg.get("query", ""),
                                  unit=self.cfg.get("unit", ""))
        QMessageBox.information(self, "Export", f"Saved {count} samples to\n{path}")
