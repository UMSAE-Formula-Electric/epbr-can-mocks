"""Mock DTI HV-500 inverter (DTI Inverter CAN Manual v2.4).

What it does (enough to exercise monoboard firmware, not a motor model):

  Receives (from monoboard):
    DTI_DriveEnable          1 = allow drive, 0 = disallow
    DTI_SetACCurrent         target AC current (Apk)          } "control commands":
    DTI_SetRelativeCurrent   target % of max AC current        } each one resets
    DTI_SetBrakeCurrent / DTI_SetRelativeBrakeCurrent / ERPM   } the timeout
    DTI_SetMaxACCurrent / DTI_SetMaxDCCurrent   limits

  Behaviour:
    * Drive starts DISABLED. It enables when DriveEnable=1 arrives and there's
      no fault (and, optionally, the DC bus is above min_drive_voltage).
    * Timeout (manual 4.3.2): if no control command / drive enable arrives
      for `timeout_s`, drive enable drops and current goes to 0. The firmware
      must send DriveEnable=1 again to recover.
    * AC current follows the target with a short lag, only while enabled.
    * Input voltage comes from the shared HVBus model (precharge curve).
    * `fault` can be set to any DTI fault code (see DTI_FAULTS); non-zero
      forces drive off until cleared AND re-enabled.

  Broadcasts (rates from DBC cycle times, change in DTI CAN Tool on the real one):
    DTI_GeneralData1..5  (0x20..0x24)

Placeholders to confirm against the real inverter config: timeout_s,
max_ac_current, min_drive_voltage.
"""

from __future__ import annotations

import math

from .base import MockDevice
from .hv import HVBus

CONTROL_COMMANDS = {
    "DTI_SetACCurrent", "DTI_SetBrakeCurrent", "DTI_SetERPM",
    "DTI_SetRelativeCurrent", "DTI_SetRelativeBrakeCurrent",
}


class MockDTI(MockDevice):
    name = "dti"

    def __init__(self, bus, db, hv: HVBus, timeout_s: float = 1.0,
                 max_ac_current: float = 200.0, min_drive_voltage: float | None = None,
                 current_tau_s: float = 0.05):
        super().__init__(bus, db)
        self.hv = hv
        # config (would be set in DTI CAN Tool on the real one)
        self.timeout_s = timeout_s
        self.max_ac_current = max_ac_current
        self.max_dc_current = 300.0
        self.min_drive_voltage = min_drive_voltage
        self.current_tau_s = current_tau_s
        # state
        self.drive_enabled = False
        self.fault = 0                  # DTI fault code, 0 = none
        self.target_ac = 0.0            # Apk
        self.ac_current = 0.0           # Apk
        self.erpm = 0.0
        self.controller_temp = 30.0
        self.motor_temp = 30.0
        self.last_cmd_time = None
        self._last = None
        self.timeouts = 0               # how many times the timeout fired (handy in tests)

        self.every("DTI_GeneralData1", None, lambda: {
            "DTI_ERPM": int(self.erpm),
            "DTI_DutyCycle": max(-100.0, min(100.0, self.erpm / 1000.0)),
            "DTI_InputVoltage": int(round(self.hv.voltage)),
        })
        self.every("DTI_GeneralData2", None, lambda: {
            "DTI_ACCurrent": self.ac_current,
            "DTI_DCCurrent": self.dc_current,
        })
        self.every("DTI_GeneralData3", None, lambda: {
            "DTI_ControllerTemp": self.controller_temp,
            "DTI_MotorTemp": self.motor_temp,
            "DTI_FaultCode": self.fault,
        })
        self.every("DTI_GeneralData4", None, lambda: {
            "DTI_Id": 0.0, "DTI_Iq": self.ac_current,
        })
        self.every("DTI_GeneralData5", None, lambda: {
            "DTI_ThrottleSignal": 0, "DTI_BrakeSignal": 0,
            "DTI_DriveEnabled": int(self.drive_enabled),
            "DTI_LimDriveEnable": int(not self.drive_enabled),
            "DTI_LimDCCurrent": int(abs(self.dc_current) >= self.max_dc_current),
            "DTI_CANMapVersion": 24,
        })

    # crude: DC current ~ AC current scaled by how fast the motor spins
    @property
    def dc_current(self) -> float:
        return self.ac_current * min(1.0, abs(self.erpm) / 50000.0)

    # ------------------------------------------------------------------
    def on_rx(self, msg, now):
        name, sig = self.decode(msg)
        if name is None or not (name.startswith("DTI_Set") or name == "DTI_DriveEnable"):
            return

        if name == "DTI_DriveEnable":
            self.last_cmd_time = now
            if sig.get("DTI_DriveEnableCmd") == 1:
                self._try_enable()
            else:
                self.drive_enabled = False
        elif name in CONTROL_COMMANDS:
            self.last_cmd_time = now
            if name == "DTI_SetACCurrent":
                self.target_ac = sig["DTI_TargetACCurrent"]
            elif name == "DTI_SetRelativeCurrent":
                self.target_ac = sig["DTI_TargetRelCurrent"] / 100.0 * self.max_ac_current
            elif name == "DTI_SetBrakeCurrent":
                self.target_ac = -abs(sig["DTI_TargetBrakeCurrent"])
            elif name == "DTI_SetRelativeBrakeCurrent":
                self.target_ac = -abs(sig["DTI_TargetRelBrakeCurrent"]) / 100.0 * self.max_ac_current
            # SetERPM: accepted (resets timeout) but not modelled
        elif name == "DTI_SetMaxACCurrent":
            self.max_ac_current = abs(sig["DTI_MaxACCurrent"])
        elif name == "DTI_SetMaxDCCurrent":
            self.max_dc_current = abs(sig["DTI_MaxDCCurrent"])

    def _try_enable(self):
        if self.fault:
            return
        if self.min_drive_voltage is not None and self.hv.voltage < self.min_drive_voltage:
            return
        self.drive_enabled = True

    # ------------------------------------------------------------------
    def update(self, now):
        if self._last is None:
            self._last = now
        dt = max(0.0, now - self._last)
        self._last = now

        # timeout: no command for timeout_s -> drop drive enable
        if self.drive_enabled and self.last_cmd_time is not None \
                and now - self.last_cmd_time > self.timeout_s:
            self.drive_enabled = False
            self.timeouts += 1
            self.log(f"[dti] timeout: no command for {self.timeout_s}s, drive disabled")

        if self.fault:
            self.drive_enabled = False

        target = self.target_ac if self.drive_enabled else 0.0
        target = max(-self.max_ac_current, min(self.max_ac_current, target))
        a = 1 - math.exp(-dt / self.current_tau_s) if self.current_tau_s > 0 else 1.0
        self.ac_current += (target - self.ac_current) * a

        # crude "motor": speed follows current, with drag
        self.erpm += (self.ac_current * 300.0 - self.erpm * 0.5) * dt
        if not self.drive_enabled and abs(self.erpm) < 10:
            self.erpm = 0.0
