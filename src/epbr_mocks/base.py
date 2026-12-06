"""Shared plumbing for mock CAN devices.

Every mock device is a class with two methods the runner calls:

    on_rx(msg, now)   -> a frame arrived on the bus; react if it's ours
    tick(now)         -> send any periodic broadcast that's due; update state

`now` is a time in seconds (time.monotonic() in real runs, a fake clock in
tests). Nothing here knows whether the bus is vcan0, a PCAN-USB or python-can's
in-memory 'virtual' bus, so the same mock runs in SIL, HIL and unit tests.
"""

from __future__ import annotations

from pathlib import Path

import can
import cantools

DEFAULT_DBC = Path(__file__).resolve().parent / "dbc" / "main_bus.dbc"


def load_dbc(path: str | Path = DEFAULT_DBC):
    db = cantools.database.load_file(str(path))
    for m in db.messages:
        m.unused_bit_pattern = 0xFF  # DTI fills unused bytes with FF
    return db


class Periodic:
    """Sends one DBC message every `period_s` seconds, using a callback for the values."""

    def __init__(self, message_name: str, period_s: float, values_fn):
        self.name = message_name
        self.period_s = period_s
        self.values_fn = values_fn
        self.next_due = 0.0
        self.enabled = True


class MockDevice:
    """Base class: owns the DBC, the bus handle and a list of periodic messages."""

    name = "device"

    def __init__(self, bus: can.BusABC, db):
        self.bus = bus
        self.db = db
        self.periodics: list[Periodic] = []
        self.silent = False  # True = stop transmitting (simulates device off / unplugged)
        self.log = print

    # --- helpers --------------------------------------------------------
    def every(self, message_name: str, period_s: float | None, values_fn):
        """Register a periodic broadcast. period_s=None uses the DBC cycle time."""
        if period_s is None:
            ms = self.db.get_message_by_name(message_name).cycle_time
            period_s = (ms or 100) / 1000.0
        p = Periodic(message_name, period_s, values_fn)
        self.periodics.append(p)
        return p

    def send(self, message_name: str, values: dict):
        m = self.db.get_message_by_name(message_name)
        full = {s.name: 0 for s in m.signals}  # signals we don't model default to 0
        full.update(values)
        data = m.encode(full, padding=True, strict=False)
        self.bus.send(can.Message(arbitration_id=m.frame_id, data=data,
                                  is_extended_id=m.is_extended_frame))

    def decode(self, msg: can.Message):
        """Return (message_name, signals) if the frame is in the DBC, else (None, None)."""
        try:
            m = self.db.get_message_by_frame_id(msg.arbitration_id)
        except KeyError:
            return None, None
        if msg.dlc == 0:  # zero-length frame = request (EMUS style)
            return m.name, {}
        try:
            # Frames shorter than the DBC length are decoded as far as they go
            # (e.g. `cansend vcan0 181#01`); signals that don't fit are left out.
            return m.name, m.decode(msg.data, decode_choices=False, allow_truncated=True)
        except Exception as exc:  # a bad frame must never crash the mocks
            self.log(f"[{self.name}] ignored undecodable 0x{msg.arbitration_id:03X} "
                     f"{msg.data.hex(' ')}: {exc}")
            return None, None

    # --- called by the runner -------------------------------------------
    def on_rx(self, msg: can.Message, now: float):
        pass

    def update(self, now: float):
        """Override to advance internal state (ramps, timeouts)."""

    def tick(self, now: float):
        self.update(now)
        if self.silent:
            return
        for p in self.periodics:
            if p.enabled and now >= p.next_due:
                self.send(p.name, p.values_fn())
                # schedule from the due time so rates don't drift
                p.next_due = max(p.next_due + p.period_s, now)
