"""Serial client for the tank_fw firmware (see docs/protocol.md)."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Status:
    target_left: int
    target_right: int
    current_left: int
    current_right: int
    failsafe: bool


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

    @property
    def volts(self) -> float:
        return self.mv / 1000


@dataclass(frozen=True)
class Storage:
    """Settings storage (FRAM) state, reply to F."""

    present: bool  # FRAM answers on I2C
    valid: bool  # FRAM holds a valid settings record (else the firmware runs on defaults)


def _ints(reply: str, prefix: str, count: int) -> list[int]:
    parts = reply.split()
    if not parts or parts[0] != prefix or len(parts) != count + 1:
        raise ValueError(f"unexpected reply: {reply!r}")
    return [int(p) for p in parts[1:]]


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
    def open(cls, port: str, baud: int = DEFAULT_BAUD, **kwargs) -> Tank:
        """Open the UART and check the link with V (see handshake())."""
        import serial  # lazy: tests and tooling don't need pyserial

        ser = serial.Serial(port, baud, timeout=0.1)
        ser.reset_input_buffer()
        tank = cls(ser, **kwargs)
        try:
            tank.handshake()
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

    def handshake(self, attempts: int = 3) -> str:
        """Check the link and read the firmware version with V.

        Over UART opening the port neither resets the MCU nor makes it say anything
        (EV BOOT comes at power-up only), so ask instead of waiting. A newline first
        terminates any partial line left in the firmware buffer; a stale reply to it
        (ERR LEN) only costs one retry.
        """
        self._t.write(b"\n")
        last: Exception | None = None
        for _ in range(attempts):
            try:
                self.firmware_version = self.version()
                return self.firmware_version
            except (TankError, TankTimeout, ValueError) as e:
                last = e
        raise TankTimeout(f"no valid answer to V: {last}")

    def command(self, cmd: str, *, check_len: bool = True) -> str:
        """Send one command and return its reply; raise TankError on ERR.

        check_len=False lets an over-long line through, e.g. to test ERR LEN.
        """
        if check_len and len(cmd) > MAX_LINE:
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
        tl, tr, cl, cr, fs = _ints(self.command("Q"), "ST", 5)
        return Status(tl, tr, cl, cr, bool(fs))

    def config(self) -> Config:
        return Config(*_ints(self.command("C"), "CFG", 5))

    def battery(self) -> Battery:
        return Battery(*_ints(self.command("B"), "BAT", 2))

    def battery_calibrate(self, mv: int) -> None:
        self._ok(f"B CAL {int(mv)}")

    def battery_reset(self) -> None:
        self._ok("B RST")

    def storage(self) -> Storage:
        present, valid = _ints(self.command("F"), "FRAM", 2)
        return Storage(bool(present), bool(valid))

    def save_settings(self) -> None:
        """Store the current A / D / T values in FRAM (applied at the next boot)."""
        self._ok("W")

    def reset_settings(self) -> None:
        """A / D / T back to firmware defaults, now and in FRAM."""
        self._ok("W RST")
