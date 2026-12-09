"""Serial client for the tank_fw firmware (see docs/protocol.md)."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol

DEFAULT_BAUD = 115200
MAX_LINE = 39  # firmware limit, without the trailing newline


class Transport(Protocol):
    """Minimal byte-stream interface; pyserial's Serial satisfies it."""

    def write(self, data: bytes) -> int | None: ...
    def readline(self) -> bytes: ...
    def close(self) -> None: ...


class TankError(Exception):
    """Firmware replied with ERR <code>."""

    def __init__(self, code: str, command: str):
        super().__init__(f"{command!r} -> ERR {code}")
        self.code = code
        self.command = command


class TankTimeout(Exception):
    """No reply (or no EV BOOT) within the timeout."""


class BatteryState(IntEnum):
    """Latched low-battery state (Nano firmware >= 0.4.0)."""

    OK = 0
    LOW = 1  # warning, motors still run
    CRIT = 2  # cutoff: motors stopped, non-zero M -> ERR LOWBAT until "B CLR"


@dataclass(frozen=True)
class Status:
    target_left: int
    target_right: int
    current_left: int
    current_right: int
    failsafe: bool
    battery: BatteryState | None = None  # None: no battery protection (STM32, Nano < 0.4.0)


@dataclass(frozen=True)
class Config:
    accel: int
    decel: int
    duty_min: int
    duty_max: int
    timeout_ms: int


@dataclass(frozen=True)
class Battery:
    mv: int
    block_mv: int
    state: BatteryState | None = None  # None: no battery protection (STM32, Nano < 0.4.0)

    @property
    def volts(self) -> float:
        return self.mv / 1000


def _ints(reply: str, prefix: str, count: int, optional: int = 0) -> list[int]:
    """Parse "<prefix> n1 n2 ...": `count` fields, plus up to `optional` trailing ones."""
    parts = reply.split()
    if not parts or parts[0] != prefix or not count <= len(parts) - 1 <= count + optional:
        raise ValueError(f"unexpected reply: {reply!r}")
    return [int(p) for p in parts[1:]]


@dataclass(frozen=True)
class BatteryLimits:
    warn_mv: int
    cut_mv: int  # 0 = cutoff disabled


@dataclass(frozen=True)
class Compensation:
    ref_mv: int  # 0 = off
    factor: float  # duty multiplier currently applied


class Tank:
    """Synchronous, thread-safe client: one command -> exactly one reply.

    Asynchronous `EV ...` lines are collected in `events` (and passed to
    `on_event` if given) instead of being mistaken for replies.
    """

    def __init__(self, transport: Transport, reply_timeout: float = 1.0, on_event=None):
        self._t = transport
        self._lock = threading.Lock()
        self.reply_timeout = reply_timeout
        self.on_event = on_event
        self.events: deque[str] = deque(maxlen=100)
        self.firmware_version: str | None = None

    # -- construction -----------------------------------------------------

    @classmethod
    def open(
        cls,
        port: str,
        baud: int = DEFAULT_BAUD,
        boot_timeout: float = 3.0,
        **kwargs,
    ) -> Tank:
        """Open the port and wait for EV BOOT (opening the port resets the Nano)."""
        import serial  # lazy: tests and tooling don't need pyserial

        ser = serial.Serial(port, baud, timeout=0.1)
        tank = cls(ser, **kwargs)
        try:
            tank.wait_boot(boot_timeout)
        except Exception:
            ser.close()
            raise
        return tank

    def close(self) -> None:
        self._t.close()

    def __enter__(self) -> Tank:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- low level --------------------------------------------------------

    def _readline(self) -> str | None:
        raw = self._t.readline()
        if not raw:
            return None
        return raw.decode("ascii", errors="replace").strip()

    def _handle_event(self, line: str) -> None:
        self.events.append(line)
        if line.startswith("EV BOOT"):
            parts = line.split()
            self.firmware_version = parts[-1] if len(parts) >= 4 else None
        if self.on_event:
            self.on_event(line)

    def wait_boot(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self._readline()
            if line and line.startswith("EV "):
                self._handle_event(line)
                if line.startswith("EV BOOT"):
                    return
        raise TankTimeout("no EV BOOT from tank_fw")

    def command(self, cmd: str) -> str:
        """Send one command and return its reply; raise TankError on ERR."""
        if len(cmd) > MAX_LINE:
            raise ValueError(f"command longer than {MAX_LINE} chars: {cmd!r}")
        with self._lock:
            self._t.write(cmd.encode("ascii") + b"\n")
            deadline = time.monotonic() + self.reply_timeout
            while time.monotonic() < deadline:
                line = self._readline()
                if not line:
                    continue
                if line.startswith("EV "):
                    self._handle_event(line)
                    continue
                if line.startswith("ERR"):
                    raise TankError(line[3:].strip(), cmd)
                return line
        raise TankTimeout(f"no reply to {cmd!r}")

    def _ok(self, cmd: str) -> None:
        reply = self.command(cmd)
        if reply != "OK":
            raise ValueError(f"{cmd!r}: expected OK, got {reply!r}")

    # -- protocol ---------------------------------------------------------

    def move(self, left: int, right: int) -> None:
        self._ok(f"M {int(left)} {int(right)}")

    def stop(self) -> None:
        self._ok("S")

    def estop(self) -> None:
        self._ok("X")

    def set_ramp(self, accel: int, decel: int) -> None:
        self._ok(f"A {int(accel)} {int(decel)}")

    def set_duty(self, duty_min: int, duty_max: int) -> None:
        self._ok(f"D {int(duty_min)} {int(duty_max)}")

    def set_failsafe_timeout(self, ms: int) -> None:
        self._ok(f"T {int(ms)}")

    def ping(self) -> None:
        reply = self.command("P")
        if reply != "PONG":
            raise ValueError(f"P: expected PONG, got {reply!r}")

    def version(self) -> str:
        reply = self.command("V")
        parts = reply.split()
        if len(parts) != 3 or parts[0] != "VER":
            raise ValueError(f"unexpected reply: {reply!r}")
        return parts[2]

    def status(self) -> Status:
        tl, tr, cl, cr, fs, *bat = _ints(self.command("Q"), "ST", 5, optional=1)
        return Status(tl, tr, cl, cr, bool(fs), BatteryState(bat[0]) if bat else None)

    def config(self) -> Config:
        return Config(*_ints(self.command("C"), "CFG", 5))

    def battery(self) -> Battery:
        mv, block_mv, *state = _ints(self.command("B"), "BAT", 2, optional=1)
        return Battery(mv, block_mv, BatteryState(state[0]) if state else None)

    def battery_calibrate(self, mv: int) -> None:
        self._ok(f"B CAL {int(mv)}")

    def battery_reset(self) -> None:
        self._ok("B RST")

    def battery_limits(self) -> BatteryLimits:
        return BatteryLimits(*_ints(self.command("B LIM"), "BLIM", 2))

    def set_battery_limits(self, warn_mv: int, cut_mv: int) -> None:
        self._ok(f"B LIM {int(warn_mv)} {int(cut_mv)}")

    def battery_clear(self) -> None:
        """Clear a latched LOW/CRIT state; it trips again if the voltage is still low."""
        self._ok("B CLR")

    def compensation(self) -> Compensation:
        ref, permille = _ints(self.command("B CMP"), "BCMP", 2)
        return Compensation(ref, permille / 1000)

    def set_compensation(self, ref_mv: int) -> None:
        """Scale duty by ref_mv / Vbat; 0 turns compensation off."""
        self._ok(f"B CMP {int(ref_mv)}")
