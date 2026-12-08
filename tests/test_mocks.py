"""Tests for the mock devices. No hardware or vcan needed: uses python-can's
in-memory 'virtual' bus and a fake clock, so they run anywhere (incl. Windows CI).

    python -m pytest -q
"""

import itertools

import can
import pytest

from epbr_mocks import build_system, load_dbc

_chan = itertools.count()


class Rig:
    """Mocks on one end of a virtual bus, a fake 'monoboard' on the other."""

    def __init__(self, **dti_kwargs):
        ch = f"t{next(_chan)}"
        self.mock_bus = can.Bus(interface="virtual", channel=ch)
        self.mb = can.Bus(interface="virtual", channel=ch)
        self.db = load_dbc()
        self.sys = build_system(self.mock_bus, **dti_kwargs)
        self.t = 0.0
        self.seen = []  # (time, name, signals) decoded from what mocks sent

    def send(self, name, **values):
        m = self.db.get_message_by_name(name)
        self.mb.send(can.Message(arbitration_id=m.frame_id, is_extended_id=False,
                                 data=m.encode(values, padding=True)))

    def run(self, seconds, dt=0.001, every=None):
        """Advance fake time. `every=(period, fn)` lets the 'monoboard' send periodically."""
        end = self.t + seconds
        next_cmd = self.t
        while self.t < end:
            if every and self.t >= next_cmd:
                every[1]()
                next_cmd += every[0]
            rx = self.mock_bus.recv(timeout=0)
            while True:
                self.sys.step(self.t, rx)
                rx = self.mock_bus.recv(timeout=0)
                if rx is None:
                    break
            while (out := self.mb.recv(timeout=0)) is not None:
                m = self.db.get_message_by_frame_id(out.arbitration_id)
                self.seen.append((self.t, m.name, m.decode(out.data, decode_choices=False)))
            self.t += dt

    def last(self, name):
        for t, n, s in reversed(self.seen):
            if n == name:
                return s
        return None

    def count(self, name, since=0.0):
        return sum(1 for t, n, _ in self.seen if n == name and t >= since)

    def close(self):
        self.mock_bus.shutdown()
        self.mb.shutdown()


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.close()


def test_dbc_matches_dti_manual_examples():
    db = load_dbc()
    # DTI manual table 5: 9310 ERPM, 11.3 %, 390 V
    assert db.get_message_by_name("DTI_GeneralData1").encode(
        {"DTI_ERPM": 9310, "DTI_DutyCycle": 11.3, "DTI_InputVoltage": 390}
    ).hex() == "0000245e00710186"
    # DTI manual table 7, unused bytes = FF
    assert db.get_message_by_name("DTI_GeneralData3").encode(
        {"DTI_ControllerTemp": 33.9, "DTI_MotorTemp": 27.9, "DTI_FaultCode": 0}, padding=True
    ).hex() == "0153011700ffffff"


def test_broadcast_rates(rig):
    rig.run(1.0)
    assert 48 <= rig.count("DTI_GeneralData1") <= 51      # 20 ms
    assert 9 <= rig.count("DTI_GeneralData3") <= 11       # 100 ms
    assert 9 <= rig.count("EMUS_BatteryVoltage") <= 11   # 100 ms


def test_drive_enable_and_current(rig):
    rig.run(0.1)
    assert rig.last("DTI_GeneralData5")["DTI_DriveEnabled"] == 0
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.5, every=(0.05, lambda: rig.send("DTI_SetRelativeCurrent", DTI_TargetRelCurrent=50)))
    assert rig.last("DTI_GeneralData5")["DTI_DriveEnabled"] == 1
    assert rig.last("DTI_GeneralData2")["DTI_ACCurrent"] == pytest.approx(100.0, abs=2)  # 50% of 200


def test_set_ac_current_signed(rig):
    """0x01: target peak AC current x10, signed (sign = torque direction)."""
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.5, every=(0.05, lambda: rig.send("DTI_SetACCurrent", DTI_TargetACCurrent=-37.5)))
    assert rig.sys.dti.control_mode == "current"
    assert rig.last("DTI_GeneralData2")["DTI_ACCurrent"] == pytest.approx(-37.5, abs=1)
    # wire format straight from the manual: -37.5 A -> -375 -> 0xFE89, big-endian
    assert rig.db.get_message_by_name("DTI_SetACCurrent").encode(
        {"DTI_TargetACCurrent": -37.5}, padding=True)[:2].hex() == "fe89"


def test_set_erpm_speed_control(rig):
    """0x03: signed target ERPM switches to speed control and ERPM settles there."""
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(2.0, every=(0.05, lambda: rig.send("DTI_SetERPM", DTI_TargetERPM=5000)))
    assert rig.sys.dti.control_mode == "speed"
    assert rig.last("DTI_GeneralData1")["DTI_ERPM"] == pytest.approx(5000, abs=100)
    # reverse direction
    rig.run(3.0, every=(0.05, lambda: rig.send("DTI_SetERPM", DTI_TargetERPM=-3000)))
    assert rig.last("DTI_GeneralData1")["DTI_ERPM"] == pytest.approx(-3000, abs=100)
    # a current command switches back to current control
    rig.run(0.3, every=(0.05, lambda: rig.send("DTI_SetACCurrent", DTI_TargetACCurrent=10)))
    assert rig.sys.dti.control_mode == "current"
    assert rig.last("DTI_GeneralData2")["DTI_ACCurrent"] == pytest.approx(10, abs=1)


def test_set_erpm_respects_current_limit(rig):
    """A big speed step can't ask for more than max_ac_current."""
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.2, every=(0.05, lambda: rig.send("DTI_SetERPM", DTI_TargetERPM=1_000_000)))
    assert abs(rig.sys.dti.ac_current) <= rig.sys.dti.max_ac_current + 1e-6


def test_relative_current_out_of_range_is_can_command_error(rig):
    """0x05: -100..100 % x10 (manual table 10). Outside that -> fault 0x09
    'CAN Command error' (table 4) and no current; a valid command clears it."""
    m = rig.db.get_message_by_name("DTI_SetRelativeCurrent")
    over = can.Message(arbitration_id=m.frame_id, is_extended_id=False,
                       data=bytes.fromhex("05dc") + b"\xff" * 6)        # 1500 -> 150.0 %
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.5, every=(0.05, lambda: rig.mb.send(over)))
    assert rig.last("DTI_GeneralData3")["DTI_FaultCode"] == 0x09
    assert rig.last("DTI_GeneralData2")["DTI_ACCurrent"] == pytest.approx(0, abs=0.5)
    rig.run(0.5, every=(0.05, lambda: rig.send("DTI_SetRelativeCurrent", DTI_TargetRelCurrent=-25)))
    assert rig.last("DTI_GeneralData3")["DTI_FaultCode"] == 0
    assert rig.last("DTI_GeneralData2")["DTI_ACCurrent"] == pytest.approx(-50.0, abs=2)  # -25% of 200


def test_timeout_drops_drive_enable(rig):
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.5, every=(0.05, lambda: rig.send("DTI_SetACCurrent", DTI_TargetACCurrent=20)))
    assert rig.sys.dti.drive_enabled
    rig.run(1.2)                                  # monoboard goes quiet > 1 s timeout
    assert not rig.sys.dti.drive_enabled
    assert rig.sys.dti.timeouts == 1
    assert rig.last("DTI_GeneralData2")["DTI_ACCurrent"] == pytest.approx(0, abs=0.5)


def test_fault_blocks_enable_until_cleared(rig):
    rig.sys.dti.fault = 0x05                      # controller overtemp
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.2)
    assert rig.last("DTI_GeneralData3")["DTI_FaultCode"] == 5
    assert rig.last("DTI_GeneralData5")["DTI_DriveEnabled"] == 0
    rig.sys.dti.fault = 0
    rig.send("DTI_DriveEnable", DTI_DriveEnableCmd=1)
    rig.run(0.1)
    assert rig.last("DTI_GeneralData5")["DTI_DriveEnabled"] == 1


def test_precharge_curve(rig):
    pack = rig.sys.emus.pack_voltage
    rig.run(0.1)
    assert rig.last("DTI_GeneralData1")["DTI_InputVoltage"] == 0
    rig.sys.hv.set_state("precharge")
    rig.run(0.5)                                   # 1 tau -> ~63 %
    v1 = rig.last("DTI_GeneralData1")["DTI_InputVoltage"]
    assert 0.55 * pack < v1 < 0.70 * pack
    rig.run(1.5)                                   # 4 tau -> ~98 %
    assert rig.last("DTI_GeneralData1")["DTI_InputVoltage"] >= 0.95 * pack


def test_emus_fault_silent_and_request(rig):
    rig.sys.emus.set_protection("cell_overvoltage")
    rig.run(0.2)
    assert rig.last("EMUS_DiagnosticCodes")["EMUS_ProtCellOverVoltage"] == 1
    assert rig.last("EMUS_BatteryVoltage")["EMUS_TotalVoltage"] == pytest.approx(96 * 3.9, abs=0.02)

    rig.sys.emus.silent = True
    t0 = rig.t
    rig.run(0.5)
    assert rig.count("EMUS_BatteryVoltage", since=t0 + 0.01) == 0

    rig.sys.emus.silent = False
    rig.run(0.05)
    before = rig.count("EMUS_StateOfCharge")
    m = rig.db.get_message_by_name("EMUS_StateOfCharge")
    rig.mb.send(can.Message(arbitration_id=m.frame_id, is_extended_id=False, data=b""))
    rig.run(0.003)
    assert rig.count("EMUS_StateOfCharge") == before + 1   # answered the request


def test_short_and_bad_frames_dont_crash(rig):
    # cansend-style short frames: 1-byte enable, 2-byte current
    rig.mb.send(can.Message(arbitration_id=0x181, data=b"\x01", is_extended_id=False))
    rig.run(0.01)
    assert rig.sys.dti.drive_enabled
    rig.mb.send(can.Message(arbitration_id=0x021, data=b"\x01\xf4", is_extended_id=False))
    rig.run(0.3)
    assert rig.sys.dti.target_ac == pytest.approx(50.0)
    # too short to hold the signal at all: ignored, mocks keep running
    rig.mb.send(can.Message(arbitration_id=0x021, data=b"\x01", is_extended_id=False))
    rig.run(0.05)
    assert rig.count("DTI_GeneralData1", since=rig.t - 0.04) >= 1
