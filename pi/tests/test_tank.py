from collections import deque

import pytest

from robot_pi.tank import (
    Battery,
    BatteryLimits,
    BatteryState,
    Compensation,
    Config,
    Status,
    Tank,
    TankError,
    TankTimeout,
)


class FakeTransport:
    """Scripted transport: maps a sent command to the lines the firmware 'replies'."""

    def __init__(self, script: dict[str, list[str]], pending: list[str] | None = None):
        self.script = script
        self.rx: deque[bytes] = deque((line + "\r\n").encode() for line in pending or [])
        self.sent: list[str] = []

    def write(self, data: bytes) -> int:
        cmd = data.decode().rstrip("\n")
        self.sent.append(cmd)
        for line in self.script.get(cmd, []):
            self.rx.append((line + "\r\n").encode())
        return len(data)

    def readline(self) -> bytes:
        return self.rx.popleft() if self.rx else b""

    def close(self) -> None:
        pass


def make(script, pending=None) -> tuple[Tank, FakeTransport]:
    t = FakeTransport(script, pending)
    return Tank(t, reply_timeout=0.05), t


def test_wait_boot_parses_version():
    tank, _ = make({}, pending=["garbage", "EV BOOT tank_fw 1.2.3"])
    tank.wait_boot(0.1)
    assert tank.firmware_version == "1.2.3"


def test_wait_boot_timeout():
    tank, _ = make({})
    with pytest.raises(TankTimeout):
        tank.wait_boot(0.05)


def test_move_sends_command():
    tank, t = make({"M 500 -500": ["OK"]})
    tank.move(500, -500)
    assert t.sent == ["M 500 -500"]


def test_error_reply_raises():
    tank, _ = make({"M 2000 0": ["ERR RANGE"]})
    with pytest.raises(TankError) as ei:
        tank.move(2000, 0)
    assert ei.value.code == "RANGE"


def test_event_before_reply_is_collected():
    seen = []
    tank, _ = make({"Q": ["EV FAILSAFE", "ST 0 0 120 -40 1"]})
    tank.on_event = seen.append
    assert tank.status() == Status(0, 0, 120, -40, True)
    assert seen == ["EV FAILSAFE"]
    assert list(tank.events) == ["EV FAILSAFE"]


def test_config_and_battery():
    tank, _ = make({"C": ["CFG 2000 3000 0 228 500"], "B": ["BAT 13284 13301"]})
    assert tank.config() == Config(2000, 3000, 0, 228, 500)
    b = tank.battery()
    assert b == Battery(13284, 13301)
    assert b.volts == pytest.approx(13.284)


def test_version_and_ping():
    tank, _ = make({"V": ["VER tank_fw 0.4.0"], "P": ["PONG"]})
    assert tank.version() == "0.4.0"
    tank.ping()


def test_no_reply_times_out():
    tank, _ = make({})
    with pytest.raises(TankTimeout):
        tank.stop()


def test_too_long_command_rejected():
    tank, t = make({})
    with pytest.raises(ValueError):
        tank.command("X" * 40)
    assert t.sent == []


def test_status_and_battery_with_state():
    tank, _ = make({"Q": ["ST 0 0 0 0 0 2"], "B": ["BAT 11150 10980 2"]})
    st = tank.status()
    assert st.battery is BatteryState.CRIT
    assert tank.battery() == Battery(11150, 10980, BatteryState.CRIT)


def test_old_firmware_replies_still_parse():
    tank, _ = make({"Q": ["ST 1 2 3 4 0"], "B": ["BAT 13284 13301"]})
    assert tank.status().battery is None
    assert tank.battery().state is None


def test_lowbat_error_and_event():
    tank, _ = make({"M 300 300": ["EV BAT CRIT 11180", "ERR LOWBAT"]})
    with pytest.raises(TankError) as e:
        tank.move(300, 300)
    assert e.value.code == "LOWBAT"
    assert list(tank.events) == ["EV BAT CRIT 11180"]


def test_battery_limits_and_compensation():
    tank, t = make(
        {
            "B LIM": ["BLIM 12000 11200"],
            "B LIM 12200 11000": ["OK"],
            "B CLR": ["OK"],
            "B CMP": ["BCMP 13400 1031"],
            "B CMP 0": ["OK"],
        }
    )
    assert tank.battery_limits() == BatteryLimits(12000, 11200)
    tank.set_battery_limits(12200, 11000)
    tank.battery_clear()
    assert tank.compensation() == Compensation(13400, 1.031)
    tank.set_compensation(0)
    assert t.sent == ["B LIM", "B LIM 12200 11000", "B CLR", "B CMP", "B CMP 0"]
