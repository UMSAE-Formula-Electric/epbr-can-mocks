"""One loop that drives every mock device on one bus.

    frame arrives -> every device's on_rx() (each ignores IDs that aren't its own)
    every pass    -> link shared state, then every device's tick() sends what's due

Single-threaded on purpose: easy to debug, deterministic in tests, and plenty
fast for messages every 10 ms or slower.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import can

from .base import load_dbc, DEFAULT_DBC
from .dti import MockDTI
from .emus import MockEMUS
from .hv import HVBus


@dataclass
class System:
    bus: can.BusABC
    hv: HVBus
    dti: MockDTI
    emus: MockEMUS
    devices: list = field(default_factory=list)
    stop_event: threading.Event = field(default_factory=threading.Event)

    def step(self, now: float, rx: can.Message | None = None):
        """One pass of the loop. Tests call this directly with a fake clock."""
        if rx is not None:
            for d in self.devices:
                try:
                    d.on_rx(rx, now)
                except Exception as exc:  # e.g. a frame too short to hold the signal
                    d.log(f"[{d.name}] ignored 0x{rx.arbitration_id:03X} "
                          f"{rx.data.hex(' ')}: {exc!r}")
        # link the devices: BMS sets pack voltage, HV bus follows relays,
        # BMS current mirrors the inverter's DC current (discharge = negative)
        self.emus.update(now)
        self.hv.update(now)
        self.emus.current = -self.dti.dc_current + 0.0  # +0.0 avoids "-0.0"
        for d in self.devices:
            d.tick(now)

    def stop(self):
        self.stop_event.set()


def build_system(bus: can.BusABC, dbc_path=DEFAULT_DBC, **dti_kwargs) -> System:
    db = load_dbc(dbc_path)
    hv = HVBus()
    emus = MockEMUS(bus, db, hv)
    dti = MockDTI(bus, db, hv, **dti_kwargs)
    return System(bus=bus, hv=hv, dti=dti, emus=emus, devices=[dti, emus])


def run(system: System, duration_s: float | None = None, poll_s: float = 0.001):
    """Run until system.stop() is called, Ctrl+C, or duration_s elapses."""
    start = time.monotonic()
    system.stop_event.clear()
    try:
        while not system.stop_event.is_set():
            msg = system.bus.recv(timeout=poll_s)
            now = time.monotonic()
            system.step(now, msg)
            if duration_s is not None and now - start >= duration_s:
                break
    except KeyboardInterrupt:
        pass
