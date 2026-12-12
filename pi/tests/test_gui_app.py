"""Smoke test of the Qt window against the simulator (offscreen)."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from robot_pi.gui.app import MainWindow  # noqa: E402
from robot_pi.gui.commands import COMMANDS  # noqa: E402
from robot_pi.gui.sim import SIM_PORT  # noqa: E402

QtTest = pytest.importorskip("PySide6.QtTest")
QtCore = pytest.importorskip("PySide6.QtCore")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def spin(app, cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_window_connects_and_selftest_passes(app):
    win = MainWindow()
    try:
        idx = win.port_combo.findData(SIM_PORT)
        assert idx >= 0
        win.port_combo.setCurrentIndex(idx)
        win.toggle_connection()
        assert spin(app, lambda: win.connected)
        assert "0.0.0-sim" in win.conn_label.text()

        p_row = next(i for i, c in enumerate(COMMANDS) if c.template == "P")
        win.send_catalog(p_row)
        assert spin(app, lambda: win._cmd_replies[p_row].text() == "PONG")

        win.run_selftest()
        assert spin(app, lambda: win.selftest_btn.isEnabled(), timeout=10)
        assert "помилок 0" in win.selftest_summary.text()

        win._joy_moved(0.0, 1.0)
        assert win.drive_label.text() == "M 400 400"
        assert spin(app, lambda: win.bars[(0, "tgt")].value == 400)
        win.stop(True)

        # Keyboard driving (W), then Space = emergency stop
        win.show()
        win.activateWindow()
        win.drive_label.setFocus()
        spin(app, lambda: win.isActiveWindow(), timeout=1)
        if win.isActiveWindow():
            QtTest.QTest.keyPress(win, QtCore.Qt.Key.Key_W)
            assert win.drive_label.text() == "M 400 400"
            QtTest.QTest.keyRelease(win, QtCore.Qt.Key.Key_W)
            assert win.drive_label.text() == "M 0 0"
            QtTest.QTest.keyClick(win, QtCore.Qt.Key.Key_Space)
            assert win.drive_label.text() == "X"

        win.toggle_connection()
        assert spin(app, lambda: not win.connected and not win.link.running)
    finally:
        win.close()


def test_drive_key_mac_fallback(app, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from robot_pi.gui import app as gui_app

    monkeypatch.setattr(gui_app.sys, "platform", "darwin")

    def ev(key, vkey, text=""):
        return QKeyEvent(
            QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, 0, vkey, 0, text
        )

    assert gui_app.drive_key(ev(Qt.Key.Key_W, 13, "w")) == "fwd"
    # Space or Escape with virtual key 0 (synthetic events) must not count as "A"
    assert gui_app.drive_key(ev(Qt.Key.Key_Space, 0, " ")) is None
    assert gui_app.drive_key(ev(Qt.Key.Key_Escape, 0)) is None
    # Other layouts: map by the physical key (here Greek letters on W/A)
    assert gui_app.drive_key(ev(0x03C2, 13, "ς")) == "fwd"
    assert gui_app.drive_key(ev(0x0391, 0, "α")) == "left"


def test_network_ports_listed_and_remembered(app, tmp_path):
    from robot_pi.gui.discovery import SERVICE_TYPE, Discovery

    d = Discovery()
    d.add(f"wall-e.{SERVICE_TYPE}", ["192.168.1.50"], 5555)
    settings = QtCore.QSettings(str(tmp_path / "gui.ini"), QtCore.QSettings.Format.IniFormat)
    win = MainWindow(discovery=d, settings=settings)
    try:
        assert win.port_combo.findData("tcp://192.168.1.50:5555") >= 0
        win._remember_port("/dev/ttyUSB0")  # local ports are not remembered
        assert win._last_network() == ""
        win._remember_port("wall-e.local")
        win.refresh_ports()
        idx = win.port_combo.findData("wall-e.local")
        assert idx >= 0
        assert "останнє" in win.port_combo.itemText(idx)
    finally:
        win.close()
