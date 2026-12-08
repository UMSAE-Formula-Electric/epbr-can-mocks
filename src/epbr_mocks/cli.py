"""Run the mock DTI inverter + EMUS BMS on a CAN bus, with a small debug console.

Examples:

    # SIL, virtual CAN in Linux/WSL
    epbr-mocks --interface socketcan --channel vcan0

    # HIL on Windows with a PCAN-USB
    epbr-mocks --interface pcan --channel PCAN_USBBUS1 --bitrate 500000

    # No hardware at all (python-can in-memory bus, for trying the console)
    epbr-mocks --interface virtual --channel test

Console commands (type while it runs, then Enter):
    status                      show inverter / BMS / HV state
    hv open|precharge|closed    set relay state of the HV bus model
    dti fault <code>            set DTI fault code (0 clears; 5 = controller overtemp)
    dti silent on|off           inverter stops/starts talking
    emus prot <name> on|off     BMS protection flag (cell_overvoltage, leakage, ...)
    emus silent on|off          BMS stops/starts talking (comms loss)
    emus cellv <volts>          set cell voltage (pack V = cells x this)
    emus temp <degC>            set module + cell temperature
    quit
"""

from __future__ import annotations

import argparse
import threading

import can

from . import build_system, run
from .emus import PROT_BITS


def status(s):
    d, e, h = s.dti, s.emus, s.hv
    return (f"HV: {h.state:9s} bus={h.voltage:6.1f} V  pack={h.pack_voltage:6.1f} V\n"
            f"DTI: enabled={d.drive_enabled} fault={d.fault} mode={d.control_mode} "
            f"target={d.target_ac:.1f} A / {d.target_erpm:.0f} ERPM "
            f"ac={d.ac_current:.1f} A erpm={d.erpm:.0f} timeouts={d.timeouts} silent={d.silent}\n"
            f"EMUS: cell={e.cell_v:.2f} V temp={e.module_temp} C prot=0x{e.protection_byte0:02X} "
            f"I={e.current:.1f} A silent={e.silent}")


def handle(cmd: str, s) -> bool:
    """Apply one console command. Returns False to quit."""
    p = cmd.split()
    if not p:
        return True
    onoff = lambda x: x.lower() in ("on", "1", "true")
    try:
        if p[0] in ("quit", "exit", "q"):
            s.stop()
            return False
        elif p[0] == "status":
            print(status(s))
        elif p[0] == "hv":
            s.hv.set_state(p[1])
        elif p[0] == "dti" and p[1] == "fault":
            s.dti.fault = int(p[2], 0)
        elif p[0] == "dti" and p[1] == "silent":
            s.dti.silent = onoff(p[2])
        elif p[0] == "emus" and p[1] == "prot":
            s.emus.set_protection(p[2], onoff(p[3]))
        elif p[0] == "emus" and p[1] == "silent":
            s.emus.silent = onoff(p[2])
        elif p[0] == "emus" and p[1] == "cellv":
            s.emus.cell_v = float(p[2])
        elif p[0] == "emus" and p[1] == "temp":
            s.emus.module_temp = s.emus.cell_temp = int(p[2])
        else:
            print("unknown command (run epbr-mocks --help). Protection names:",
                  ", ".join(PROT_BITS))
    except (IndexError, ValueError, KeyError, AssertionError) as exc:
        print(f"bad command: {exc!r}")
    return True


def console(s):
    while not s.stop_event.is_set():
        try:
            line = input("mocks> ")
        except EOFError:
            return
        if not handle(line, s):
            return


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--interface", default="socketcan")
    ap.add_argument("--channel", default="vcan0")
    ap.add_argument("--bitrate", type=int, default=None, help="real adapters only (e.g. 500000)")
    ap.add_argument("--dbc", default=None, help="DBC path (default: the one bundled with the package)")
    ap.add_argument("--dti-timeout", type=float, default=1.0)
    ap.add_argument("--no-console", action="store_true")
    a = ap.parse_args()

    kw = {"interface": a.interface, "channel": a.channel}
    if a.bitrate:
        kw["bitrate"] = a.bitrate
    with can.Bus(**kw) as bus:
        extra = {"dbc_path": a.dbc} if a.dbc else {}
        s = build_system(bus, timeout_s=a.dti_timeout, **extra)
        print(f"mocks running on {a.interface}:{a.channel}. Type 'status' or 'quit'.")
        if not a.no_console:
            threading.Thread(target=console, args=(s,), daemon=True).start()
        run(s)


if __name__ == "__main__":
    main()
