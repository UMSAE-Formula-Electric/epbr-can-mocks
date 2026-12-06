# runs the mocks and listens to CAN messages and prints them for 3 seconds

import threading, time, can
from epbr_mocks import build_system, run, load_dbc

mock_bus = can.Bus(interface="virtual", channel="check")
listen   = can.Bus(interface="virtual", channel="check")
system = build_system(mock_bus)
threading.Thread(target=run, args=(system,), daemon=True).start()

db = load_dbc()
system.hv.set_state("precharge")
end = time.time() + 3
while time.time() < end:
    msg = listen.recv(timeout=0.5)
    if msg:
        m = db.get_message_by_frame_id(msg.arbitration_id)
        if m.name in ("DTI_GeneralData1", "EMUS_BatteryVoltage"):
            print(f"0x{msg.arbitration_id:03X} {m.name}: {m.decode(msg.data)}")
system.stop()