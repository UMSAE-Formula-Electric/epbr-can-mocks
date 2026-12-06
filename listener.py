import sys, can
from epbr_mocks import load_dbc
iface, chan = sys.argv[1], sys.argv[2]          # e.g. socketcan vcan0
bus, db = can.Bus(interface=iface, channel=chan), load_dbc()
show = {"DTI_GeneralData1", "DTI_GeneralData5", "EMUS_BatteryVoltage"}
for msg in bus:                                  # runs until Ctrl+C
    try:
        m = db.get_message_by_frame_id(msg.arbitration_id)
    except KeyError:
        continue
    if m.name in show:
        print(f"{m.name}: {m.decode(msg.data)}")