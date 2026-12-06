"""Mock EMUS G1 BMS (EMUS G1 Control Unit CAN Protocol v2.0.20).

Mostly a broadcaster with editable values. Change the attributes (from a
notebook, the runner console or a test) to see how the firmware reacts.

  Broadcasts: EMUS_OverallParams, EMUS_DiagnosticCodes, EMUS_BatteryVoltage,
              EMUS_ModuleTemps, EMUS_CellTemps, EMUS_StateOfCharge
  Requests:   a zero-length frame on any of those IDs gets an immediate reply
              (the real BMS supports this request/response mode too).

Fault injection:
  emus.protection_byte0 = 0x02   # e.g. bit 1 = cell over-voltage
  emus.silent = True             # BMS stops talking (comms loss)
  emus.cell_v = 4.25             # push a value out of range

Pack voltage is fed into the shared HVBus so the inverter's input voltage
rises to it during precharge.
"""

from __future__ import annotations

from .base import MockDevice
from .hv import HVBus

# Byte-0 protection bit meanings (protocol "Diagnostic Codes")
PROT_BITS = {
    "cell_undervoltage": 0, "cell_overvoltage": 1, "discharge_overcurrent": 2,
    "charge_overcurrent": 3, "module_overheat": 4, "leakage": 5,
    "no_cell_comm": 6, "master_slave_config": 7,
}


class MockEMUS(MockDevice):
    name = "emus"

    def __init__(self, bus, db, hv: HVBus, n_cells: int = 96, cell_v: float = 3.90):
        super().__init__(bus, db)
        self.hv = hv
        # placeholders: set to our pack's real cell count / nominal values
        self.n_cells = n_cells
        self.cell_v = cell_v
        self.cell_spread_v = 0.02
        self.module_temp = 25
        self.cell_temp = 25
        self.soc = 80.0
        self.soh = 100
        self.capacity_ah = 13.0
        self.current = 0.0          # A, negative = discharging
        self.protection_byte0 = 0   # see PROT_BITS
        self.reduction_flags = 0
        self.contactor_out = 0      # "Battery Contactor" output bit

        self._broadcasts = {
            "EMUS_OverallParams": self._overall,
            "EMUS_DiagnosticCodes": self._diag,
            "EMUS_BatteryVoltage": self._voltage,
            "EMUS_ModuleTemps": lambda: self._temps("Module", self.module_temp),
            "EMUS_CellTemps": lambda: self._temps("Cell", self.cell_temp),
            "EMUS_StateOfCharge": self._soc,
        }
        for name, fn in self._broadcasts.items():
            self.every(name, None, fn)

    # convenience for fault injection by name
    def set_protection(self, name: str, active: bool = True):
        b = 1 << PROT_BITS[name]
        self.protection_byte0 = (self.protection_byte0 | b) if active else (self.protection_byte0 & ~b)

    @property
    def pack_voltage(self) -> float:
        return self.n_cells * self.cell_v

    # --- payloads -------------------------------------------------------
    def _overall(self):
        return {
            "EMUS_InIgnitionKey": 1, "EMUS_OutBatteryContactor": self.contactor_out,
            "EMUS_NumLiveCells_MSB": self.n_cells >> 8,
            "EMUS_NumLiveCells_LSB": self.n_cells & 0xFF,
            "EMUS_ChargingStage": 0, "EMUS_ChargingStageDuration": 0,
            "EMUS_LastChargingError": 0,
        }

    def _diag(self):
        valid = 1
        return {
            **{f"EMUS_Prot{n}": (self.protection_byte0 >> i) & 1 for n, i in [
                ("CellUnderVoltage", 0), ("CellOverVoltage", 1), ("DischargeOverCurrent", 2),
                ("ChargeOverCurrent", 3), ("CellModuleOverHeat", 4), ("Leakage", 5),
                ("NoCellComm", 6), ("MasterSlaveConfig", 7)]},
            "EMUS_ProtFlagsByte1": 0, "EMUS_ProtFlagsByte2": 0, "EMUS_ProtFlagsByte3": 0,
            "EMUS_RedLowVoltage": self.reduction_flags & 1,
            "EMUS_RedHighCurrent": (self.reduction_flags >> 1) & 1,
            "EMUS_RedHighTemp": (self.reduction_flags >> 2) & 1,
            "EMUS_StatCellVoltValid": valid, "EMUS_StatModuleTempValid": valid,
            "EMUS_StatBalRateValid": valid, "EMUS_StatLiveCellsValid": valid,
            "EMUS_StatChargingFinished": 0, "EMUS_StatCellTempValid": valid,
        }

    def _voltage(self):
        clamp = lambda v: max(2.0, min(4.55, v))  # 8-bit field: 2.00..4.55 V
        return {
            "EMUS_MinCellVoltage": clamp(self.cell_v - self.cell_spread_v),
            "EMUS_MaxCellVoltage": clamp(self.cell_v + self.cell_spread_v),
            "EMUS_AvgCellVoltage": clamp(self.cell_v),
            "EMUS_TotalVoltage": self.pack_voltage,
        }

    def _temps(self, kind, t):
        return {f"EMUS_Min{kind}Temp": t - 1, f"EMUS_Max{kind}Temp": t + 1,
                f"EMUS_Avg{kind}Temp": t}

    def _soc(self):
        return {
            "EMUS_Current": self.current,
            "EMUS_EstimatedCharge": self.capacity_ah * self.soc / 100.0,
            "EMUS_SOC": self.soc,
            "EMUS_SOH": self.soh,
        }

    # --- runner hooks ---------------------------------------------------
    def on_rx(self, msg, now):
        if self.silent or msg.dlc != 0:
            return
        name, _ = self.decode(msg)
        if name in self._broadcasts:  # request -> immediate response
            self.send(name, self._broadcasts[name]())

    def update(self, now):
        self.hv.pack_voltage = self.pack_voltage
