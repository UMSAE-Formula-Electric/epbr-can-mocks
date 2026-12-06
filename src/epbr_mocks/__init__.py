"""Mock CAN devices for the MAIN bus: DTI HV-500 inverter and EMUS G1 BMS.

Quick use:

    import can
    from epbr_mocks import build_system, run

    bus = can.Bus(interface="socketcan", channel="vcan0")   # or "pcan", "vector", "virtual"
    system = build_system(bus)
    run(system)                    # loops until Ctrl+C / stop()

    system.dti.fault = 0x05        # inject an inverter fault
    system.emus.set_protection("cell_overvoltage")
    system.hv.set_state("precharge")
"""

from .base import load_dbc, MockDevice
from .hv import HVBus
from .dti import MockDTI
from .emus import MockEMUS
from .system import System, build_system, run

__all__ = ["load_dbc", "MockDevice", "HVBus", "MockDTI", "MockEMUS",
           "System", "build_system", "run"]
