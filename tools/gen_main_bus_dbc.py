"""Generate the starter MAIN-bus DBC (DTI HV-500 + EMUS G1 messages).

Why a generator instead of hand-editing the DBC?
  * DTI and EMUS IDs depend on settings we haven't fixed yet (DTI node ID,
    EMUS base address). Change the constants below, rerun, and every ID
    updates consistently.
  * Layouts are typed straight from the vendor manuals, with the page/table
    noted, so they're easy to re-check.

Sources:
  * DTI Inverter CAN Manual v2.4 (2023-02-27), sections 2.4, 3, 4.
  * EMUS G1 Control Unit CAN Protocol v2.0.20 (2024-04-11).

Run:  python tools/gen_main_bus_dbc.py   ->  writes src/epbr_mocks/dbc/main_bus.dbc

Monoboard messages are NOT defined here yet (the MAIN-bus message list is a
separate task). Add MB_*_PLACEHOLDER messages when the firmware needs them.
"""

from pathlib import Path

import cantools
from cantools.database.can import Database, Message, Node, Signal
from cantools.database.conversion import BaseConversion

# ---------------------------------------------------------------------------
# Settings that MUST match the real devices (set in DTI CAN Tool / EMUS
# Control Panel). Both are placeholders until someone checks the hardware.
# ---------------------------------------------------------------------------
DTI_NODE_ID = 0x01        # TODO confirm in DTI CAN Tool (0..31 for standard IDs)
EMUS_BASE = 0x300         # TODO confirm "CAN base address" in EMUS Control Panel
USE_EXTENDED_IDS = False  # DTI and EMUS both support standard 11-bit IDs

OUT = Path(__file__).resolve().parents[1] / "src" / "epbr_mocks" / "dbc" / "main_bus.dbc"


def dti_id(packet_id: int) -> int:
    """DTI standard ID = packet ID in bits 10:5, node ID in bits 4:0 (manual 2.4.1)."""
    assert 0 <= DTI_NODE_ID <= 0x1F
    return (packet_id << 5) | DTI_NODE_ID


def emus_id(sub_id: int) -> int:
    """EMUS standard ID = base address + message sub-ID (protocol 'Overview')."""
    return EMUS_BASE + sub_id


def be(name, byte, nbytes, scale=1, offset=0, signed=False, unit=None, comment=None,
       minimum=None, maximum=None, choices=None):
    """Big-endian (Motorola) signal starting at `byte`, `nbytes` long."""
    return Signal(
        name=name,
        start=byte * 8 + 7,  # DBC Motorola start bit = MSB of first byte
        length=nbytes * 8,
        byte_order="big_endian",
        is_signed=signed,
        conversion=BaseConversion.factory(scale=scale, offset=offset, choices=choices),
        unit=unit,
        comment=comment,
        minimum=minimum,
        maximum=maximum,
    )


def bit(name, bitpos, comment=None):
    """Single flag bit. bitpos = byte*8 + bit-in-byte (bit 0 = LSB)."""
    return Signal(name=name, start=bitpos, length=1, byte_order="little_endian",
                  comment=comment)


def msg(frame_id, name, signals, sender, cycle_ms=None, comment=None, length=8):
    return Message(
        frame_id=frame_id,
        name=name,
        length=length,
        signals=signals,
        senders=[sender],
        cycle_time=cycle_ms,
        comment=comment,
        is_extended_frame=USE_EXTENDED_IDS,
        unused_bit_pattern=0xFF,  # DTI: "Filled with FF's"
    )


DTI_FAULTS = {
    0x00: "NO_FAULTS",
    0x01: "OVERVOLTAGE",
    0x02: "UNDERVOLTAGE",
    0x03: "DRV_ERROR",
    0x04: "ABS_OVERCURRENT",
    0x05: "CTLR_OVERTEMP",
    0x06: "MOTOR_OVERTEMP",
    0x07: "SENSOR_WIRE_FAULT",
    0x08: "SENSOR_GENERAL_FAULT",
    0x09: "CAN_COMMAND_ERROR",
    0x0A: "ANALOG_INPUT_ERROR",
}


def dti_messages():
    m = []
    # ---- Commands TO the inverter (manual section 4, table 10) ------------
    m.append(msg(dti_id(0x01), "DTI_SetACCurrent",
                 [be("DTI_TargetACCurrent", 0, 2, 0.1, signed=True, unit="Apk",
                     comment="Peak (not RMS). Sign = torque direction.")],
                 "MONOBOARD", comment="Switches inverter to current control. Resets timeout."))
    m.append(msg(dti_id(0x02), "DTI_SetBrakeCurrent",
                 [be("DTI_TargetBrakeCurrent", 0, 2, 0.1, signed=True, unit="Apk")],
                 "MONOBOARD"))
    m.append(msg(dti_id(0x03), "DTI_SetERPM",
                 [be("DTI_TargetERPM", 0, 4, 1, signed=True, unit="ERPM")],
                 "MONOBOARD"))
    m.append(msg(dti_id(0x05), "DTI_SetRelativeCurrent",
                 [be("DTI_TargetRelCurrent", 0, 2, 0.1, signed=True, unit="%",
                     minimum=-100, maximum=100,
                     comment="Percent of configured AC current limits.")],
                 "MONOBOARD", comment="Same as SetACCurrent but in %. Resets timeout."))
    m.append(msg(dti_id(0x06), "DTI_SetRelativeBrakeCurrent",
                 [be("DTI_TargetRelBrakeCurrent", 0, 2, 0.1, signed=True, unit="%",
                     minimum=0, maximum=100)],
                 "MONOBOARD"))
    m.append(msg(dti_id(0x08), "DTI_SetMaxACCurrent",
                 [be("DTI_MaxACCurrent", 0, 2, 0.1, signed=True, unit="Apk")],
                 "MONOBOARD"))
    m.append(msg(dti_id(0x0A), "DTI_SetMaxDCCurrent",
                 [be("DTI_MaxDCCurrent", 0, 2, 0.1, signed=True, unit="A")],
                 "MONOBOARD"))
    m.append(msg(dti_id(0x0C), "DTI_DriveEnable",
                 [be("DTI_DriveEnableCmd", 0, 1, minimum=0, maximum=1,
                     choices={0: "DRIVE_NOT_ALLOWED", 1: "DRIVE_ALLOWED"})],
                 "MONOBOARD",
                 comment="Needs 'Drive enable via CAN2' set in DTI CAN Tool. Drops on timeout."))

    # ---- Broadcasts FROM the inverter (manual section 3, table 4) ---------
    m.append(msg(dti_id(0x20), "DTI_GeneralData1", [
        be("DTI_ERPM", 0, 4, 1, signed=True, unit="ERPM"),
        be("DTI_DutyCycle", 4, 2, 0.1, signed=True, unit="%"),
        be("DTI_InputVoltage", 6, 2, 1, signed=True, unit="V",
           comment="DC bus voltage at the inverter. Use for precharge check."),
    ], "DTI", cycle_ms=20))
    m.append(msg(dti_id(0x21), "DTI_GeneralData2", [
        be("DTI_ACCurrent", 0, 2, 0.1, signed=True, unit="Apk"),
        be("DTI_DCCurrent", 2, 2, 0.1, signed=True, unit="A"),
    ], "DTI", cycle_ms=20))
    m.append(msg(dti_id(0x22), "DTI_GeneralData3", [
        be("DTI_ControllerTemp", 0, 2, 0.1, signed=True, unit="degC"),
        be("DTI_MotorTemp", 2, 2, 0.1, signed=True, unit="degC"),
        be("DTI_FaultCode", 4, 1, choices=DTI_FAULTS),
    ], "DTI", cycle_ms=100))
    m.append(msg(dti_id(0x23), "DTI_GeneralData4", [
        be("DTI_Id", 0, 4, 0.01, signed=True, unit="Apk"),
        be("DTI_Iq", 4, 4, 0.01, signed=True, unit="Apk"),
    ], "DTI", cycle_ms=100))
    m.append(msg(dti_id(0x24), "DTI_GeneralData5", [
        Signal("DTI_ThrottleSignal", 0, 8, is_signed=True, unit="%"),
        Signal("DTI_BrakeSignal", 8, 8, is_signed=True, unit="%"),
        bit("DTI_DigitalIn1", 16), bit("DTI_DigitalIn2", 17),
        bit("DTI_DigitalIn3", 18), bit("DTI_DigitalIn4", 19),
        bit("DTI_DigitalOut1", 20), bit("DTI_DigitalOut2", 21),
        bit("DTI_DigitalOut3", 22), bit("DTI_DigitalOut4", 23),
        bit("DTI_DriveEnabled", 24, "True drive state. 1 = enabled."),
        bit("DTI_LimCapTemp", 32), bit("DTI_LimDCCurrent", 33),
        bit("DTI_LimDriveEnable", 34), bit("DTI_LimIGBTAccelTemp", 35),
        bit("DTI_LimIGBTTemp", 36), bit("DTI_LimInputVoltage", 37),
        bit("DTI_LimMotorAccelTemp", 38), bit("DTI_LimMotorTemp", 39),
        bit("DTI_LimRPMMin", 40), bit("DTI_LimRPMMax", 41), bit("DTI_LimPower", 42),
        Signal("DTI_CANMapVersion", 56, 8, comment="e.g. 24 = V2.4"),
    ], "DTI", cycle_ms=20))
    return m


def emus_messages():
    m = []
    # Overall Parameters (Base + 0). Live-cell count is split across byte 2 (MSB)
    # and byte 7 (LSB), so it's two raw signals: count = MSB*256 + LSB.
    m.append(msg(emus_id(0), "EMUS_OverallParams", [
        bit("EMUS_InIgnitionKey", 0), bit("EMUS_InChargerMains", 1),
        bit("EMUS_InFastCharge", 2), bit("EMUS_InLeakageSensor", 3),
        bit("EMUS_OutChargerEnable", 8), bit("EMUS_OutHeaterEnable", 9),
        bit("EMUS_OutBatteryContactor", 10), bit("EMUS_OutBatteryFan", 11),
        bit("EMUS_OutPowerReduction", 12), bit("EMUS_OutChargingInterlock", 13),
        bit("EMUS_OutDCDCControl", 14), bit("EMUS_OutContactorPrecharge", 15),
        Signal("EMUS_NumLiveCells_MSB", 16, 8),
        Signal("EMUS_ChargingStage", 24, 8, conversion=BaseConversion.factory(choices={
            0: "DISCONNECTED", 1: "PRE_HEATING", 2: "PRE_CHARGING", 3: "MAIN_CHARGING",
            4: "BALANCING", 5: "CHARGING_FINISHED", 6: "CHARGING_ERROR"})),
        be("EMUS_ChargingStageDuration", 4, 2, unit="min"),
        Signal("EMUS_LastChargingError", 48, 8),
        Signal("EMUS_NumLiveCells_LSB", 56, 8),
    ], "EMUS", cycle_ms=100))

    # Diagnostic Codes (Base + 7). Protection flags are 24+ bits spread over
    # bytes 0-3. The manual labels them "LSB, 3rd byte, 2nd byte, MSB", which
    # is ambiguous for bits 8-23, so only byte 0 is decoded bit-by-bit.
    # TODO: confirm bits 8-23 placement against a real EMUS (set a fault, look).
    m.append(msg(emus_id(7), "EMUS_DiagnosticCodes", [
        bit("EMUS_ProtCellUnderVoltage", 0), bit("EMUS_ProtCellOverVoltage", 1),
        bit("EMUS_ProtDischargeOverCurrent", 2), bit("EMUS_ProtChargeOverCurrent", 3),
        bit("EMUS_ProtCellModuleOverHeat", 4), bit("EMUS_ProtLeakage", 5),
        bit("EMUS_ProtNoCellComm", 6), bit("EMUS_ProtMasterSlaveConfig", 7),
        Signal("EMUS_ProtFlagsByte1", 8, 8, comment="Manual: 3rd byte. Bit meanings TBC."),
        Signal("EMUS_ProtFlagsByte2", 16, 8, comment="Manual: 2nd byte. Bit meanings TBC."),
        Signal("EMUS_ProtFlagsByte3", 24, 8, comment="Manual: MSB. Bit meanings TBC."),
        bit("EMUS_RedLowVoltage", 32), bit("EMUS_RedHighCurrent", 33),
        bit("EMUS_RedHighTemp", 34),
        bit("EMUS_StatCellVoltValid", 56), bit("EMUS_StatModuleTempValid", 57),
        bit("EMUS_StatBalRateValid", 58), bit("EMUS_StatLiveCellsValid", 59),
        bit("EMUS_StatChargingFinished", 60), bit("EMUS_StatCellTempValid", 61),
    ], "EMUS", cycle_ms=100,
        comment="Any protection flag set = BMS fault. Byte 0 = 0 means OK."))

    # Battery Voltage Overall Parameters (Base + 1)
    m.append(msg(emus_id(1), "EMUS_BatteryVoltage", [
        Signal("EMUS_MinCellVoltage", 0, 8, conversion=BaseConversion.factory(0.01, 2.0), unit="V"),
        Signal("EMUS_MaxCellVoltage", 8, 8, conversion=BaseConversion.factory(0.01, 2.0), unit="V"),
        Signal("EMUS_AvgCellVoltage", 16, 8, conversion=BaseConversion.factory(0.01, 2.0), unit="V"),
        be("EMUS_TotalVoltage", 3, 4, 0.01, unit="V"),
    ], "EMUS", cycle_ms=100))

    # Cell Module Temperature Overall Parameters (Base + 2)
    m.append(msg(emus_id(2), "EMUS_ModuleTemps", [
        Signal("EMUS_MinModuleTemp", 0, 8, conversion=BaseConversion.factory(1, -100), unit="degC"),
        Signal("EMUS_MaxModuleTemp", 8, 8, conversion=BaseConversion.factory(1, -100), unit="degC"),
        Signal("EMUS_AvgModuleTemp", 16, 8, conversion=BaseConversion.factory(1, -100), unit="degC"),
    ], "EMUS", cycle_ms=100))

    # Cell Temperature Overall Parameters (Base + 8)
    m.append(msg(emus_id(8), "EMUS_CellTemps", [
        Signal("EMUS_MinCellTemp", 0, 8, conversion=BaseConversion.factory(1, -100), unit="degC"),
        Signal("EMUS_MaxCellTemp", 8, 8, conversion=BaseConversion.factory(1, -100), unit="degC"),
        Signal("EMUS_AvgCellTemp", 16, 8, conversion=BaseConversion.factory(1, -100), unit="degC"),
    ], "EMUS", cycle_ms=100))

    # State of Charge Parameters (Base + 5)
    m.append(msg(emus_id(5), "EMUS_StateOfCharge", [
        be("EMUS_Current", 0, 2, 0.1, signed=True, unit="A",
           comment="Negative = discharging, positive = charging."),
        be("EMUS_EstimatedCharge", 2, 2, 0.1, unit="Ah"),
        be("EMUS_SOC", 5, 2, 0.1, unit="%"),
        Signal("EMUS_SOH", 56, 8, unit="%"),
    ], "EMUS", cycle_ms=100))
    return m


def main():
    db = Database(
        messages=dti_messages() + emus_messages(),
        nodes=[Node("MONOBOARD"), Node("DTI"), Node("EMUS")],
        version="0.1-starter",
    )
    cantools.database.dump_file(db, str(OUT))
    print(f"wrote {OUT}  ({len(db.messages)} messages)")
    for m in db.messages:
        print(f"  0x{m.frame_id:03X}  {m.name}")


if __name__ == "__main__":
    main()
