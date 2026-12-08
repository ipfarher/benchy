"""Smoke tests of the GUI (runs headless with QT_QPA_PLATFORM=offscreen)."""

import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def app():
    QCoreApplication.setOrganizationName("BenchyTests")
    QCoreApplication.setApplicationName("tests")
    application = QApplication.instance() or QApplication([])
    from benchy.gui import theme

    theme.apply_theme(application)
    return application


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def test_main_window_demo(app, backend):
    from benchy.gui.main_window import MainWindow
    from benchy.gui.views import VIEW_TYPES

    window = MainWindow(backend)
    window.show()
    assert window.stack.currentWidget() is window.welcome
    backend.load_demo()
    pump(app, 2.0)
    assert len(window._windows) == len(backend.monitors())
    assert window.stack.currentWidget() is window.mdi
    _, monitor_window = next(iter(window._windows.values()))
    assert len(monitor_window._t) > 0
    # every display type can render live data
    for key in VIEW_TYPES:
        monitor_window.display_combo.setCurrentIndex(monitor_window.display_combo.findData(key))
        pump(app, 0.2)
        monitor_window.grab()
    pump(app, 0.3)
    assert backend.monitors()[0]["display"] == list(VIEW_TYPES)[-1]
    window.close()


def test_dialogs_build_configs(app, backend):
    from benchy.gui.dialogs import InstrumentDialog, MonitorDialog

    dlg = InstrumentDialog(backend, backend.transports())
    dlg.name_edit.setText("My scope")
    dlg.transport_combo.setCurrentIndex(dlg.transport_combo.findData("tcp"))
    cfg = dlg.result_config()
    assert cfg["transport"] == "tcp" and cfg["params"]["port"] == 5025 and cfg["name"] == "My scope"

    inst = backend.add_instrument({"name": "PSU", "kind": "Power Supply", "transport": "sim",
                                   "params": {"model": "PSU", "latency_ms": 10}})
    mdlg = MonitorDialog(backend, backend.instruments(), [])
    mdlg.preset_combo.setCurrentIndex(1)
    mdlg._preset_chosen()
    mdlg.rate_spin.setValue(10_000)  # clamped by the link limit
    cfg = mdlg.result_config()
    assert cfg["instrument_id"] == inst["id"]
    assert cfg["query"] == "MEAS:VOLT?" and cfg["unit"] == "V"
    assert cfg["rate_hz"] < 100


def test_share_this_computer(app, backend, monkeypatch):
    from benchy.gui.main_window import MainWindow
    from benchy.remote.client import RemoteBackend

    window = MainWindow(backend)
    window.show()
    try:
        assert window.start_sharing("127.0.0.1", 0)
        port = window._share_server.port
        assert window.actions_["share"].isChecked()
        assert str(port) in window.share_label.text()

        # A remote client's changes show up in the sharing window.
        remote = RemoteBackend("127.0.0.1", port)
        try:
            remote.add_instrument({"name": "Remote DMM", "transport": "sim", "params": {"model": "DMM"}})
            pump(app, 1.0)
            assert [i["name"] for i in window._instruments.values()] == ["Remote DMM"]
        finally:
            remote.close()

        # The port is taken now: a second share fails with a message, not a crash.
        warnings = []
        monkeypatch.setattr("benchy.gui.main_window.QMessageBox.warning",
                            lambda *a, **k: warnings.append(a))
        other = MainWindow(backend)
        assert not other.start_sharing("127.0.0.1", port)
        assert warnings and other._share_server is None
        other._poll_timer.stop()
        other._live_timer.stop()
        other.deleteLater()

        window.stop_sharing()
        assert window._share_server is None and not window.actions_["share"].isChecked()
    finally:
        window.close()


def test_trend_scale_helpers():
    from benchy.gui.views.trend import format_quantity, parse_quantity, step_125

    assert step_125(1.0, 1) == 2.0
    assert step_125(2.0, 1) == 5.0
    assert step_125(5.0, 1) == 10.0
    assert step_125(1.0, -1) == 0.5
    assert step_125(0.5, -2) == 0.1
    assert step_125(0.3, 0) == 0.5  # snaps onto the sequence
    assert format_quantity(0.5, "V", "/div") == "500 mV/div"
    assert format_quantity(2.0, "V", "/div") == "2 V/div"
    assert format_quantity(1.25, "A") == "1.25 A"
    assert parse_quantity("500 mV/div") == 0.5
    assert parse_quantity("20m") == 0.02
    assert parse_quantity("-1.5e-3") == -1.5e-3
    assert parse_quantity("2 kOhm") == 2000.0
    assert parse_quantity("abc") is None


def test_trend_vertical_controls(app):
    import numpy as np

    from benchy.gui.views.trend import DIVISIONS, TrendView

    view = TrendView()
    view.resize(500, 300)
    view.show()
    saved = []
    view.settings_changed.connect(saved.append)
    view.set_config({"unit": "V"})
    t = np.arange(100.0) + 1e9
    v = 3.0 + 0.4 * np.sin(t / 5)
    view.set_data(t, v, {"mean": 3.0})
    assert view.per_div is None and view.auto_check.isChecked()

    view.set_vertical(0.5, 1.0)
    lo, hi = view.plot.getViewBox().viewRange()[1]
    assert (lo, hi) == pytest.approx((1.0 - 0.5 * DIVISIONS / 2, 1.0 + 0.5 * DIVISIONS / 2))
    assert saved[-1] == {"y_per_div": 0.5, "y_center": 1.0}
    assert "500 mV/div" in view.div_spin.text()

    view.div_spin.stepBy(1)  # one click on the knob: 0.5 -> 1 V/div
    assert view.per_div == 1.0 and saved[-1]["y_per_div"] == 1.0

    view.autoset()  # data spans 2.6..3.4 V
    per_div, center = saved[-1]["y_per_div"], saved[-1]["y_center"]
    assert per_div == pytest.approx(0.2) and center == pytest.approx(3.0, abs=0.02)

    # An older config arriving before the change is saved doesn't undo it...
    view.set_config({"unit": "V", "y_per_div": 1.0, "y_center": 1.0})
    assert view.per_div == pytest.approx(0.2)
    # ...the saved one is accepted, and later changes from elsewhere are applied.
    view.set_config({"unit": "V", "y_per_div": per_div, "y_center": center})
    view.set_config({"unit": "V", "y_per_div": None, "y_center": 0.0})
    assert view.per_div is None and view.auto_check.isChecked()
    view.close()


def test_trend_scale_is_saved_with_the_monitor(app, backend):
    from benchy.gui.main_window import MainWindow

    window = MainWindow(backend)
    window.show()
    try:
        inst = backend.add_instrument({"name": "DMM", "transport": "sim", "params": {"model": "DMM"}})
        mon = backend.add_monitor({"instrument_id": inst["id"], "query": "MEAS:VOLT:DC?",
                                   "unit": "V", "display": "trend"})
        pump(app, 1.0)
        _, monitor_window = window._windows[mon["id"]]
        monitor_window.view.set_vertical(0.2, 5.0)
        pump(app, 1.5)  # debounce, then saved through the backend
        saved = next(m for m in backend.monitors() if m["id"] == mon["id"])
        assert (saved["y_per_div"], saved["y_center"]) == (0.2, 5.0)
        # and it survives a workspace round trip
        data = backend.export_workspace()
        assert data["monitors"][0]["y_per_div"] == 0.2
    finally:
        window.close()


def test_console_output_buttons(app, backend):
    from benchy.gui.console import ConsoleWidget

    psu = backend.add_instrument({"name": "PSU", "kind": "Power Supply", "transport": "sim",
                                  "params": {"model": "PSU"}})
    dmm = backend.add_instrument({"name": "DMM", "kind": "Multimeter", "transport": "sim",
                                  "params": {"model": "DMM"}})
    backend.connect(psu["id"])
    console = ConsoleWidget(lambda: backend)
    console.show()
    console.set_instruments(backend.instruments())

    console.select_instrument(dmm["id"])
    assert not console.on_button.isVisible()  # a multimeter has no output

    console.select_instrument(psu["id"])
    assert console.on_button.isVisible() and console.on_button.text() == "Output ON"
    console.on_button.click()
    pump(app, 0.5)
    assert backend.query(psu["id"], "OUTP?").strip() == "1"
    assert "output is ON" in console.output.toPlainText()
    console.off_button.click()
    pump(app, 0.5)
    assert backend.query(psu["id"], "OUTP?").strip() == "0"
    assert "output is OFF" in console.output.toPlainText()
    console.close()


def test_logo_loads(app):
    from benchy.gui import theme

    assert theme.LOGO_SVG.exists()
    assert not theme.app_icon().isNull()
    assert theme.logo_pixmap(64).width() == 64


def test_panel_meter_scale():
    from benchy.gui.views.analog import scale_label, scale_prefix

    assert scale_prefix(0.4, 0.6, "A") == (1e-3, "mA")
    assert scale_prefix(4.95, 5.05, "V") == (1.0, "V")
    assert scale_prefix(0, 2500, "Hz") == (1e3, "kHz")
    assert scale_prefix(-10, 30, "dBm") == (1.0, "dBm")  # no prefix for dB units
    assert [scale_label(v) for v in (0, 0.6, 1.2, 3.0, 250.0, 4.97)] == ["0", "0.6", "1.2", "3", "250", "4.97"]
