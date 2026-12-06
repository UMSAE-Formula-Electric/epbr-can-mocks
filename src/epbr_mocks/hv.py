"""Very simple model of the tractive-system DC bus that the inverter sees.

Real car: the monoboard closes AIR- and the precharge relay, the inverter's
DC-link capacitors charge through a resistor (RC curve), then AIR+ closes.
None of that is on CAN; it's GPIO + relays. So something outside CAN has to
tell this model what the relays are doing:

  * SIL (Renode): a Renode GPIO hook or a notebook cell calls set_state().
  * HIL: read the dummy-AIR feedback relays and call set_state().
  * Debugging: type `hv precharge` / `hv closed` in the runner console.

States:
  "open"       - AIRs open. Bus voltage bleeds down (discharge circuit).
  "precharge"  - AIR- + precharge relay closed. Voltage rises along an RC curve.
  "closed"     - AIR- + AIR+ closed. Voltage = pack voltage.
"""

from __future__ import annotations

import math


class HVBus:
    def __init__(self, precharge_tau_s: float = 0.5, discharge_tau_s: float = 1.0):
        self.state = "open"
        self.voltage = 0.0
        self.pack_voltage = 0.0  # set by the BMS mock each update
        self.precharge_tau_s = precharge_tau_s   # R*C of precharge circuit (placeholder)
        self.discharge_tau_s = discharge_tau_s   # R*C of discharge circuit (placeholder)
        self._last = None

    def set_state(self, state: str):
        assert state in ("open", "precharge", "closed"), state
        self.state = state

    def update(self, now: float):
        if self._last is None:
            self._last = now
        dt = max(0.0, now - self._last)
        self._last = now
        if self.state == "closed":
            self.voltage = self.pack_voltage
        elif self.state == "precharge":
            target = self.pack_voltage
            self.voltage += (target - self.voltage) * (1 - math.exp(-dt / self.precharge_tau_s))
        else:  # open -> discharge toward 0
            self.voltage *= math.exp(-dt / self.discharge_tau_s)
            if self.voltage < 0.5:
                self.voltage = 0.0
